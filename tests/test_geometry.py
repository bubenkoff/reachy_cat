import math

import numpy as np
import pytest
from reachy_mini.utils import create_head_pose

from reachy_cat import geometry

FLOOR_Z = -0.2


def test_pitch_positive_points_down():
    pose = create_head_pose(pitch=20, degrees=True)
    assert pose[2, 0] < 0  # head +x axis has a downward component


@pytest.mark.parametrize("xy", [(1.0, 0.0), (0.8, 0.5), (1.2, -0.4), (0.5, 0.0)])
def test_floor_angles_roundtrip(xy):
    yaw, pitch = geometry.floor_to_head_angles(xy, FLOOR_Z)
    back = geometry.head_angles_to_floor(yaw, pitch, FLOOR_Z)
    assert back == pytest.approx(np.array(xy), abs=1e-9)


def test_head_pose_axis_matches_angles():
    """The head's +x axis from create_head_pose(yaw, pitch) points where floor_to_head_angles aims."""
    target = np.array([0.9, 0.4])
    yaw, pitch = geometry.floor_to_head_angles(target, FLOOR_Z)
    axis = create_head_pose(yaw=yaw, pitch=pitch, degrees=True)[:3, 0]
    expected = np.array([target[0], target[1], FLOOR_Z])
    assert axis == pytest.approx(expected / np.linalg.norm(expected), abs=1e-6)


def test_laser_offset_compensation():
    yaw, pitch = geometry.floor_to_head_angles((1.0, 0.0), FLOOR_Z, yaw_offset_deg=3, pitch_offset_deg=2)
    base_yaw, base_pitch = geometry.floor_to_head_angles((1.0, 0.0), FLOOR_Z)
    assert yaw == pytest.approx(base_yaw - 3)
    assert pitch == pytest.approx(base_pitch - 2)
    back = geometry.head_angles_to_floor(yaw, pitch, FLOOR_Z, 3, 2)
    assert back == pytest.approx([1.0, 0.0], abs=1e-9)


def _camera():
    w, h = 1280, 720
    f = 700.0
    K = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1.0]])
    return geometry.CameraModel(K=K, D=np.zeros(5), width=w, height=h)


def test_pixel_floor_projection_roundtrip():
    cam = _camera()
    pose = create_head_pose(pitch=25, yaw=10, degrees=True)
    floor_pt = np.array([0.8, 0.15])
    px = geometry.world_to_pixel([*floor_pt, FLOOR_Z], cam, pose)
    assert px is not None
    back = geometry.pixel_to_floor(px[0], px[1], cam, pose, FLOOR_Z)
    assert back == pytest.approx(floor_pt, abs=0.01)


def test_pixel_above_horizon_is_none():
    cam = _camera()
    pose = create_head_pose(degrees=True)
    assert geometry.pixel_to_floor(640, 10, cam, pose, FLOOR_Z) is None


def test_beam_safety():
    cat = np.array([1.0, 0.0])
    kw = dict(floor_z=FLOOR_Z, cat_radius_m=0.25, cat_height_m=0.4, min_dot_distance_m=0.3)
    assert geometry.beam_is_safe((0.5, 0.0), cat, **kw)  # between robot and cat: beam comes down in front
    assert geometry.beam_is_safe((1.0, 0.6), cat, **kw)  # to the side
    assert not geometry.beam_is_safe((1.1, 0.0), cat, **kw)  # too close to the cat
    assert not geometry.beam_is_safe((1.6, 0.0), cat, **kw)  # behind the cat: beam passes over its head
    assert not geometry.beam_is_safe((1.6, 0.1), cat, **kw)
    assert math.isfinite(geometry.floor_to_head_angles((1.6, 0.0), FLOOR_Z)[1])
