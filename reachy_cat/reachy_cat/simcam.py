"""A synthetic camera for testing without a camera picture (simulator, unit tests).

Renders the floor as the head camera would see it from the head's actual pose, a simple cat, and
the laser dot where a deliberately *misaligned* laser (``SIM_LASER``) would put it. Calibration
must discover that misalignment from the pictures alone, as on the real robot.
"""

from __future__ import annotations

import math

import cv2
import numpy as np
import numpy.typing as npt

from . import geometry
from .aiming import MOUNT_ORIGINS, LaserModel, beam_hit_pose, head_rotation

# The "true" laser of the simulated robot: mounted on the left side as documented, but a bit
# sloppily: 4 mm too far forward, 3 mm too low, and pointing 3 degrees left and 2.5 degrees down.
SIM_LASER = LaserModel(
    origin=MOUNT_ORIGINS["left"] + np.array([0.004, 0.0, -0.003]),
    direction=head_rotation(3.0, 2.5) @ np.array([1.0, 0.0, 0.0]),
)


def sim_camera_model(width: int = 640, height: int = 360) -> geometry.CameraModel:
    """The Wireless camera's real lens (SDK calibration), scaled like the SDK does for 16:9 video."""
    from reachy_mini.media.camera_constants import CameraResolution, ReachyMiniWirelessCamSpecs
    from reachy_mini.media.camera_utils import scale_intrinsics

    spec = ReachyMiniWirelessCamSpecs
    full = CameraResolution.R3840x2592at30fps.value
    crop = CameraResolution.R1280x720at30fps.value[3]
    K = scale_intrinsics(spec.K, (full[0], full[1]), (width, height), crop)
    return geometry.CameraModel(K=K, D=np.asarray(spec.D, dtype=np.float64), width=width, height=height)


class SimCamera:
    def __init__(self, cam: geometry.CameraModel, laser: LaserModel = SIM_LASER, noise: float = 2.0, seed: int = 0):
        self.cam = cam
        self.laser = laser
        self.noise = noise
        self.rng = np.random.default_rng(seed)
        us, vs = np.meshgrid(np.arange(cam.width, dtype=np.float64), np.arange(cam.height, dtype=np.float64))
        pts = np.stack([us.ravel(), vs.ravel()], axis=1).reshape(-1, 1, 2)
        norm = cv2.undistortPoints(pts, cam.K, cam.D).reshape(-1, 2)
        self._rays = np.column_stack([norm, np.ones(len(norm))])  # camera frame (z forward)

    def render(
        self,
        T_world_head: npt.NDArray[np.float64],
        floor_z: float,
        laser_on: bool,
        cat_xy: npt.NDArray[np.float64] | None = None,
    ) -> npt.NDArray[np.uint8]:
        cam = self.cam
        T_wc = geometry.camera_pose(T_world_head)
        rays = self._rays @ T_wc[:3, :3].T
        origin = T_wc[:3, 3]
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (floor_z - origin[2]) / rays[:, 2]
        floor = (rays[:, 2] < -1e-6) & (t > 0)
        x = origin[0] + t * rays[:, 0]
        y = origin[1] + t * rays[:, 1]
        # Wooden-floor-like texture fixed to the floor, so it moves correctly with the head.
        tex = 0.55 + 0.12 * np.sin(x * 37.0 + 3.0 * np.sin(y * 4.0)) + 0.06 * np.sin(y * 91.0) * np.cos(x * 13.0)
        img = np.empty((len(rays), 3), np.float32)
        img[:] = (175, 180, 185)  # wall
        img[floor] = np.outer(tex[floor], (90, 130, 175))  # BGR, warm floor
        img = img.reshape(cam.height, cam.width, 3)

        if cat_xy is not None:
            self._draw_cat(img, T_world_head, floor_z, cat_xy)
        if laser_on:
            hit = beam_hit_pose(self.laser, T_world_head[:3, :3], T_world_head[:3, 3], floor_z)
            if hit is not None:
                self._draw_dot(img, T_world_head, np.array([hit[0], hit[1], floor_z]))
        if self.noise:
            img += self.rng.normal(0, self.noise, img.shape).astype(np.float32)
        return np.clip(img, 0, 255).astype(np.uint8)

    def project(self, T_world_head, point_xyz) -> tuple[float, float] | None:  # type: ignore[no-untyped-def]
        T_cw = np.linalg.inv(geometry.camera_pose(T_world_head))
        p = T_cw @ np.append(point_xyz, 1.0)
        if p[2] <= 1e-3:
            return None
        uv, _ = cv2.projectPoints(p[:3].reshape(1, 1, 3), np.zeros(3), np.zeros(3), self.cam.K, self.cam.D)
        return float(uv[0, 0, 0]), float(uv[0, 0, 1])

    def _draw_dot(self, img, T_world_head, point) -> None:  # type: ignore[no-untyped-def]
        uv = self.project(T_world_head, point)
        if uv is None:
            return
        u, v = uv
        r = 6
        x0, y0 = int(u) - r, int(v) - r
        ys, xs = np.mgrid[y0 : y0 + 2 * r + 1, x0 : x0 + 2 * r + 1]
        ok = (xs >= 0) & (xs < img.shape[1]) & (ys >= 0) & (ys < img.shape[0])
        g = np.exp(-((xs - u) ** 2 + (ys - v) ** 2) / (2 * 1.6**2))[ok]
        img[ys[ok], xs[ok], 2] += 220 * g  # red
        img[ys[ok], xs[ok], 1] += 90 * g**2  # overexposed core turns whitish
        img[ys[ok], xs[ok], 0] += 90 * g**2

    def _draw_cat(self, img, T_world_head, floor_z, cat_xy) -> None:  # type: ignore[no-untyped-def]
        base = self.project(T_world_head, np.array([cat_xy[0], cat_xy[1], floor_z]))
        top = self.project(T_world_head, np.array([cat_xy[0], cat_xy[1], floor_z + 0.25]))
        if base is None or top is None:
            return
        dist = math.hypot(cat_xy[0], cat_xy[1]) + 1e-3
        half_w = int(self.cam.K[0, 0] * 0.15 / dist)
        half_h = max(2, int((base[1] - top[1]) / 2))
        center = (int(base[0]), int((base[1] + top[1]) / 2))
        cv2.ellipse(img, center, (half_w, half_h), 0, 0, 360, (40, 70, 110), -1)
