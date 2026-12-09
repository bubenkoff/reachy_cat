"""The play logic, independent of the robot: decides where the head looks, where the laser dot
goes, when the laser is on, and when games start and end.

All positions are floor points (meters, robot world frame). ``Game.tick`` is called by the
control loop ~50 times per second and returns a ``Command``; it never talks to hardware, so it
can be unit-tested with synthetic cat observations.

Safety rules enforced here, every tick:
- the laser is only on while playing, while the cat was seen very recently, and while the beam
  passes clear of the cat (``geometry.beam_is_safe``);
- the dot stays inside the play area: far enough down (pitch >= min_pitch_deg), within range
  and within the allowed yaw.
"""

from __future__ import annotations

import datetime as dt
import math
import random
from dataclasses import dataclass, field
from enum import Enum

import numpy as np
import numpy.typing as npt

from . import aiming, geometry
from .calibration import laser_model_for
from .config import Settings, Store, in_quiet_hours

Vec = npt.NDArray[np.float64]

CAT_FRESH_S = 1.5  # the laser comes on only if the cat was seen this recently (the robot detects ~3-5 times/s)
LIGHT_UP_AFTER_S = 0.3  # all conditions must hold this long before the dot appears: no split-second flashes
CAT_KEEP_S = 6.0  # once on, it stays on through detection gaps this long: a blinking dot doesn't catch a cat's interest
CAT_LOST_END_S = 15.0  # end the game if the cat is gone this long
CAT_WAIT_S = CAT_KEEP_S  # cat out of view this long: laser off, head still, until it's back
SPOT_CONFIRM_S = 1.0  # the cat must be seen this long before a game starts
GREET_AFTER_S = 60.0  # say hello when the cat shows up after being away this long
MANUAL_START_WAIT_S = 30.0  # a manual start waits this long for the cat to show up
ATTRACT_SPOT = (0.9, 0.0)  # where a pretend cat is while attracting: the dot plays around it
MIN_GAME_TO_COUNT_S = 20.0
MAX_PITCH_DEG = 35.0  # head never looks down more steeply than this
# The camera is on the head and the head points at the dot, so the dot must stay close to the
# cat's direction or the cat leaves the picture (and the laser goes off).
VIEW_CONE_DEG = 25.0
LURE_CONE_DEG = 40.0  # wider fallback, to lure the cat back out when it sits close to the robot
KEEP_CONE_DEG = 75.0  # a dot may be lit up to this far from the cat's direction (to the side when the cat is close)
SIDE_CONE_DEG = 70.0  # last resort before hiding: a spot well to the cat's side
MIN_DOT_RANGE_M = 0.5  # waypoints stay this far from the robot, so the cat doesn't pounce onto it
# Distances from the cat, as fractions of Settings.dot_near_m: waypoints are picked at >= 1.0,
# the dot flees when the cat gets within FLEE_AT, the laser is cut within SAFE_MIN.
FLEE_AT = 0.9
SAFE_MIN = 0.8
EARLY_ESCAPE_M = 0.12  # the dot runs (visibly) when the beam gets this close to being unsafe, before it must vanish
LAND_S = 5.0  # last seconds of a game: the dot slows down and stops


LOOK_AROUND_EVERY_S = 60.0  # watching: how often to glance left and right for the cat
LOOK_AROUND_S = 10.0

class State(str, Enum):
    WATCHING = "watching"
    PLAYING = "playing"


class Mode(str, Enum):
    DART = "dart"
    PAUSE = "pause"
    CREEP = "creep"
    WIGGLE = "wiggle"
    SHAPE = "shape"  # the dot draws a figure eight, a square or a circle
    HIDE = "hide"
    FLEE = "flee"
    LAND = "land"


@dataclass(frozen=True)
class CatObs:
    """Where the cat is on the floor, and when it was seen (monotonic seconds)."""

    t: float
    xy: Vec


@dataclass
class Command:
    yaw_deg: float
    pitch_deg: float
    antennas: tuple[float, float]
    laser_on: bool
    dot_xy: Vec | None
    state: State
    mode: Mode | None = None


@dataclass
class Status:
    """Snapshot for the UI."""

    state: str = State.WATCHING.value
    mode: str | None = None
    cat_visible: bool = False
    laser_on: bool = False
    game_seconds_left: float | None = None
    games_today: int = 0
    auto_start: str = ""
    manual_start_pending: bool = False
    luring_seconds_left: float | None = None  # Play now with no cat yet: how long it keeps luring
    laser_off_reason: str | None = None  # while playing: why the laser is off right now


@dataclass
class _Play:
    started: float
    ends: float
    dot: Vec
    mode: Mode = Mode.PAUSE
    mode_until: float = 0.0
    waypoint: Vec | None = None
    speed: float = 0.0
    wiggle_center: Vec | None = None
    last_cat_seen: float = 0.0
    dark: bool = False  # escaping with the laser off (the beam had become unsafe)
    shape: str | None = None
    shape_origin: Vec | None = None  # the shape starts (and ends) here
    shape_size: float = 0.0
    shape_angle: float = 0.0
    shape_t0: float = 0.0
    shape_period: float = 3.0
    lost_cued: bool = False
    attract_until: float = 0.0  # manual start without a cat: play anyway until then


def _shape_offset(shape: str, u: float, a: float) -> tuple[float, float]:
    """Point ``u`` (0..1) along a shape of size ``a`` that starts and ends at (0, 0)."""
    w = 2 * math.pi * u
    if shape == "eight":
        return a * math.sin(w), 0.5 * a * math.sin(2 * w)
    if shape == "circle":
        return a * (math.cos(w) - 1.0), a * math.sin(w)
    side, k = 4 * u, int(4 * u) % 4  # square with a corner at the start
    f = side - int(side)
    corners = [(0.0, 0.0), (a, 0.0), (a, a), (0.0, a), (0.0, 0.0)]
    (x0, y0), (x1, y1) = corners[k], corners[k + 1]
    return x0 + f * (x1 - x0), y0 + f * (y1 - y0)


@dataclass
class Game:
    store: Store
    rng: random.Random = field(default_factory=random.Random)

    def __post_init__(self) -> None:
        self.state = State.WATCHING
        self._play: _Play | None = None
        self._spotted_since: float | None = None
        self._manual_start_until: float | None = None
        self._stop_requested = False
        self._last_tick: float | None = None
        self.laser_off_reason: str | None = None
        self._cat_last_seen: float | None = None  # for greeting the cat when it shows up
        self.cues: list[str] = []  # things to say (start, chase, near, shape, lost); main plays and clears them
        self._lit = False  # the game had the laser on last tick
        self._ok_since: float | None = None  # since when the laser could be on
        self.status = Status()

    # --- requests from the UI / antennas (any thread; simple flags) ---

    def request_start(self, now: float) -> None:
        self._manual_start_until = now + MANUAL_START_WAIT_S

    def request_stop(self) -> None:
        self._stop_requested = True
        self._manual_start_until = None

    # --- guardrails ---

    def auto_start_blocker(self, s: Settings, wall: dt.datetime) -> str | None:
        """Why an automatic game can't start now (None if it can)."""
        if s.quiet_hours and in_quiet_hours(wall, s.quiet_start, s.quiet_end):
            return f"quiet hours until {s.quiet_end}"
        if s.nonstop:
            return None
        if not s.auto_mode:
            return "auto mode is off"
        if s.daily_limit and self.store.games_today(wall) >= s.max_games_per_day:
            return "daily limit reached"
        ready_at = self.store.play_log.last_game_end + s.cooldown_minutes * 60
        if wall.timestamp() < ready_at:
            return "resting until " + dt.datetime.fromtimestamp(ready_at).strftime("%H:%M")
        return None

    # --- main entry point ---

    def tick(self, now: float, wall: dt.datetime, cat: CatObs | None, s: Settings) -> Command:
        self._dt = 0.02 if self._last_tick is None else min(max(now - self._last_tick, 0.0), 0.1)
        self._last_tick = now
        cat_fresh = cat is not None and now - cat.t <= CAT_FRESH_S
        if cat_fresh:
            if self._cat_last_seen is None or now - self._cat_last_seen > GREET_AFTER_S:
                self.cue("seen")
            self._cat_last_seen = now
        if self.state == State.WATCHING:
            cmd = self._watch(now, wall, cat if cat_fresh else None, s)
        else:
            cmd = self._play_tick(now, wall, cat, cat_fresh, s)
        self._update_status(now, wall, cat_fresh, cmd, s)
        return cmd

    # --- watching ---

    def _watch(self, now: float, wall: dt.datetime, cat: CatObs | None, s: Settings) -> Command:
        self._stop_requested = False
        if self._manual_start_until is not None and now > self._manual_start_until:
            self._manual_start_until = None
        if cat is None:
            self._spotted_since = None
            if self._manual_start_until is not None:  # pressed Play: start right away and lure the cat in
                self._start_game(now, CatObs(now, np.array(ATTRACT_SPOT)), s)
                assert self._play is not None
                # Lure for lure_minutes; when the cat comes, a normal game (game_minutes) starts from then.
                self._play.attract_until = self._play.ends = now + s.lure_minutes * 60
                return Command(0.0, max(s.min_pitch_deg, 15.0), (0.0, 0.0), False, None, State.PLAYING)
            if not s.auto_mode and self._manual_start_until is None:
                # Not looking for a game: hold still, looking a little down.
                return Command(0.0, max(s.min_pitch_deg, 15.0), (0.0, 0.0), False, None, State.WATCHING)
            # Mostly still (the camera already sees ~90 degrees); once a minute a slow glance to
            # each side to look for the cat.
            phase = now % LOOK_AROUND_EVERY_S
            yaw = 0.0
            if phase < LOOK_AROUND_S:
                yaw = 0.7 * s.max_yaw_deg * math.sin(2 * math.pi * phase / LOOK_AROUND_S)
            return Command(yaw, max(s.min_pitch_deg, 15.0), (0.0, 0.0), False, None, State.WATCHING)

        if self._spotted_since is None:
            self._spotted_since = now
        yaw, pitch = self._look_at(cat.xy, s)
        cmd = Command(yaw, pitch, (0.0, 0.0), False, None, State.WATCHING)

        confirmed = now - self._spotted_since >= SPOT_CONFIRM_S
        manual = self._manual_start_until is not None
        if confirmed and (manual or self.auto_start_blocker(s, wall) is None):
            self._start_game(now, cat, s)
        return cmd

    def _look_at(self, xy: Vec, s: Settings) -> tuple[float, float]:
        yaw, pitch = geometry.floor_to_head_angles(xy, s.floor_z)
        return float(np.clip(yaw, -s.max_yaw_deg, s.max_yaw_deg)), float(np.clip(pitch, s.min_pitch_deg, MAX_PITCH_DEG))

    # --- playing ---

    def cue(self, what: str) -> None:
        if len(self.cues) < 5:
            self.cues.append(what)

    def _start_game(self, now: float, cat: CatObs, s: Settings) -> None:
        self.cue("start")
        self._manual_start_until = None
        self.state = State.PLAYING
        dot = self._pick_waypoint(cat.xy, cat.xy, s)
        if dot is None:
            dot = cat.xy * 0.6
        self._play = _Play(started=now, ends=now + s.game_minutes * 60, dot=np.array(dot, dtype=float))
        self._play.last_cat_seen = cat.t
        self._lit = False
        self._set_mode(Mode.WIGGLE, now, cat.xy, s)  # first catch its eye: a dot twitching on the spot
        self._play.mode_until = now + self.rng.uniform(3.0, 4.0)

    def _end_game(self, wall: dt.datetime, now: float) -> None:
        if self._play is not None and now - self._play.started >= MIN_GAME_TO_COUNT_S:
            self.store.record_game(wall)
        self._play = None
        self._spotted_since = None
        self._stop_requested = False
        self.state = State.WATCHING

    def _in_play_area(self, xy: Vec, s: Settings) -> bool:
        r = float(np.hypot(xy[0], xy[1]))
        r_min = s.robot_height_m / math.tan(math.radians(MAX_PITCH_DEG))
        r_max = min(s.max_range_m, s.robot_height_m / math.tan(math.radians(s.min_pitch_deg)))
        yaw = math.degrees(math.atan2(xy[1], xy[0]))
        return r_min <= r <= r_max and abs(yaw) <= s.max_yaw_deg

    def laser_model(self, s: Settings) -> aiming.LaserModel:
        """The measured beam if calibrated for this mount, else the documented mount position."""
        return laser_model_for(self.store)

    def _beam_origin(self, xy: Vec, s: Settings) -> Vec:
        """Where the beam leaves the head when aimed at ``xy`` (world frame; yaw is what matters)."""
        yaw = math.degrees(math.atan2(xy[1], xy[0]))
        return aiming.head_rotation(yaw, 0.0) @ self.laser_model(s).origin

    def _beam_ok(self, dot: Vec, pitch: float, s: Settings) -> bool:
        """The beam hits the floor at a reachable spot: not almost level, into the room."""
        beam_down_deg = math.degrees(math.atan2(-s.floor_z, float(np.hypot(dot[0], dot[1]))))
        return beam_down_deg >= s.min_pitch_deg and pitch <= MAX_PITCH_DEG + 5.0

    def _is_safe(self, xy: Vec, cat_xy: Vec, s: Settings, margin: float = 0.0) -> bool:
        return self._in_play_area(xy, s) and geometry.beam_is_safe(
            xy, cat_xy, s.floor_z, s.cat_radius_m + margin, s.cat_height_m, s.dot_near_m * SAFE_MIN + margin,
            beam_origin=self._beam_origin(xy, s),
        )

    @staticmethod
    def _in_view(xy: Vec, cat_xy: Vec, cone_deg: float = VIEW_CONE_DEG) -> bool:
        diff = math.atan2(xy[1], xy[0]) - math.atan2(cat_xy[1], cat_xy[0])
        diff = (diff + math.pi) % (2 * math.pi) - math.pi
        return abs(math.degrees(diff)) <= cone_deg

    def _good_spot(self, xy: Vec, cat_xy: Vec, s: Settings, cone_deg: float) -> bool:
        return (
            float(np.hypot(xy[0], xy[1])) >= MIN_DOT_RANGE_M
            and np.linalg.norm(xy - cat_xy) >= s.dot_near_m
            and self._in_view(xy, cat_xy, cone_deg)
            and self._is_safe(xy, cat_xy, s)
        )

    def _pick_waypoint(self, cat_xy: Vec, from_xy: Vec, s: Settings, away_from: Vec | None = None) -> Vec | None:
        """A good floor point near the cat, preferring a comfortable hop from ``from_xy``; if the
        normal view cone has none, try the wider lure cone."""
        # Best: the whole way there keeps the beam clear of the cat, so the dot can stay lit.
        for path_safe in (True, False):
            for cone in (VIEW_CONE_DEG, LURE_CONE_DEG, SIDE_CONE_DEG):
                found = self._pick_in_cone(cat_xy, from_xy, s, away_from, cone, path_safe)
                if found is not None:
                    return found
        return None

    def _pick_in_cone(
        self, cat_xy: Vec, from_xy: Vec, s: Settings, away_from: Vec | None, cone_deg: float, path_safe: bool = False
    ) -> Vec | None:
        best, best_cost = None, float("inf")
        for _ in range(60):
            if away_from is not None:
                base = math.atan2(from_xy[1] - away_from[1], from_xy[0] - away_from[0])
                ang = base + self.rng.uniform(-1.0, 1.0)
                r = self.rng.uniform(0.3, 0.7)
                cand = from_xy + r * np.array([math.cos(ang), math.sin(ang)])
            else:
                ang = self.rng.uniform(-math.pi, math.pi)
                r = self.rng.uniform(s.dot_near_m, s.dot_far_m)
                cand = cat_xy + r * np.array([math.cos(ang), math.sin(ang)])
            if not self._good_spot(cand, cat_xy, s, cone_deg):
                continue
            if path_safe and not all(
                self._is_safe(from_xy + f * (cand - from_xy), cat_xy, s) for f in (0.2, 0.4, 0.6, 0.8)
            ):
                continue
            hop = float(np.linalg.norm(cand - from_xy))
            cost = abs(hop - 0.5) + self.rng.uniform(0, 0.2)
            if cost < best_cost:
                best, best_cost = cand, cost
        return best

    def _set_mode(self, mode: Mode, now: float, cat_xy: Vec, s: Settings) -> None:
        p = self._play
        assert p is not None
        p.mode, p.waypoint, p.wiggle_center, p.dark, p.shape = mode, None, None, False, None
        if mode == Mode.DART:
            p.waypoint = self._pick_waypoint(cat_xy, p.dot, s)
            p.speed, p.mode_until = self.rng.uniform(0.6, 1.0), now + 3.0
        elif mode == Mode.FLEE:
            p.waypoint = self._pick_waypoint(cat_xy, p.dot, s, away_from=cat_xy)
            if p.waypoint is None:  # cornered: escape anywhere good
                p.waypoint = self._pick_waypoint(cat_xy, p.dot, s)
            if p.waypoint is None:  # nowhere better to go: stay and twitch
                self._set_mode(Mode.WIGGLE, now, cat_xy, s)
                return
            p.speed, p.mode_until = 1.1, now + 2.0
        elif mode == Mode.CREEP:
            target = p.dot + self.rng.uniform(0.12, 0.3) * self._unit(self.rng.uniform(-math.pi, math.pi))
            p.waypoint = target if self._good_spot(target, cat_xy, s, LURE_CONE_DEG) else None
            p.speed, p.mode_until = self.rng.uniform(0.08, 0.16), now + self.rng.uniform(2.0, 4.0)
        elif mode == Mode.SHAPE:
            p.shape = self.rng.choice(["eight", "square", "circle"])
            p.shape_origin, p.shape_t0 = p.dot.copy(), now
            p.shape_size = self.rng.uniform(0.12, 0.2)
            p.shape_angle = self.rng.uniform(-math.pi, math.pi)
            p.shape_period = self.rng.uniform(2.5, 3.5)
            p.speed, p.mode_until = 0.0, now + p.shape_period * self.rng.choice([1, 2])
            self.cue("shape")
        elif mode == Mode.WIGGLE:
            p.wiggle_center = p.dot.copy()
            p.speed, p.mode_until = 0.0, now + self.rng.uniform(1.0, 2.0)
        elif mode == Mode.PAUSE:
            p.speed, p.mode_until = 0.0, now + self.rng.uniform(0.3, 1.0)
        elif mode == Mode.HIDE:
            p.speed, p.mode_until = 0.0, now + self.rng.uniform(0.8, 2.2)
        elif mode == Mode.LAND:
            p.speed, p.mode_until = 0.0, p.ends

    @staticmethod
    def _unit(angle: float) -> Vec:
        return np.array([math.cos(angle), math.sin(angle)])

    def _next_mode(self, now: float, cat_xy: Vec, s: Settings) -> None:
        p = self._play
        assert p is not None
        if p.mode == Mode.HIDE:  # reappear somewhere else
            jump = self._pick_waypoint(cat_xy, p.dot, s)
            if jump is not None:
                p.dot = jump
            self._set_mode(Mode.PAUSE, now, cat_xy, s)
            # Freeze a moment on reappearing (like prey that just popped out). It also gives the
            # live aim check a still dot: the head turns, waits, and the laser comes on.
            p.mode_until = now + self.rng.uniform(1.2, 2.2)
            return
        choice = self.rng.choices(
            [Mode.DART, Mode.PAUSE, Mode.CREEP, Mode.WIGGLE, Mode.SHAPE], weights=[35, 12, 15, 20, 18]
        )[0]  # (HIDE only when cornered)
        self._set_mode(choice, now, cat_xy, s)
        if choice == Mode.DART:
            self.cue("chase")

    def _play_tick(self, now: float, wall: dt.datetime, cat: CatObs | None, cat_fresh: bool, s: Settings) -> Command:
        p = self._play
        assert p is not None
        if cat is not None:
            p.last_cat_seen = max(p.last_cat_seen, cat.t)
        out_of_time = now >= p.ends and not s.nonstop
        attracting = now < p.attract_until
        if attracting and cat_fresh and cat is not None and cat.t > p.started:  # lured it: now the real game
            p.attract_until, attracting = now, False
            p.ends = now + s.game_minutes * 60
        cat_lost = now - p.last_cat_seen > CAT_LOST_END_S and not attracting
        if self._stop_requested or out_of_time or cat_lost:
            self._end_game(wall, now)
            return self._watch(now, wall, cat if cat_fresh else None, s)

        if not cat_fresh and now - p.last_cat_seen > CAT_WAIT_S and not attracting:
            p.mode_until += self._dt  # the current move resumes when the cat is back
            if p.shape is not None:
                p.shape_t0 += self._dt
            if not p.lost_cued:
                p.lost_cued = True
                self.cue("lost")
            yaw, pitch = aiming.aim(self.laser_model(s), p.dot, s.floor_z, s.laser_yaw_offset_deg, s.laser_pitch_offset_deg)
            on = self._beam_ok(p.dot, pitch, s)  # the dot stays lit where it is, for the cat to come back to
            self.laser_off_reason = None if on else "dot out of reach"
            return Command(yaw, pitch, (0.0, 0.0), on, p.dot.copy(), State.PLAYING, p.mode)

        cat_xy = cat.xy if cat is not None else p.dot
        if attracting and not cat_fresh:
            cat_xy = np.array(ATTRACT_SPOT)  # play around a pretend cat in front of the robot
        if cat_fresh:
            p.lost_cued = False
        if not s.nonstop and now >= p.ends - LAND_S and p.mode != Mode.LAND:
            self._set_mode(Mode.LAND, now, cat_xy, s)
        elif cat_fresh and p.mode not in (Mode.FLEE, Mode.LAND, Mode.HIDE):
            too_close = np.linalg.norm(p.dot - cat_xy) < s.dot_near_m * FLEE_AT
            unsafe = not self._is_safe(p.dot, cat_xy, s)
            nearly = unsafe or not self._is_safe(p.dot, cat_xy, s, margin=EARLY_ESCAPE_M)
            if too_close or nearly:
                self._set_mode(Mode.FLEE, now, cat_xy, s)
                self.cue("near")
                if p.mode == Mode.FLEE:
                    p.dark = False  # the dot runs away visibly; it never vanishes
            elif not self._in_view(p.dot, cat_xy, LURE_CONE_DEG) and p.mode != Mode.DART:
                self._set_mode(Mode.DART, now, cat_xy, s)  # cat walked off: come back to it
        if now >= p.mode_until and p.mode != Mode.LAND:
            self._next_mode(now, cat_xy, s)

        dt_s = self._dt
        if p.waypoint is not None and p.speed > 0:
            delta = p.waypoint - p.dot
            dist = float(np.linalg.norm(delta))
            step = p.speed * dt_s
            if dist <= step:
                p.dot = p.waypoint.copy()
                if p.mode in (Mode.DART, Mode.FLEE):
                    was_dark = p.dark
                    self._set_mode(Mode.PAUSE, now, cat_xy, s)
                    if was_dark:  # reappear and freeze a moment (also lets the live aim check measure)
                        p.mode_until = now + self.rng.uniform(1.2, 2.2)
            else:
                p.dot = p.dot + delta / dist * step
                r = float(np.hypot(*p.dot))
                if 1e-6 < r < MIN_DOT_RANGE_M:  # a straight path between two spots can cut inside the ring
                    p.dot = p.dot * (MIN_DOT_RANGE_M / r)
        elif p.mode == Mode.SHAPE and p.shape_origin is not None and p.shape is not None:
            u = ((now - p.shape_t0) / p.shape_period) % 1.0
            off = _shape_offset(p.shape, u, p.shape_size)
            c, sn = math.cos(p.shape_angle), math.sin(p.shape_angle)
            p.dot = p.shape_origin + np.array([c * off[0] - sn * off[1], sn * off[0] + c * off[1]])
            r = float(np.hypot(*p.dot))
            if 1e-6 < r < MIN_DOT_RANGE_M:
                p.dot = p.dot * (MIN_DOT_RANGE_M / r)
        elif p.mode == Mode.WIGGLE and p.wiggle_center is not None:
            # Slow enough that the head really follows (a 6 Hz jitter was smoothed away to nothing).
            phase = 2 * math.pi * 1.5 * now
            p.dot = p.wiggle_center + 0.05 * np.array([math.sin(phase), math.cos(1.3 * phase)])

        yaw, pitch = aiming.aim(
            self.laser_model(s), p.dot, s.floor_z, s.laser_yaw_offset_deg, s.laser_pitch_offset_deg
        )
        beam_down_deg = math.degrees(math.atan2(-s.floor_z, float(np.hypot(p.dot[0], p.dot[1]))))
        # Lit for the whole game (the owner's choice: a steady dot is what interests the cat). The dot's path
        # still keeps away from the cat, but nothing switches it off except a beam that would leave the floor.
        laser_on = self._lit = self._beam_ok(p.dot, pitch, s)
        self.laser_off_reason = None if laser_on else "dot out of reach (beam too flat or too steep)"
        return Command(yaw, pitch, (0.0, 0.0), laser_on, p.dot.copy(), State.PLAYING, p.mode)

    # --- status ---

    def _update_status(self, now: float, wall: dt.datetime, cat_fresh: bool, cmd: Command, s: Settings) -> None:
        blocker = self.auto_start_blocker(s, wall)
        self.status = Status(
            state=self.state.value,
            mode=cmd.mode.value if cmd.mode else None,
            cat_visible=cat_fresh,
            laser_on=cmd.laser_on,
            game_seconds_left=(self._play.ends - now) if self._play and not s.nonstop else None,
            games_today=self.store.games_today(wall),
            auto_start="ready" if blocker is None else blocker,
            manual_start_pending=self._manual_start_until is not None,
            luring_seconds_left=(self._play.attract_until - now)
            if self._play and now < self._play.attract_until else None,
            laser_off_reason=self.laser_off_reason if self.state == State.PLAYING else None,
        )
