"""End-to-end laser setup against a simulated robot: a misaligned laser (simcam.SIM_LASER), camera
pictures that arrive late, and the procedures driven tick by tick like the real control loop."""

import math

import numpy as np
import pytest

from reachy_cat import aiming
from reachy_cat.calibration import AimMonitor, Frame, ProcedureRunner, laser_model_for
from reachy_cat.config import Store
from reachy_cat.simcam import SIM_LASER, SimCamera, sim_camera_model


class SimRobot:
    """Head arrives instantly; the camera delivers 30 pictures/s showing the world ``latency`` s ago."""

    def __init__(self, store, latency=0.2, fps=30.0, laser=SIM_LASER):
        self.store = store
        self.cam = sim_camera_model(320, 180)  # small pictures keep the tests fast
        self.simcam = SimCamera(self.cam, laser, seed=2)
        self.latency, self.fps = latency, fps
        self.t = 0.0
        self.pose = np.eye(4)
        self.laser_log = [(-1e9, False)]
        self.cat_until = -1.0
        self._cache = {}

    def set(self, t, yaw, pitch, laser):
        self.t = t
        self.pose = np.eye(4)
        self.pose[:3, :3] = aiming.head_rotation(yaw, pitch)
        if laser != self.laser_log[-1][1]:
            self.laser_log.append((t, laser))

    def laser_at(self, t):
        return [on for (tt, on) in self.laser_log if tt <= t][-1]

    # Context interface
    def head_pose(self):
        return self.pose

    def hazard(self, people):
        return "a cat" if self.t < self.cat_until else None

    def latest_frame(self):
        k = math.floor(self.t * self.fps)
        if k not in self._cache:
            ft = k / self.fps
            img = self.simcam.render(self.pose, self.store.settings.floor_z, self.laser_at(ft - self.latency))
            self._cache = {k: Frame(t=ft, image=img, pose=self.pose.copy(), cam=self.cam)}
        return self._cache[k]


def drive(runner, robot, start, seconds, dt=0.02):
    t = start
    laser_ticks = 0
    while t < start + seconds:
        step = runner.tick(t)
        if step is None:
            break  # procedure finished
        robot.set(t, step.yaw_deg, step.pitch_deg, step.laser_on)
        laser_ticks += step.laser_on
        t += dt
    return t, laser_ticks


def aim_error_m(store, target):
    s = store.settings
    yaw, pitch = aiming.aim(laser_model_for(store), target, s.floor_z)
    return float(np.linalg.norm(aiming.beam_hit(SIM_LASER, yaw, pitch, s.floor_z) - np.asarray(target)))


TARGETS = [(0.5, 0.0), (0.8, 0.3), (0.7, -0.35), (1.1, 0.0), (0.9, -0.2)]


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


def test_mounting_helper_reports_the_misalignment(store):
    robot = SimRobot(store)
    runner = ProcedureRunner(robot, store)
    runner.request("mount")
    t, _ = drive(runner, robot, 0.0, 8.0)
    r = runner.status()["result"]
    assert r["seen"]
    assert r["left_deg"] == pytest.approx(3.0, abs=0.6)  # SIM_LASER: 3 deg left, 2.5 deg down
    assert r["down_deg"] == pytest.approx(2.5, abs=0.6)
    assert r["verdict"] == ("good" if r["error_deg"] <= 4.0 else "adjust")
    assert "robot's right" in r["hint"] and "up" in r["hint"]
    runner.stop()
    drive(runner, robot, t, 0.1)
    assert not runner.active


@pytest.mark.parametrize("latency", [0.2, 0.5])
def test_calibration_fixes_the_aim(store, latency):
    before = max(aim_error_m(store, t) for t in TARGETS)
    robot = SimRobot(store, latency=latency)
    runner = ProcedureRunner(robot, store)
    runner.request("calibrate")
    t, laser_ticks = drive(runner, robot, 0.0, 90.0)
    st = runner.status()
    assert st["error"] is None, st["message"]
    assert not st["active"]
    assert store.calibration is not None and store.calibration.spots >= 8
    after = max(aim_error_m(store, t) for t in TARGETS)
    assert before > 0.03  # uncalibrated, the crooked laser misses by several cm
    assert after < 0.012  # calibrated: about a centimeter
    assert laser_ticks * 0.02 < 20  # the laser was only on in short blinks
    # then the aim test measures it
    runner.request("aim", target_xy=(0.8, 0.15))
    drive(runner, robot, t, 15.0)
    r = runner.status()["result"]
    assert r["seen"] and r["error_cm"] < 2.0


def test_calibration_with_the_laser_on_top(store):
    store.update_settings({"laser_mount": "top"})
    crooked = aiming.LaserModel(aiming.MOUNT_ORIGINS["top"] + np.array([-0.01, 0.003, 0.0]),
                                aiming.head_rotation(-2.0, 4.0) @ np.array([1.0, 0.0, 0.0]))
    robot = SimRobot(store, laser=crooked)
    runner = ProcedureRunner(robot, store)
    runner.request("calibrate")
    drive(runner, robot, 0.0, 90.0)
    st = runner.status()
    assert st["error"] is None, st["message"]
    s = store.settings
    for target in TARGETS:
        yaw, pitch = aiming.aim(laser_model_for(store), target, s.floor_z)
        assert np.linalg.norm(aiming.beam_hit(crooked, yaw, pitch, s.floor_z) - np.asarray(target)) < 0.012


def test_calibration_pauses_for_a_cat(store):
    robot = SimRobot(store)
    robot.cat_until = 6.0
    runner = ProcedureRunner(robot, store)
    runner.request("calibrate")
    t, on = 0.0, []
    while t < 6.0:
        step = runner.tick(t)
        robot.set(t, step.yaw_deg, step.pitch_deg, step.laser_on)
        on.append(step.laser_on)
        t += 0.02
    assert not any(on)
    assert "cat" in runner.status()["message"]
    drive(runner, robot, t, 90.0)
    assert store.calibration is not None


def test_calibration_fails_clearly_without_a_dot(store):
    robot = SimRobot(store, laser=aiming.LaserModel(SIM_LASER.origin, np.array([0.0, 0.0, 1.0])))  # points up
    runner = ProcedureRunner(robot, store)
    runner.request("calibrate")
    drive(runner, robot, 0.0, 120.0)
    st = runner.status()
    assert st["error"] and "mounting helper" in st["error"]
    assert store.calibration is None


def test_live_check_measures_aim_error(store):
    robot = SimRobot(store)
    monitor = AimMonitor(robot)
    s = store.settings
    model = laser_model_for(store)  # uncalibrated: off by a few cm
    t = 0.0
    for target in TARGETS * 2:
        yaw, pitch = aiming.aim(model, target, s.floor_z)
        for phase, dur in (("off", 0.6), ("on", 0.6)):
            end = t + dur
            still = t if phase == "off" else still
            while t < end:
                robot.set(t, yaw, pitch, phase == "on")
                monitor.update(t, phase == "on", np.array(target), s.floor_z, still)
                t += 0.02
    st = monitor.status()
    assert st["samples"] >= 8
    expected = np.median([aim_error_m(store, x) for x in TARGETS]) * 100
    assert st["median_cm"] == pytest.approx(expected, abs=1.0)
