"""Reachy Cat: plays with your cat using a laser mounted on Reachy Mini's head.

Threads:
- control loop (``ReachyCat.run``): the only code that moves the robot or switches the laser;
- perception (``perception.Perception``): camera -> cat position, preview image;
- settings web server (started by ``ReachyMiniApp``): phone UI + ``web.register_routes``.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import threading
import time

import numpy as np
from reachy_mini import ReachyMini, ReachyMiniApp
from reachy_mini.utils import create_head_pose

from .config import Store
from .game import Command, Game, State
from .laser import Laser, VirtualLaser, open_laser
from .perception import Perception
from .web import register_routes

log = logging.getLogger(__name__)

LOOP_HZ = 50.0
MAX_HEAD_SPEED_DPS = 150.0  # head angle slew limit (degrees per second)
ANTENNA_PRESS_RAD = 0.6  # pushed this far from the commanded position (sustained) = a press
ANTENNA_PRESS_S = 0.3
ANTENNA_DEBOUNCE_S = 2.0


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
        laser_ref: dict[str, Laser] = {"laser": open_laser(store.settings.laser_port)}
        laser_port_setting = store.settings.laser_port

        if self.settings_app is not None:
            register_routes(self.settings_app, store, game, perception, laser_ref, stop_event)

        try:
            reachy_mini.wake_up()
        except Exception as e:  # e.g. a slow simulator; the control loop takes over anyway
            log.warning("wake_up did not finish: %s", e)
        yaw = pitch = 0.0
        last_cmd_antennas = (0.0, 0.0)
        press_since: float | None = None
        last_press = 0.0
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

                cmd: Command = game.tick(now, dt.datetime.now(), perception.latest_cat(), s)

                # Slew-limit the head so motion stays smooth even when the target jumps.
                max_step = MAX_HEAD_SPEED_DPS * period
                yaw += float(np.clip(cmd.yaw_deg - yaw, -max_step, max_step))
                pitch += float(np.clip(cmd.pitch_deg - pitch, -max_step, max_step))
                head_settled = abs(cmd.yaw_deg - yaw) < 3 and abs(cmd.pitch_deg - pitch) < 3
                reachy_mini.set_target(
                    head=create_head_pose(yaw=yaw, pitch=pitch, degrees=True),
                    antennas=np.array(cmd.antennas),
                )
                last_cmd_antennas = cmd.antennas

                # Laser: only when the game says so AND the head has actually arrived there.
                laser_on = cmd.laser_on and head_settled
                laser_ref["laser"].set(laser_on, s.laser_duty)

                perception.overlay.dot_xy = cmd.dot_xy
                perception.overlay.laser_on = laser_on
                st = game.status
                perception.overlay.text = st.state + (f" / {st.mode}" if st.mode else "") + (" / LASER" if laser_on else "")

                # Antennas as a button: push one to start/stop a game.
                if int(now * 10) % 2 == 0:  # ~25 Hz is plenty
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
