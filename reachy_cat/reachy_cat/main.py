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
import os
import threading
import time

import numpy as np
from reachy_mini import ReachyMini, ReachyMiniApp
from reachy_mini.utils import create_head_pose

from .calibration import AimMonitor, ProcedureRunner, rotation_gap_deg
from .config import Store, in_quiet_hours
from .game import Game, State
from .laser import Laser, VirtualLaser, open_laser
from .perception import Perception
from .web import register_routes

log = logging.getLogger(__name__)

LOOP_HZ = 50.0
MAX_HEAD_SPEED_DPS = 120.0  # head speed limit (degrees per second)
MAX_HEAD_ACCEL_DPS2 = 500.0  # and acceleration limit: smooth starts and stops keep the springy antennas calm
SETTLED_DEG = 3.0
ARRIVED_DEG = 1.0  # measured head within this of the commanded pose = it has physically arrived
SETTLE_HOLD_S = 0.6  # the laser comes (back) on only after the head has been still this long (>= picture delay + a frame)
ANTENNA_PRESS_RAD = 0.6  # pushed this far from the commanded position (sustained) = a press
ANTENNA_PRESS_S = 0.3
ANTENNA_DEBOUNCE_S = 2.0
AUTO_RECAL_QUIET_S = 60.0  # automatic recalibration only when no cat/person was seen this long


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
        game = Game(store)
        perception = Perception(reachy_mini, store)
        runner = ProcedureRunner(perception, store)
        monitor = AimMonitor(perception)
        laser_ref: dict[str, Laser] = {"laser": open_laser(store.settings.laser_port)}
        laser_port_setting = store.settings.laser_port

        if self.settings_app is not None:
            register_routes(self.settings_app, store, game, perception, runner, monitor, laser_ref, stop_event)

        try:
            reachy_mini.wake_up()
        except Exception as e:  # e.g. a slow simulator; the control loop takes over anyway
            log.warning("wake_up did not finish: %s", e)
        yaw = pitch = 0.0
        yaw_v = pitch_v = 0.0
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
                    st = game.status
                    text = st.state + (f" / {st.mode}" if st.mode else "")

                # Speed- and acceleration-limited head motion, so it stays smooth even when the target jumps.
                yaw, yaw_v = smooth_step(yaw, yaw_v, target_yaw, period)
                pitch, pitch_v = smooth_step(pitch, pitch_v, target_pitch, period)
                head_cmd = create_head_pose(yaw=yaw, pitch=pitch, degrees=True)
                settled = abs(target_yaw - yaw) < SETTLED_DEG and abs(target_pitch - pitch) < SETTLED_DEG
                if settled and step is None and not laser_was_on:
                    # Before switching the laser on, wait for the real head (not just the command) to get there.
                    measured = perception.head_pose()
                    settled = measured is not None and rotation_gap_deg(measured, head_cmd) < ARRIVED_DEG
                settled_since = (settled_since or now) if settled else None
                reachy_mini.set_target(head=head_cmd, antennas=np.array(antennas))
                last_cmd_antennas = antennas

                if step is not None:
                    laser_on = want_laser  # the procedure waits for the head itself
                else:
                    # Game: only once the head has arrived and (when switching on) held still a moment,
                    # which also gives the live aim check a laser-off picture to compare with.
                    held = settled_since is not None and (laser_was_on or now - settled_since >= SETTLE_HOLD_S)
                    laser_on = want_laser and held
                    monitor.update(now, laser_on, dot_xy, s.floor_z, settled_since)
                    if game.state == State.PLAYING:
                        why = "laser on" if laser_on else (game.laser_off_reason or "head still moving to the dot")
                        game.status.laser_off_reason = None if laser_on else why
                        play_reasons[why] += 1
                        if now - last_play_log >= 2.0:
                            last_play_log = now
                            cat = perception.latest_cat()
                            log.info("play: mode=%s %s cat=%s fps=%.1f", game.status.mode, why,
                                     None if cat is None else f"{now - cat.t:.1f}s ago at {cat.xy.round(2).tolist()}", perception.fps)
                    elif play_reasons:
                        total = sum(play_reasons.values())
                        log.info("game over; time share: %s", ", ".join(f"{k} {100 * v / total:.0f}%" for k, v in play_reasons.most_common()))
                        play_reasons.clear()
                laser_ref["laser"].set(laser_on, s.laser_duty)
                laser_was_on = laser_on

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
                    and not in_quiet_hours(dt.datetime.now(), s.quiet_start, s.quiet_end)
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
