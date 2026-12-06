"""Floor-plane geometry: camera pixels <-> floor points <-> head angles, plus laser beam safety.

Frames follow the Reachy Mini SDK world frame: origin at the neutral head position,
x forward, y left, z up. The floor is the plane z = -robot_height_m.

Head angles use the SDK convention of ``create_head_pose``: positive yaw turns left,
positive pitch tilts the head (and the camera and laser, which look along the head's
+x axis) *down*.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np
import numpy.typing as npt
from reachy_mini.media.camera_utils import undistort_points
from reachy_mini.vision.look_at import DEFAULT_HEAD_TO_CAMERA_TRANSFORM

Matrix = npt.NDArray[np.float64]


@dataclass(frozen=True)
class CameraModel:
    """Intrinsics of the robot camera (from ``mini.media.camera.K`` / ``.D``)."""

    K: Matrix
    D: Matrix
    width: int
    height: int


def camera_pose(T_world_head: Matrix, T_head_cam: Matrix = DEFAULT_HEAD_TO_CAMERA_TRANSFORM) -> Matrix:
    """World pose of the camera's optical frame (z forward, x right, y down)."""
    return T_world_head @ T_head_cam


def pixel_to_floor(
    u: float,
    v: float,
    cam: CameraModel,
    T_world_head: Matrix,
    floor_z: float,
) -> npt.NDArray[np.float64] | None:
    """Intersect the camera ray through pixel (u, v) with the floor.

    Returns the (x, y) floor point in meters, or None if the ray doesn't hit the
    floor in front of the camera (e.g. the pixel is above the horizon).
    """
    x_n, y_n = undistort_points(u, v, cam.K, cam.D)
    T_world_cam = camera_pose(T_world_head)
    ray = T_world_cam[:3, :3] @ np.array([x_n, y_n, 1.0])
    origin = T_world_cam[:3, 3]
    if ray[2] > -1e-6:
        return None
    t = (floor_z - origin[2]) / ray[2]
    if t <= 0:
        return None
    return (origin + t * ray)[:2]


def world_to_pixel(point_xyz: npt.ArrayLike, cam: CameraModel, T_world_head: Matrix) -> tuple[int, int] | None:
    """Project a world point into the camera image. None if it's behind the camera or off-image."""
    T_cam_world = np.linalg.inv(camera_pose(T_world_head))
    p = T_cam_world @ np.append(np.asarray(point_xyz, dtype=np.float64), 1.0)
    if p[2] <= 1e-3:
        return None
    pts, _ = cv2.projectPoints(p[:3].reshape(1, 1, 3), np.zeros(3), np.zeros(3), cam.K, cam.D)
    u, v = pts.reshape(2)
    if not (0 <= u < cam.width and 0 <= v < cam.height):
        return None
    return int(round(u)), int(round(v))


def project_point(point_xyz: npt.ArrayLike, cam: CameraModel, T_world_head: Matrix) -> tuple[float, float] | None:
    """Sub-pixel projection of a world point; None if behind the camera (may be off-image)."""
    T_cam_world = np.linalg.inv(camera_pose(T_world_head))
    p = T_cam_world @ np.append(np.asarray(point_xyz, dtype=np.float64), 1.0)
    if p[2] <= 1e-3:
        return None
    pts, _ = cv2.projectPoints(p[:3].reshape(1, 1, 3), np.zeros(3), np.zeros(3), cam.K, cam.D)
    u, v = pts.reshape(2)
    return float(u), float(v)


def floor_to_head_angles(
    floor_xy: npt.ArrayLike,
    floor_z: float,
    yaw_offset_deg: float = 0.0,
    pitch_offset_deg: float = 0.0,
) -> tuple[float, float]:
    """Head (yaw, pitch) in degrees that points the laser at a floor point.

    The laser is mounted next to the camera, parallel to the head's +x axis, so the
    beam starts (to within a few centimeters) at the world origin. ``*_offset_deg``
    is the calibrated angle of the laser relative to the head axis (positive yaw
    offset: the laser points left of the head axis; positive pitch offset: it points
    lower), which the head must compensate.
    """
    x, y = float(floor_xy[0]), float(floor_xy[1])
    yaw = math.degrees(math.atan2(y, x))
    pitch = math.degrees(math.atan2(-floor_z, math.hypot(x, y)))
    return yaw - yaw_offset_deg, pitch - pitch_offset_deg


def head_angles_to_floor(
    yaw_deg: float,
    pitch_deg: float,
    floor_z: float,
    yaw_offset_deg: float = 0.0,
    pitch_offset_deg: float = 0.0,
) -> npt.NDArray[np.float64] | None:
    """Inverse of ``floor_to_head_angles``: where the laser hits the floor. None if it points up."""
    yaw = math.radians(yaw_deg + yaw_offset_deg)
    pitch = math.radians(pitch_deg + pitch_offset_deg)
    if pitch <= math.radians(0.5):
        return None
    dist = -floor_z / math.tan(pitch)
    return np.array([dist * math.cos(yaw), dist * math.sin(yaw)])


def beam_is_safe(
    target_xy: npt.ArrayLike,
    cat_xy: npt.ArrayLike,
    floor_z: float,
    cat_radius_m: float,
    cat_height_m: float,
    min_dot_distance_m: float,
    beam_origin: npt.ArrayLike | None = None,
) -> bool:
    """True if a laser beam from the robot to ``target_xy`` stays clear of the cat.

    The cat is modeled as a vertical cylinder standing on the floor at ``cat_xy``.
    The beam is unsafe if the dot lands too close to the cat, or if the beam passes
    through the cylinder on its way down (e.g. a dot *behind* the cat, which would
    send the beam over the cat's head and eyes). ``beam_origin`` is where the beam leaves the
    head (world frame); by default the head center.
    """
    target = np.asarray(target_xy, dtype=np.float64)
    cat = np.asarray(cat_xy, dtype=np.float64)
    if np.linalg.norm(target - cat) < min_dot_distance_m:
        return False
    origin = np.zeros(3) if beam_origin is None else np.asarray(beam_origin, dtype=np.float64)
    end = np.array([target[0], target[1], floor_z])
    for s in np.linspace(0.0, 1.0, 64):
        p = origin + s * (end - origin)
        height_above_floor = p[2] - floor_z
        if height_above_floor < cat_height_m and np.linalg.norm(p[:2] - cat) < cat_radius_m:
            return False
    return True
