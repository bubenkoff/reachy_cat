"""Reachy Cat: plays with your cat using a laser mounted on Reachy Mini's head.

Threads:
- control loop (``ReachyCat.run``): the only code that moves the robot or switches the laser;
  it runs either the game or a laser setup procedure (mounting help, calibration, aim test);
- perception (``perception.Perception``): camera -> cat position, people in view, preview image;
- settings web server (started by ``ReachyMiniApp``): phone UI + ``web.register_routes``.
"""

from __future__ import annotations

import collections
import datetime as dt
import logging
import math
import os
import threading
import time

import numpy as np
from reachy_mini import ReachyMini, ReachyMiniApp


def _trust_internal_names() -> None:
    """Let the page open as ``<host>.internal`` (a home router's DNS name, reachable over a VPN), not only ``.local``.

    The SDK's guard against DNS rebinding accepts IPs and ``.local`` because those can never be a public
    attacker's name. ``.internal`` is reserved by ICANN for private use and is never delegated either, so the
    same reasoning holds. Only this app's page is affected; the daemon keeps its own check.
    """
    try:
        from reachy_mini.daemon.app import middleware
    except ImportError:
        return
    original = middleware._is_local_name
    if getattr(original, "_reachy_cat", False):
        return

    def is_local_name(host: str) -> bool:
        return original(host) or host.lower().rstrip(".").endswith(".internal")

    is_local_name._reachy_cat = True  # type: ignore[attr-defined]
    middleware._is_local_name = is_local_name


_trust_internal_names()
from reachy_mini.utils import create_head_pose

from .calibration import AimMonitor, ProcedureRunner
from .config import Store, in_quiet_hours
from .game import Game, State
from .laser import Laser, VirtualLaser, open_laser
from .perception import Perception
from .voice import Voice
from .web import register_routes

log = logging.getLogger(__name__)

LOOP_HZ = 50.0
MAX_HEAD_SPEED_DPS = 160.0  # head speed limit (degrees per second)
MAX_HEAD_ACCEL_DPS2 = 800.0  # and acceleration limit: smooth starts and stops keep the springy antennas calm
SETTLED_DEG = 3.0
ARRIVED_DEG = 2.5  # measured head within this of where we want it = it has arrived (with STILL_DEG)
STILL_DEG = 0.4  # measured head moved less than this over STILL_S = it is still
STILL_S = 0.2
CORRECTION_GAIN = 1.5  # 1/s: how fast a steady pose error is corrected (motors under load fall short)
CORRECTION_MAX_DEG = 10.0  # beyond this something is blocking the head: fix that instead
HEAD_DOWN_DEG = 3.0  # game: the measured head must look down at least this much for the laser to be on
AIM_ON_DEG = 12.0  # game: the laser may come on when the measured head is within this of the aim (moving or not)
AIM_KEEP_DEG = 20.0  # ... and stays on while within this (the head lags a little behind a moving dot)
SETTLE_HOLD_S = 0.6  # the laser comes (back) on only after the head has been still this long (>= picture delay + a frame)
ANTENNA_PRESS_RAD = 0.6  # pushed this far from the commanded position (sustained) = a press
ANTENNA_PRESS_S = 0.3
ANTENNA_DEBOUNCE_S = 2.0
AUTO_RECAL_QUIET_S = 60.0  # automatic recalibration only when no cat/person was seen this long


def yaw_pitch_deg(pose: np.ndarray) -> tuple[float, float]:
    """Yaw and pitch (degrees, pitch positive = looking down) of a head pose, as create_head_pose takes them."""
    R = np.asarray(pose)[:3, :3]
    return math.degrees(math.atan2(R[1, 0], R[0, 0])), math.degrees(math.asin(float(np.clip(-R[2, 0], -1.0, 1.0))))


def smooth_step(pos: float, vel: float, target: float, dt_s: float) -> tuple[float, float]:
    """One control tick toward ``target``: at most MAX_HEAD_SPEED_DPS, accelerating and braking at
    MAX_HEAD_ACCEL_DPS2 so it arrives without overshoot."""
    err = target - pos
    want = float(np.sign(err)) * min(MAX_HEAD_SPEED_DPS, (2 * MAX_HEAD_ACCEL_DPS2 * abs(err)) ** 0.5)
    vel += float(np.clip(want - vel, -MAX_HEAD_ACCEL_DPS2 * dt_s, MAX_HEAD_ACCEL_DPS2 * dt_s))
    step = vel * dt_s
    if abs(step) >= abs(err) and np.sign(step) == np.sign(err):
        return target, 0.0
    return pos + step, vel


class ReachyCat(ReachyMiniApp):
    custom_app_url: str | None = "http://0.0.0.0:8042"
    # Default media (camera + audio). For development without a camera stream, e.g. a simulator
    # whose video pipeline can't start, run with REACHY_CAT_MEDIA_BACKEND=no_media.
    request_media_backend: str | None = os.environ.get("REACHY_CAT_MEDIA_BACKEND") or None

    def run(self, reachy_mini: ReachyMini, stop_event: threading.Event) -> None:
        logging.basicConfig(level=logging.INFO)
        store = Store()
        voice = Voice(store._dir / "openai_key")
        voice.prepare(store.settings.voice_language, store.settings.cat_name, store.settings.voice_phrases)
        game = Game(store)
        perception = Perception(reachy_mini, store)
        runner = ProcedureRunner(perception, store)
        perception.fast_frames = lambda: runner.active
        perception.playing = lambda: game.state == State.PLAYING
        monitor = AimMonitor(perception)
        laser_ref: dict[str, Laser] = {"laser": open_laser(store.settings.laser_port)}
        laser_port_setting = store.settings.laser_port

        if self.settings_app is not None:
            register_routes(self.settings_app, store, game, perception, runner, monitor, laser_ref, stop_event, voice)

        try:
            reachy_mini.wake_up()
        except Exception as e:  # e.g. a slow simulator; the control loop takes over anyway
            log.warning("wake_up did not finish: %s", e)
        yaw = pitch = 0.0
        yaw_v = pitch_v = 0.0
        yaw_fix = pitch_fix = 0.0  # added to the command so the *measured* head ends up where we want it
        measured_hist: collections.deque = collections.deque()  # (t, yaw, pitch) of the measured head
        settled_since: float | None = None
        laser_was_on = False
        last_cmd_antennas = (0.0, 0.0)
        press_since: float | None = None
        last_press = 0.0
        play_reasons: collections.Counter = collections.Counter()  # per game: laser on / why off
        last_play_log = 0.0
        perception.start()
        log.info("Reachy Cat running; open %s", self.custom_app_url)
        try:
            period = 1.0 / LOOP_HZ
            next_tick = time.monotonic()
            while not stop_event.is_set():
                now = time.monotonic()
                s = store.settings

                if s.laser_port != laser_port_setting:  # re-open after a settings change
                    laser_ref["laser"].close()
                    laser_ref["laser"] = open_laser(s.laser_port)
                    laser_port_setting = s.laser_port

                step = runner.tick(now)
                if step is not None:  # a laser setup procedure has the head
                    target_yaw, target_pitch = step.yaw_deg, step.pitch_deg
                    antennas, dot_xy, want_laser = (0.0, 0.0), None, step.laser_on
                    proc = runner.status() or {}
                    text = {"mount": "mounting helper", "calibrate": "calibrating", "aim": "aim test"}.get(proc.get("name", ""), "")
                else:
                    cmd = game.tick(now, dt.datetime.now(), perception.latest_cat(), s)
                    target_yaw, target_pitch = cmd.yaw_deg, cmd.pitch_deg
                    antennas, dot_xy, want_laser = cmd.antennas, cmd.dot_xy, cmd.laser_on
                    for c in game.cues:
                        if s.voice or s.sounds:
                            voice.say(c, now, s.voice_gap_s, s.voice_language, s.cat_name, s.voice_phrases,
                                      s.voice_volume, use_voice=s.voice, use_sounds=s.sounds)
                    game.cues.clear()
                    st = game.status
                    text = st.state + (f" / {st.mode}" if st.mode else "")

                # Speed- and acceleration-limited head motion, so it stays smooth even when the target jumps.
                yaw, yaw_v = smooth_step(yaw, yaw_v, target_yaw, period)
                pitch, pitch_v = smooth_step(pitch, pitch_v, target_pitch, period)
                # Measured head: is it still, and how far from where we want it?
                arrived = False
                aim_err = float("inf")  # measured head vs. where we want it, degrees
                m_pitch = None
                measured = perception.head_pose()
                if measured is not None:
                    m_yaw, m_pitch = yaw_pitch_deg(measured)
                    measured_hist.append((now, m_yaw, m_pitch))
                    while measured_hist and now - measured_hist[0][0] > STILL_S:
                        measured_hist.popleft()
                    span = max(max(abs(h[1] - m_yaw), abs(h[2] - m_pitch)) for h in measured_hist)
                    still = now - measured_hist[0][0] >= 0.8 * STILL_S and span < STILL_DEG
                    if still and abs(yaw_v) < 1.0 and abs(pitch_v) < 1.0:
                        # Steady error (load, a pulling cable): nudge the command until the head gets there.
                        k = CORRECTION_GAIN * period
                        yaw_fix = float(np.clip(yaw_fix + k * (yaw - m_yaw), -CORRECTION_MAX_DEG, CORRECTION_MAX_DEG))
                        pitch_fix = float(np.clip(pitch_fix + k * (pitch - m_pitch), -CORRECTION_MAX_DEG, CORRECTION_MAX_DEG))
                    aim_err = max(abs(target_yaw - m_yaw), abs(target_pitch - m_pitch))
                    arrived = still and abs(yaw - m_yaw) < ARRIVED_DEG and abs(pitch - m_pitch) < ARRIVED_DEG
                head_cmd = create_head_pose(yaw=yaw + yaw_fix, pitch=pitch + pitch_fix, degrees=True)
                settled = abs(target_yaw - yaw) < SETTLED_DEG and abs(target_pitch - pitch) < SETTLED_DEG
                if settled and step is None and not laser_was_on:
                    settled = arrived  # before switching the laser on, the real head must be there and still
                settled_since = (settled_since or now) if settled else None
                reachy_mini.set_target(head=head_cmd, antennas=np.array(antennas))
                last_cmd_antennas = antennas

                if step is not None:
                    laser_on = want_laser  # the procedure waits for the head itself
                else:
                    # Game: the measured head must really point down at the floor and close to the dot's
                    # aim. No waiting for it to stand still: a steady dot is what catches a cat's interest.
                    # (the game aims the beam itself at the floor; this guards the real head being tilted down)
                    beam_down = m_pitch is not None and m_pitch >= HEAD_DOWN_DEG
                    on_aim = True  # owner's choice: lit even while the head lags behind the dot
                    laser_on = want_laser and beam_down and on_aim
                    if want_laser and not laser_on:
                        game.laser_off_reason = "head pointing level, not at the floor" if not beam_down else (
                            f"head off the dot's aim by {aim_err:.0f} deg")
                    monitor.update(now, laser_on, dot_xy, s.floor_z, settled_since)
                    if game.state == State.PLAYING:
                        why = "laser on" if laser_on else (game.laser_off_reason or "head still moving to the dot")
                        game.status.laser_off_reason = None if laser_on else why
                        if not play_reasons:  # first tick of a game
                            perception.reset_visibility()
                        play_reasons[why] += 1
                        if now - last_play_log >= 2.0:
                            last_play_log = now
                            cat = perception.latest_cat()
                            log.info("play: mode=%s %s cat=%s fps=%.1f", game.status.mode, why,
                                     None if cat is None else f"{now - cat.t:.1f}s ago at {cat.xy.round(2).tolist()}", perception.fps)
                    elif play_reasons:
                        total = sum(play_reasons.values())
                        log.info("game over; time share: %s", ", ".join(f"{k} {100 * v / total:.0f}%" for k, v in play_reasons.most_common()))
                        vis = perception.visibility()
                        if vis:
                            n = sum(vis.get(k, 0) for k in ("seen", "missed_in_view", "out_of_view")) or 1
                            log.info("game over; cat detection (%d rounds): %s; timings ms: %s", n,
                                     ", ".join(f"{k} {100 * v / n:.0f}%" for k, v in sorted(vis.items())),
                                     {k: round(v) for k, v in perception.timings.items()})
                        play_reasons.clear()
                laser_ref["laser"].set(laser_on, s.laser_duty)
                laser_was_on = laser_on
                game.status.laser_on = laser_on  # what the laser really does, not what the game wants

                perception.overlay.dot_xy = dot_xy
                perception.overlay.laser_on = laser_on
                perception.overlay.guide = runner.guide()
                perception.overlay.text = text + (" / LASER" if laser_on else "")

                if runner.finished_ok == "calibrate":
                    runner.finished_ok = None
                    monitor.reset()
                if (
                    s.auto_recalibrate
                    and monitor.drifted
                    and not runner.active
                    and game.state == State.WATCHING
                    and not perception.seen_recently(AUTO_RECAL_QUIET_S)
                    and not (s.quiet_hours and in_quiet_hours(dt.datetime.now(), s.quiet_start, s.quiet_end))
                ):
                    log.info("Live aim check: median error %s cm; recalibrating", monitor.status()["median_cm"])
                    monitor.reset()
                    runner.request("calibrate")

                # Antennas as a button: push one to start/stop a game.
                if step is None and int(now * 10) % 2 == 0:
                    press_since, last_press = self._check_antenna_press(
                        reachy_mini, game, last_cmd_antennas, now, press_since, last_press
                    )

                next_tick += period
                sleep = next_tick - time.monotonic()
                if sleep > 0:
                    time.sleep(sleep)
                else:
                    next_tick = time.monotonic()
        finally:
            laser_ref["laser"].close()
            laser_ref["laser"] = VirtualLaser()
            perception.stop()
            try:
                reachy_mini.goto_target(create_head_pose(), antennas=np.zeros(2), duration=1.0)
            except Exception as e:
                log.warning("Could not return to the neutral pose: %s", e)

    @staticmethod
    def _check_antenna_press(
        mini: ReachyMini,
        game: Game,
        commanded: tuple[float, float],
        now: float,
        press_since: float | None,
        last_press: float,
    ) -> tuple[float | None, float]:
        try:
            _, antennas = mini.get_current_joint_positions()
        except Exception:
            return press_since, last_press
        if antennas is None:
            return press_since, last_press
        pushed = max(abs(a - c) for a, c in zip(antennas, commanded)) > ANTENNA_PRESS_RAD
        if not pushed:
            return None, last_press
        if press_since is None:
            return now, last_press
        if now - press_since >= ANTENNA_PRESS_S and now - last_press >= ANTENNA_DEBOUNCE_S:
            if game.state == State.PLAYING:
                game.request_stop()
            else:
                game.request_start(now)
            return None, now
        return press_since, last_press


if __name__ == "__main__":
    app = ReachyCat()
    try:
        app.wrapped_run()
    except KeyboardInterrupt:
        app.stop()
