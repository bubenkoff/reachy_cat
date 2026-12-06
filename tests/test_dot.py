import numpy as np
import pytest

from reachy_cat import aiming
from reachy_cat.dot import find_dot
from reachy_cat.simcam import SIM_LASER, SimCamera, sim_camera_model

FLOOR_Z = -0.177


@pytest.fixture(scope="module")
def simcam():
    return SimCamera(sim_camera_model(), seed=1)


def _pose(yaw, pitch):
    T = np.eye(4)
    T[:3, :3] = aiming.head_rotation(yaw, pitch)
    return T


def _true_px(simcam, T):
    hit = aiming.beam_hit_pose(SIM_LASER, T[:3, :3], T[:3, 3], FLOOR_Z)
    return simcam.project(T, np.array([hit[0], hit[1], FLOOR_Z]))


@pytest.mark.parametrize("yaw,pitch", [(0, 15), (15, 22), (-15, 29)])
def test_finds_dot_precisely(simcam, yaw, pitch):
    T = _pose(yaw, pitch)
    d = find_dot(simcam.render(T, FLOOR_Z, False), simcam.render(T, FLOOR_Z, True))
    assert d is not None
    assert (d.u, d.v) == pytest.approx(_true_px(simcam, T), abs=0.7)


def test_no_dot_when_laser_stays_off(simcam):
    T = _pose(0, 20)
    assert find_dot(simcam.render(T, FLOOR_Z, False), simcam.render(T, FLOOR_Z, False)) is None


def test_moving_cat_never_gives_a_wrong_dot(simcam):
    T = _pose(0, 20)
    off = simcam.render(T, FLOOR_Z, False, cat_xy=np.array([0.7, -0.15]))
    on = simcam.render(T, FLOOR_Z, True, cat_xy=np.array([0.75, -0.1]))
    d = find_dot(off, on)
    if d is not None:  # either found the real dot, or refused
        assert (d.u, d.v) == pytest.approx(_true_px(simcam, T), abs=1.0)


def test_two_spots_are_ambiguous(simcam):
    T = _pose(0, 20)
    off = simcam.render(T, FLOOR_Z, False)
    on = simcam.render(T, FLOOR_Z, True)
    on2 = on.copy()
    on2[100:106, 100:106, 2] = 255  # a second bright red spot (reflection)
    assert find_dot(off, on) is not None
    assert find_dot(off, on2) is None


def test_search_window(simcam):
    T = _pose(0, 20)
    off, on = simcam.render(T, FLOOR_Z, False), simcam.render(T, FLOOR_Z, True)
    u, v = _true_px(simcam, T)
    assert find_dot(off, on, near=(u, v), radius=30) is not None
    assert find_dot(off, on, near=(u + 150, v), radius=30) is None
