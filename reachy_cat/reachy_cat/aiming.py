"""Laser aiming: where the beam is on the head, how to point the head so the dot lands on a floor
point, and how to measure the beam from observed dots (calibration).

The laser is rigidly attached to the head, so in the *head frame* the beam is a fixed line:
``origin + t * direction``. Nobody can mount it perfectly, so calibration measures that line:
the camera sees the dot on the floor at several head poses; each dot is a 3D floor point, which,
expressed in the head frame of that moment, lies on the beam line. Fitting a line through those
points gives the beam. No precise mounting is needed, only "roughly next to the camera, pointing
roughly the same way" (the mounting helper checks that).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
from reachy_mini.vision.look_at import DEFAULT_HEAD_TO_CAMERA_TRANSFORM

Vec = npt.NDArray[np.float64]

CAMERA_ORIGIN_HEAD: Vec = DEFAULT_HEAD_TO_CAMERA_TRANSFORM[:3, 3].astype(np.float64)
CAMERA_AXIS_HEAD: Vec = DEFAULT_HEAD_TO_CAMERA_TRANSFORM[:3, :3] @ np.array([0.0, 0.0, 1.0])

# Where the laser's exit sits when the unit is mounted as documented in mounting.md: flat against
# the side of the head (the flat face at |y| = 75 mm), front end 28 mm ahead of the head center,
# centered at camera height. The beam leaves the middle of the 8 mm thick unit (|y| = 79 mm).
# Numbers measured from the robot model shipped in the SDK (head frame, meters).
MOUNT_ORIGINS: dict[str, Vec] = {
    "left": np.array([0.028, 0.079, 0.0525]),
    "right": np.array([0.028, -0.079, 0.0525]),
    # Lying flat on top, centred, lens forward, front end 32 mm ahead of the head centre (about
    # 10 mm behind the front face): the top is nearly flat there (z 96-99 mm), the beam is ~4 mm up.
    "top": np.array([0.032, 0.0, 0.103]),
}


@dataclass(frozen=True)
class LaserModel:
    """The beam in the head frame (meters; direction is a unit vector)."""

    origin: Vec
    direction: Vec

    @staticmethod
    def default() -> "LaserModel":
        """Uncalibrated guess: the laser sits at the camera and points like the camera."""
        return LaserModel(CAMERA_ORIGIN_HEAD.copy(), CAMERA_AXIS_HEAD / np.linalg.norm(CAMERA_AXIS_HEAD))

    @staticmethod
    def planned(mount: str) -> "LaserModel":
        """Uncalibrated guess for a laser mounted as documented: on that side, parallel to the camera."""
        return LaserModel(MOUNT_ORIGINS[mount].copy(), CAMERA_AXIS_HEAD / np.linalg.norm(CAMERA_AXIS_HEAD))

    @staticmethod
    def from_lists(origin, direction) -> "LaserModel":  # type: ignore[no-untyped-def]
        d = np.asarray(direction, dtype=np.float64)
        return LaserModel(np.asarray(origin, dtype=np.float64), d / np.linalg.norm(d))

    def angles_from_camera_deg(self) -> tuple[float, float]:
        """How far the beam points from the camera axis: (left+, down+) degrees."""
        d = self.direction
        return math.degrees(math.atan2(d[1], d[0])), math.degrees(math.atan2(-d[2], math.hypot(d[0], d[1])))


def head_rotation(yaw_deg: float, pitch_deg: float) -> npt.NDArray[np.float64]:
    """Rotation of ``create_head_pose(yaw=, pitch=)`` (extrinsic x-y-z Euler, roll 0): Rz @ Ry."""
    y, p = math.radians(yaw_deg), math.radians(pitch_deg)
    cy, sy, cp, sp = math.cos(y), math.sin(y), math.cos(p), math.sin(p)
    rz = np.array([[cy, -sy, 0.0], [sy, cy, 0.0], [0.0, 0.0, 1.0]])
    ry = np.array([[cp, 0.0, sp], [0.0, 1.0, 0.0], [-sp, 0.0, cp]])
    return rz @ ry


def beam_in_world(model: LaserModel, rotation: npt.NDArray[np.float64], translation: Vec | None = None) -> tuple[Vec, Vec]:
    origin = rotation @ model.origin + (translation if translation is not None else 0.0)
    return origin, rotation @ model.direction


def beam_hit(model: LaserModel, yaw_deg: float, pitch_deg: float, floor_z: float) -> Vec | None:
    """Where the beam meets the floor for this head pose, or None if it doesn't point down."""
    return beam_hit_pose(model, head_rotation(yaw_deg, pitch_deg), None, floor_z)


def beam_hit_pose(model: LaserModel, rotation, translation, floor_z: float) -> Vec | None:  # type: ignore[no-untyped-def]
    origin, d = beam_in_world(model, rotation, translation)
    if d[2] > -1e-4:
        return None
    t = (floor_z - origin[2]) / d[2]
    return None if t <= 0 else (origin + t * d)[:2]


def _azimuth_elevation(xy: Vec, floor_z: float) -> tuple[float, float]:
    return math.degrees(math.atan2(xy[1], xy[0])), math.degrees(math.atan2(-floor_z, math.hypot(xy[0], xy[1])))


def aim(
    model: LaserModel,
    target_xy: npt.ArrayLike,
    floor_z: float,
    trim_yaw_deg: float = 0.0,
    trim_pitch_deg: float = 0.0,
) -> tuple[float, float]:
    """Head (yaw, pitch) in degrees so the beam lands on ``target_xy``.

    Starts from the angles a perfect laser at the head center would need, then corrects with the
    real beam a few times (the mapping is close to identity, so it converges in 2-4 steps).
    ``trim_*`` are optional manual nudges on top (positive yaw trim: the dot lands further left).
    """
    target = np.asarray(target_xy, dtype=np.float64)
    t_az, t_el = _azimuth_elevation(target, floor_z)
    b_az, b_el = model.angles_from_camera_deg()
    yaw, pitch = t_az - b_az, t_el - b_el
    for _ in range(6):
        hit = beam_hit(model, yaw, pitch, floor_z)
        if hit is None:
            pitch += 5.0
            continue
        h_az, h_el = _azimuth_elevation(hit, floor_z)
        d_az, d_el = t_az - h_az, t_el - h_el
        yaw += d_az
        pitch += d_el
        if abs(d_az) < 0.01 and abs(d_el) < 0.01:
            break
    return yaw + trim_yaw_deg, pitch - trim_pitch_deg


@dataclass(frozen=True)
class Fit:
    model: LaserModel
    rms_m: float  # how far the measured dots are from the fitted beam
    used: int
    rejected: int
    distance_from_mount_m: float  # sanity: the beam should pass where the laser was mounted


def fit_beam(points_head: list[Vec], expected_origin: Vec, min_points: int = 4) -> Fit | None:
    """Fit the beam line through dot positions expressed in the head frame.

    Robust to a few bad dots: the worst point is dropped while it's clearly off the line.
    """
    pts = np.array(points_head, dtype=np.float64)
    if len(pts) < min_points:
        return None
    keep = np.ones(len(pts), bool)
    for _ in range(len(pts)):
        p = pts[keep]
        center = p.mean(axis=0)
        _, sv, vt = np.linalg.svd(p - center)
        d = vt[0] if vt[0][0] > 0 else -vt[0]
        resid = np.linalg.norm(np.cross(pts - center, d), axis=1)
        worst = int(np.argmax(np.where(keep, resid, -1)))
        med = float(np.median(resid[keep]))
        if keep.sum() > min_points and resid[worst] > max(0.02, 4 * med):
            keep[worst] = False
            continue
        break
    # Any point of the line describes the beam; use the one closest to where the laser was mounted.
    t = float(np.dot(expected_origin - center, d))
    origin = center + t * d
    rms = float(np.sqrt(np.mean(resid[keep] ** 2)))
    return Fit(
        model=LaserModel(origin, d / np.linalg.norm(d)),
        rms_m=rms,
        used=int(keep.sum()),
        rejected=int((~keep).sum()),
        distance_from_mount_m=float(np.linalg.norm(origin - expected_origin)),
    )
