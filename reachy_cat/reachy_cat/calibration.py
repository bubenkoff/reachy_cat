"""Laser setup procedures and the live aim check.

Procedures run inside the control loop (the only code that moves the head or switches the laser):
each control tick calls ``ProcedureRunner.tick(now)``, which advances the active procedure one
step and returns where the head should look and whether the laser may be on.

- ``MountHelper``: while you attach the laser, the head holds still and the laser blinks; each
  blink measures where the beam points and says how far to move the laser's front end.
- ``Calibrate``: ~20 s, 9 head poses, the dot found by blinking; fits the beam (aiming.fit_beam).
- ``AimTest``: puts the dot on a floor spot (tapped in the live picture) and measures the error.

``AimMonitor`` checks the aim during games, for free: whenever the laser comes back on with the
head still, it compares a picture from just before with one just after.

Laser safety in procedures: the laser is only on in short blinks (and 3 s for the aim test), never
while a cat (or, except in the mounting helper, a person) is in view, and the beam always points
at the floor at least ``min_pitch_deg`` down.
"""

from __future__ import annotations

import collections
import datetime as dt
import logging
import math
import threading
from dataclasses import dataclass, field
from typing import Iterator, Protocol

import numpy as np
import numpy.typing as npt

from . import aiming, geometry
from .config import Calibration, Store
from .dot import Dot, find_dot

log = logging.getLogger(__name__)

LATENCY_S = 0.3  # camera pictures arrive this late; slow pipelines get a second try with more
SETTLE_TOL_DEG = 1.0
MOUNT_GOOD_DEG = 4.0  # mounting helper: within this, calibration handles the rest
MOUNT_PERFECT_DEG = 1.5
UNIT_LENGTH_MM = 32.0  # M5Stack Laser TX Unit: 32 x 24 x 8 mm


@dataclass(frozen=True)
class Frame:
    """A camera picture with the head pose and camera model at the moment it was taken."""

    t: float  # monotonic seconds
    image: npt.NDArray[np.uint8]
    pose: npt.NDArray[np.float64]  # 4x4 head pose (world <- head)
    cam: geometry.CameraModel


class Context(Protocol):
    def latest_frame(self) -> Frame | None: ...
    def head_pose(self) -> npt.NDArray[np.float64] | None: ...
    def hazard(self, people: bool) -> str | None: ...


@dataclass
class Step:
    yaw_deg: float
    pitch_deg: float
    laser_on: bool


class ProcedureError(Exception):
    pass


def laser_model_for(store: Store) -> aiming.LaserModel:
    """The measured beam if calibrated for the current mount side, else the documented mount."""
    c, s = store.calibration, store.settings
    if c is not None and c.laser_mount == s.laser_mount:
        return aiming.LaserModel.from_lists(c.origin, c.direction)
    return aiming.LaserModel.planned(s.laser_mount)


def rotation_gap_deg(a: npt.NDArray[np.float64], b: npt.NDArray[np.float64]) -> float:
    c = (np.trace(a[:3, :3].T @ b[:3, :3]) - 1.0) / 2.0
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def dot_on_floor(dot: Dot, frame: Frame, floor_z: float) -> npt.NDArray[np.float64] | None:
    return geometry.pixel_to_floor(dot.u, dot.v, frame.cam, frame.pose, floor_z)


# --- procedures --------------------------------------------------------------------------------


class Procedure:
    name = ""
    timeout_s = 120.0
    pause_for_people = True

    def __init__(self, ctx: Context, store: Store):
        self.ctx, self.store = ctx, store
        s = store.settings
        self.yaw, self.pitch = 0.0, max(20.0, s.min_pitch_deg + 6.0)
        self.now = 0.0
        self.started: float | None = None
        self.message = "Starting..."
        self.error: str | None = None
        self.paused: str | None = None
        self.done = False
        self.progress = 0.0
        self.result: dict = {}
        self.guide: dict = {}  # drawing hints for the live picture (floor points, see perception)
        self._laser = False
        self._laser_t = -1e9
        self._hazard_t = -1e9
        self._latency = LATENCY_S  # grows if this robot's pictures turn out to arrive later
        self._gen: Iterator[None] | None = None

    # control-loop interface
    def step(self, now: float) -> Step:
        self.now = now
        if self.started is None:
            self.started = now
            self._gen = self.run()
        hazard = self.ctx.hazard(self.pause_for_people)
        if hazard and self._laser:
            self._hazard_t = now
        if not self.done:
            if now - self.started > self.timeout_s:
                self.fail("Took too long; stopped.")
            else:
                try:
                    next(self._gen)  # type: ignore[arg-type]
                except StopIteration:
                    self.done = True
                except ProcedureError as e:
                    self.fail(str(e))
        laser = self._laser and not self.done and hazard is None
        return Step(self.yaw, self.pitch, laser)

    def run(self) -> Iterator[None]:
        raise NotImplementedError
        yield

    def fail(self, message: str) -> None:
        self.error = self.message = message
        self.done = True
        self._laser = False

    def stop(self) -> None:
        if not self.done:
            self.message = "Stopped."
        self.done = True
        self._laser = False

    def status(self) -> dict:
        return {
            "name": self.name,
            "active": not self.done,
            "message": self.paused or self.message,
            "error": self.error,
            "progress": round(self.progress, 2),
            "result": self.result,
        }

    # building blocks (generators: ``x = yield from self.helper()``)
    def set_laser(self, on: bool) -> None:
        if on != self._laser:
            self._laser = on
            self._laser_t = self.now

    def wait(self, seconds: float) -> Iterator[None]:
        end = self.now + seconds
        while self.now < end:
            yield

    def settle(self, extra_s: float = 0.3) -> Iterator[None]:
        """Wait until the head has arrived at (yaw, pitch)."""
        target = aiming.head_rotation(self.yaw, self.pitch)
        t0 = self.now
        while self.now - t0 < 4.0:
            pose = self.ctx.head_pose()
            if pose is not None and rotation_gap_deg(pose[:3, :3], target) < SETTLE_TOL_DEG:
                break
            yield
        yield from self.wait(extra_s)

    def wait_clear(self) -> Iterator[None]:
        """Laser off while a cat (or a person) is in view; continue 2 s after it's gone."""
        clear_since: float | None = None
        while True:
            hazard = self.ctx.hazard(self.pause_for_people)
            if hazard:
                self.set_laser(False)
                self.paused = f"Paused: {hazard} in front of the robot. The laser stays off until they leave."
                clear_since = None
            elif self.paused is None:
                return
            else:
                clear_since = clear_since if clear_since is not None else self.now
                if self.now - clear_since >= 2.0:
                    self.paused = None
                    return
            yield

    def frame_after(self, t: float, max_wait_s: float = 3.0) -> Iterator[None]:
        t0 = self.now
        while True:
            f = self.ctx.latest_frame()
            if f is not None and f.t >= t:
                return f  # type: ignore[return-value]
            if self.now - t0 > max_wait_s:
                raise ProcedureError("No camera picture. Is the camera working?")
            yield

    def blink(self, latency: float) -> Iterator[None]:
        """Pictures with the laser off, then on, at the current head pose. None if spoiled."""
        start = self.now
        self.set_laser(False)
        off = yield from self.frame_after(self._laser_t + latency)
        self.set_laser(True)
        on = yield from self.frame_after(self._laser_t + latency)
        self.set_laser(False)
        if self._hazard_t >= start or rotation_gap_deg(off.pose, on.pose) > 0.5:  # type: ignore[attr-defined]
            return None  # type: ignore[return-value]
        return off, on  # type: ignore[return-value]

    def measure_dot(self, latency: float, near=None, radius=None, blinks: int = 2) -> Iterator[None]:  # type: ignore[no-untyped-def]
        """Find the dot with ``blinks`` blinks that agree. Returns (Dot, on-frame) or None."""
        found: list[tuple[Dot, Frame]] = []
        for _ in range(blinks):
            yield from self.wait_clear()
            pair = yield from self.blink(latency)
            if pair is None:
                return None  # type: ignore[return-value]
            off, on = pair  # type: ignore[misc]
            d = find_dot(off.image, on.image, near, radius)
            if d is None:
                return None  # type: ignore[return-value]
            found.append((d, on))
        us = [d.u for d, _ in found]
        vs = [d.v for d, _ in found]
        tol = 4.0 * found[-1][1].cam.width / 1280
        if max(us) - min(us) > tol or max(vs) - min(vs) > tol:
            return None  # type: ignore[return-value]
        last = found[-1][0]
        avg = Dot(float(np.mean(us)), float(np.mean(vs)), last.peak, last.snr, last.area)
        return avg, found[-1][1]  # type: ignore[return-value]

    def measure_with_retry(self, **kw) -> Iterator[None]:  # type: ignore[no-untyped-def]
        """Measure; if nothing is seen, retry once waiting longer for pictures, and keep that wait
        for the next measurements if it helped (slow video pipeline)."""
        for latency in sorted({self._latency, 2.5 * LATENCY_S}):
            if latency < self._latency:
                continue
            m = yield from self.measure_dot(latency, **kw)
            if m is not None:
                self._latency = latency
                return m  # type: ignore[return-value]
        return None  # type: ignore[return-value]


class MountHelper(Procedure):
    """Live guidance while attaching the laser. Runs until stopped (or 10 minutes)."""

    name = "mount"
    timeout_s = 600.0
    pause_for_people = False  # your hands are at the robot's head; cats still pause it

    def run(self) -> Iterator[None]:
        s = self.store.settings
        planned = aiming.LaserModel.planned(s.laser_mount)
        yield from self.settle()
        self.message = "Blinking the laser. Adjust it until the dot sits in the green circle."
        misses = 0
        while True:
            m = yield from self.measure_dot(LATENCY_S, blinks=1)
            pose = self.ctx.head_pose()
            if pose is None:
                yield
                continue
            ideal = aiming.beam_hit_pose(planned, pose[:3, :3], pose[:3, 3], s.floor_z)
            if m is None:
                misses += 1
                self.result = {
                    "seen": False,
                    "hint": "I can't see the dot. Is the laser on the side of the head, lens forward, "
                    "and is the dot on the floor in front of the robot?" if misses >= 3 else "Looking for the dot...",
                }
                self.guide = {"ideal": ideal, "measured": None, "tolerance_m": self._tol_m(ideal, s.floor_z)}
                continue
            misses = 0
            dot, frame = m
            floor = dot_on_floor(dot, frame, s.floor_z)
            if floor is None:
                continue
            # Beam direction in the head frame, from where the laser is mounted to the dot.
            p_head = (np.linalg.inv(frame.pose) @ np.array([floor[0], floor[1], s.floor_z, 1.0]))[:3]
            v = p_head - planned.origin
            left = math.degrees(math.atan2(v[1], v[0]))
            down = math.degrees(math.atan2(-v[2], math.hypot(v[0], v[1])))
            self.result = self._advice(left, down)
            self.guide = {"ideal": ideal, "measured": floor, "tolerance_m": self._tol_m(ideal, s.floor_z)}

    @staticmethod
    def _tol_m(ideal, floor_z: float) -> float:  # type: ignore[no-untyped-def]
        if ideal is None:
            return 0.0
        dist = math.hypot(float(np.hypot(ideal[0], ideal[1])), floor_z)
        return dist * math.tan(math.radians(MOUNT_GOOD_DEG))

    @staticmethod
    def _advice(left_deg: float, down_deg: float) -> dict:
        err = math.hypot(left_deg, down_deg)
        mm = lambda deg: abs(UNIT_LENGTH_MM * math.tan(math.radians(deg)))  # noqa: E731  front end vs back end
        hints = []
        if abs(left_deg) > MOUNT_PERFECT_DEG / 2:
            way = "right" if left_deg > 0 else "left"
            hints.append(f"turn the front (lens) end {mm(left_deg):.1f} mm toward the robot's {way}")
        if abs(down_deg) > MOUNT_PERFECT_DEG / 2:
            way = "up" if down_deg > 0 else "down"
            hints.append(f"move the front end {mm(down_deg):.1f} mm {way}")
        if err <= MOUNT_PERFECT_DEG:
            verdict, text = "perfect", "Perfect. Press it on firmly, then run Calibrate."
        elif err <= MOUNT_GOOD_DEG:
            verdict = "good"
            text = "Good enough: calibration handles the rest. For perfect: " + " and ".join(hints) + "."
        else:
            verdict, text = "adjust", "Adjust: " + " and ".join(hints) + "."
        return {
            "seen": True,
            "left_deg": round(left_deg, 1),
            "down_deg": round(down_deg, 1),
            "error_deg": round(err, 1),
            "verdict": verdict,
            "hint": text,
        }


class Calibrate(Procedure):
    """Measure the beam: blink at 9 head poses, find the dot each time, fit the beam line."""

    name = "calibrate"
    timeout_s = 180.0

    def poses(self) -> list[tuple[float, float]]:
        p0 = min(20.0, max(14.0, self.store.settings.min_pitch_deg + 4.0))
        rows = [p0, p0 + 7.0, p0 + 14.0]
        out = []
        for i, pitch in enumerate(rows):
            yaws = [-15.0, 0.0, 15.0] if i % 2 == 0 else [15.0, 0.0, -15.0]
            out += [(y, pitch) for y in yaws]
        return out

    def run(self) -> Iterator[None]:
        s = self.store.settings
        planned = aiming.LaserModel.planned(s.laser_mount)
        poses = self.poses()
        points: list[npt.NDArray[np.float64]] = []
        for i, (yaw, pitch) in enumerate(poses):
            self.progress = i / len(poses)
            self.message = f"Measuring spot {i + 1} of {len(poses)}..."
            self.yaw, self.pitch = yaw, pitch
            yield from self.settle()
            m = yield from self.measure_with_retry()
            if m is None:
                continue
            dot, frame = m
            floor = dot_on_floor(dot, frame, s.floor_z)
            if floor is None:
                continue
            points.append((np.linalg.inv(frame.pose) @ np.array([floor[0], floor[1], s.floor_z, 1.0]))[:3])
            self.guide = {"measured": floor}
        self.progress = 1.0
        self.yaw, self.pitch = 0.0, poses[0][1]
        self._finish(points, len(poses), planned, s.floor_z)
        yield from self.settle(extra_s=0.0)

    def _finish(self, points, n: int, planned: aiming.LaserModel, floor_z: float) -> None:  # type: ignore[no-untyped-def]
        s = self.store.settings
        if len(points) < 5:
            raise ProcedureError(
                f"Found the dot at only {len(points)} of {n} spots. Check that the laser points forward along "
                "the floor (run the mounting helper), the room isn't very bright, and nothing moves in front of "
                "the robot; then try again."
            )
        fit = aiming.fit_beam(points, planned.origin)
        assert fit is not None
        off_axis = math.degrees(math.acos(min(1.0, float(np.dot(fit.model.direction, aiming.CAMERA_AXIS_HEAD)))))
        if fit.rms_m > 0.04:
            raise ProcedureError(
                f"The measurements disagree by about {fit.rms_m * 100:.0f} cm. Is the laser loose, or did something "
                "move in front of the robot? Fix it firmly and try again."
            )
        if off_axis > 12.0:
            raise ProcedureError(
                f"The laser points {off_axis:.0f} degrees away from the camera's direction. Straighten it with the "
                "mounting helper (under 4 degrees), then calibrate again."
            )
        if fit.distance_from_mount_m > 0.05:
            raise ProcedureError(
                f"The beam passes {fit.distance_from_mount_m * 100:.0f} cm from where the laser should be. Check the "
                f"settings 'Laser is on the robot's {s.laser_mount} side' and 'Head height' ({s.robot_height_m:.3f} m), "
                "or the mounting position (mounting.md)."
            )
        self.store.save_calibration(
            Calibration(
                origin=[float(x) for x in fit.model.origin],
                direction=[float(x) for x in fit.model.direction],
                rms_cm=round(fit.rms_m * 100, 2),
                spots=fit.used,
                robot_height_m=s.robot_height_m,
                laser_mount=s.laser_mount,
                when=dt.datetime.now().isoformat(timespec="seconds"),
            )
        )
        left, down = fit.model.angles_from_camera_deg()
        self.result = {
            "rms_cm": round(fit.rms_m * 100, 1),
            "spots": fit.used,
            "of": n,
            "left_deg": round(left, 1),
            "down_deg": round(down, 1),
        }
        self.message = (
            f"Calibrated from {fit.used} of {n} spots: the dot lands within about {max(fit.rms_m * 100, 0.5):.1f} cm. "
            f"(Your laser points {abs(left):.1f} degrees {'left' if left > 0 else 'right'} and "
            f"{abs(down):.1f} degrees {'down' if down > 0 else 'up'} of the camera; that's now accounted for.)"
        )
        log.info("Calibration saved: %s", self.result)


class AimTest(Procedure):
    """Put the dot on a floor point and measure where it really lands."""

    name = "aim"
    timeout_s = 30.0

    def __init__(self, ctx: Context, store: Store, target_xy: npt.ArrayLike):
        super().__init__(ctx, store)
        self.target = np.asarray(target_xy, dtype=np.float64)

    def run(self) -> Iterator[None]:
        s = self.store.settings
        dist = float(np.hypot(*self.target))
        far = s.robot_height_m / math.tan(math.radians(s.min_pitch_deg))
        near = s.robot_height_m / math.tan(math.radians(35.0))
        if not near <= dist <= min(far, s.max_range_m):
            raise ProcedureError(f"Tap the floor between {near:.2f} m and {min(far, s.max_range_m):.2f} m from the robot.")
        model = laser_model_for(self.store)
        self.yaw, self.pitch = aiming.aim(model, self.target, s.floor_z, s.laser_yaw_offset_deg, s.laser_pitch_offset_deg)
        self.message = "Aiming..."
        self.guide = {"target": self.target}
        yield from self.settle()
        pose = self.ctx.head_pose()
        frame = self.ctx.latest_frame()
        near_px = None
        if pose is not None and frame is not None:
            near_px = geometry.project_point([*self.target, s.floor_z], frame.cam, pose)
        radius = 0.15 * frame.cam.width if frame is not None else None
        m = yield from self.measure_with_retry(near=near_px, radius=radius if near_px else None)
        if m is None:
            self.result = {"seen": False}
            self.message = "The dot is on (look at the floor), but I couldn't see it in the picture to measure it."
        else:
            dot, f = m
            landed = dot_on_floor(dot, f, s.floor_z)
            if landed is not None:
                err = float(np.linalg.norm(landed - self.target))
                self.result = {"seen": True, "error_cm": round(err * 100, 1)}
                self.guide = {"target": self.target, "measured": landed}
                self.message = f"The dot landed {err * 100:.1f} cm from where you tapped."
        yield from self.wait_clear()
        self.set_laser(True)  # show it for a few seconds
        yield from self.wait(3.0)
        self.set_laser(False)


class ProcedureRunner:
    """Owns the active procedure. ``request``/``stop`` may be called from the web thread."""

    def __init__(self, ctx: Context, store: Store):
        self.ctx, self.store = ctx, store
        self._lock = threading.Lock()
        self._request: tuple[str, dict] | None = None
        self.current: Procedure | None = None
        self.last: Procedure | None = None
        self.finished_ok: str | None = None  # name of the last procedure that ended without error

    def request(self, name: str, **kwargs) -> None:  # type: ignore[no-untyped-def]
        with self._lock:
            self._request = (name, kwargs)

    def stop(self) -> None:
        self.request("stop")

    @property
    def active(self) -> bool:
        return self.current is not None

    def tick(self, now: float) -> Step | None:
        with self._lock:
            req, self._request = self._request, None
        if req is not None:
            name, kwargs = req
            if self.current is not None:
                self.current.stop()
                self.last, self.current = self.current, None
            if name != "stop":
                cls = {"mount": MountHelper, "calibrate": Calibrate, "aim": AimTest}[name]
                self.current = cls(self.ctx, self.store, **kwargs)
        if self.current is None:
            return None
        step = self.current.step(now)
        if self.current.done:
            if self.current.error is None:
                self.finished_ok = self.current.name
            self.last, self.current = self.current, None
            step.laser_on = False
        return step

    def status(self) -> dict | None:
        p = self.current or self.last
        return p.status() if p is not None else None

    def guide(self) -> dict:
        p = self.current
        return p.guide if p is not None else {}


# --- live aim check during games ----------------------------------------------------------------


@dataclass
class AimMonitor:
    """Measures the aim error whenever the laser comes back on during play (no extra blinking)."""

    ctx: Context
    drift_m: float = 0.06
    min_samples: int = 5
    errors: collections.deque = field(default_factory=lambda: collections.deque(maxlen=12))

    def __post_init__(self) -> None:
        self._prev_on = False
        self._off_t = -1e9
        self._off_frame: Frame | None = None
        self._candidate: Frame | None = None
        self._pending: tuple[float, npt.NDArray[np.float64], Frame] | None = None
        self.stats: collections.Counter = collections.Counter()  # why checks happened or not

    def reset(self) -> None:
        self.errors.clear()

    def update(self, now: float, laser_on: bool, dot_xy, floor_z: float, still_since: float | None) -> None:  # type: ignore[no-untyped-def]
        f = self.ctx.latest_frame()
        if not laser_on:
            if self._prev_on:
                self._off_t, self._off_frame, self._candidate = now, None, None
            self._pending = None
            if f is not None and still_since is not None and f.t >= max(self._off_t, still_since) + LATENCY_S:
                # Use it only once the head has visibly stopped: same pose as the previous picture.
                c = self._candidate
                if c is not None and f.t > c.t and rotation_gap_deg(c.pose, f.pose) < 0.2:
                    self._off_frame = f
                elif c is None or f.t > c.t:
                    self._candidate, self._off_frame = f, None
        elif not self._prev_on:  # the laser just came on
            self.stats["laser_on"] += 1
            if self._off_frame is not None and dot_xy is not None:
                self._pending = (now, np.array(dot_xy, dtype=np.float64), self._off_frame)
            else:
                self.stats["no_off_picture"] += 1
        elif self._pending is not None:
            t_on, target, off = self._pending
            if dot_xy is None or np.linalg.norm(np.asarray(dot_xy) - target) > 0.02:
                self._pending = None  # the dot moved on before we got a picture
                self.stats["dot_moved"] += 1
            elif f is not None and f.t >= t_on + LATENCY_S:
                self._pending = None
                self._evaluate(off, f, target, floor_z)
        self._prev_on = laser_on

    def _evaluate(self, off: Frame, on: Frame, target, floor_z: float) -> None:  # type: ignore[no-untyped-def]
        if rotation_gap_deg(off.pose, on.pose) > 0.5:
            self.stats["head_moved"] += 1
            return
        px = geometry.project_point([target[0], target[1], floor_z], on.cam, on.pose)
        if px is None:
            return
        d = find_dot(off.image, on.image, near=px, radius=0.1 * on.cam.width)
        if d is None:
            self.stats["dot_not_seen"] += 1
            return
        self.stats["measured"] += 1
        landed = dot_on_floor(d, on, floor_z)
        if landed is not None:
            self.errors.append(float(np.linalg.norm(landed - target)))

    @property
    def drifted(self) -> bool:
        return len(self.errors) >= self.min_samples and float(np.median(self.errors)) > self.drift_m

    def status(self) -> dict:
        n = len(self.errors)
        return {
            "samples": n,
            "median_cm": round(float(np.median(self.errors)) * 100, 1) if n else None,
            "drifted": self.drifted,
            "stats": dict(self.stats),
        }
