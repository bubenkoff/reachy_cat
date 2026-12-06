import numpy as np
import pytest
from reachy_mini.utils import create_head_pose

from reachy_cat import aiming
from reachy_cat.simcam import SIM_LASER

FLOOR_Z = -0.177


@pytest.mark.parametrize("yaw,pitch", [(0, 0), (30, 15), (-45, 25), (10, -5)])
def test_head_rotation_matches_sdk(yaw, pitch):
    assert aiming.head_rotation(yaw, pitch) == pytest.approx(create_head_pose(yaw=yaw, pitch=pitch, degrees=True)[:3, :3], abs=1e-9)


@pytest.mark.parametrize("target", [(0.6, 0.0), (0.9, 0.4), (0.5, -0.3), (1.1, 0.2)])
def test_aim_hits_target_with_misaligned_laser(target):
    yaw, pitch = aiming.aim(SIM_LASER, target, FLOOR_Z)
    hit = aiming.beam_hit(SIM_LASER, yaw, pitch, FLOOR_Z)
    assert hit == pytest.approx(np.array(target), abs=1e-3)


def test_trims_move_the_dot():
    base = aiming.beam_hit(SIM_LASER, *aiming.aim(SIM_LASER, (0.8, 0.0), FLOOR_Z), FLOOR_Z)
    left = aiming.beam_hit(SIM_LASER, *aiming.aim(SIM_LASER, (0.8, 0.0), FLOOR_Z, trim_yaw_deg=2), FLOOR_Z)
    farther = aiming.beam_hit(SIM_LASER, *aiming.aim(SIM_LASER, (0.8, 0.0), FLOOR_Z, trim_pitch_deg=1), FLOOR_Z)
    assert left[1] > base[1] + 0.02
    assert farther[0] > base[0] + 0.02


def test_planned_mounts_are_on_the_sides_at_camera_height():
    for side, sign in (("left", 1), ("right", -1)):
        m = aiming.LaserModel.planned(side)
        assert sign * m.origin[1] > 0.075  # outside the head (side face at 75 mm)
        assert m.origin[2] == pytest.approx(aiming.CAMERA_ORIGIN_HEAD[2], abs=0.002)
        assert m.direction == pytest.approx(aiming.CAMERA_AXIS_HEAD)


def test_fit_recovers_beam_and_rejects_outlier():
    rng = np.random.default_rng(0)
    true = SIM_LASER
    pts = [true.origin + t * true.direction + rng.normal(0, 0.002, 3) for t in np.linspace(0.3, 1.2, 9)]
    pts[4] = pts[4] + np.array([0.0, 0.08, 0.0])  # one bad measurement
    fit = aiming.fit_beam(pts, aiming.MOUNT_ORIGINS["left"])
    assert fit is not None
    assert fit.rejected == 1
    angle = np.degrees(np.arccos(np.clip(np.dot(fit.model.direction, true.direction), -1, 1)))
    assert angle < 0.5
    # the fitted line passes through the true laser exit
    gap = np.linalg.norm(np.cross(true.origin - fit.model.origin, fit.model.direction))
    assert gap < 0.005
    assert fit.distance_from_mount_m < 0.02
