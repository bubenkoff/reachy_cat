"""Perception thread: camera frames -> cat position on the floor, plus the live preview image.

Runs beside the control loop. It only *reads* from the robot (camera frames, head pose); the
control loop is the only code that moves it.

With ``Settings.fake_cat`` a simulated cat wanders on the floor (and chases the dot), so the
whole app can be exercised in the MuJoCo simulator or on the robot without a real cat.
"""

from __future__ import annotations

import logging
import math
import random
import threading
import time
from dataclasses import dataclass

import cv2
import numpy as np
import numpy.typing as npt
from reachy_mini import ReachyMini

from . import geometry
from .config import Store
from .detector import CatDetector, Detection
from .game import CatObs

log = logging.getLogger(__name__)

DETECT_HZ = 8.0
PREVIEW_HZ = 5.0
PREVIEW_WIDTH = 640


@dataclass
class Overlay:
    """What the control loop wants drawn on the preview."""

    dot_xy: npt.NDArray[np.float64] | None = None
    laser_on: bool = False
    text: str = ""


class FakeCat:
    """A simulated cat: wanders, sits, stalks the laser dot and sometimes pounces at it."""

    POUNCES_PER_S = 0.25  # while it can see a dot within reach
    REACH_M = 1.2

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.xy = np.array([1.0, 0.0])
        self.target = self.xy.copy()
        self.speed = 0.0
        self.until = 0.0
        self.pouncing = False

    def step(self, now: float, dt: float, dot_xy: npt.NDArray[np.float64] | None, laser_on: bool) -> None:
        sees_dot = laser_on and dot_xy is not None and np.linalg.norm(dot_xy - self.xy) < self.REACH_M
        if self.pouncing and now >= self.until:
            self.pouncing = False
            self.speed, self.until = 0.0, now + self.rng.uniform(0.5, 1.5)  # crouch after a pounce
        elif sees_dot and not self.pouncing and self.rng.random() < self.POUNCES_PER_S * dt:
            self.target, self.speed, self.until = dot_xy.copy(), 1.4, now + 0.8
            self.pouncing = True
        elif sees_dot and not self.pouncing and now >= self.until:
            self.target, self.speed, self.until = dot_xy.copy(), 0.15, now + 1.0  # stalk
        elif not self.pouncing and now >= self.until:
            if self.rng.random() < 0.3:
                self.speed, self.until = 0.0, now + self.rng.uniform(1, 4)  # sit
            else:
                ang = self.rng.uniform(-0.8, 0.8)
                r = self.rng.uniform(0.6, 1.5)
                self.target = np.array([r * math.cos(ang), r * math.sin(ang)])
                self.speed, self.until = self.rng.uniform(0.2, 0.5), now + 4.0
        delta = self.target - self.xy
        dist = float(np.linalg.norm(delta))
        if dist > 1e-3 and self.speed > 0:
            self.xy = self.xy + delta / dist * min(dist, self.speed * dt)


class Perception:
    def __init__(self, mini: ReachyMini, store: Store):
        self.mini = mini
        self.store = store
        self.overlay = Overlay()
        self.fps = 0.0
        self.camera_ok = False
        self.detector_error: str | None = None
        self._cat: CatObs | None = None
        self._det: Detection | None = None
        self._jpeg: bytes | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="perception", daemon=True)
        self._fake = FakeCat()
        self._cam: geometry.CameraModel | None = None

    # --- public API ---

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=3)

    def latest_cat(self) -> CatObs | None:
        with self._lock:
            return self._cat

    def preview_jpeg(self) -> bytes | None:
        with self._lock:
            return self._jpeg

    # --- internals ---

    def _camera_model(self, frame: npt.NDArray[np.uint8]) -> geometry.CameraModel:
        h, w = frame.shape[:2]
        if self._cam is not None and (self._cam.width, self._cam.height) == (w, h):
            return self._cam
        cam = getattr(self.mini.media, "camera", None)
        K = getattr(cam, "K", None) if cam is not None else None
        D = getattr(cam, "D", None) if cam is not None else None
        if K is None:
            # Fallback: pinhole with a ~100 degree horizontal field of view, centered.
            f = (w / 2) / math.tan(math.radians(50))
            K = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1]], dtype=np.float64)
            log.warning("Camera intrinsics unavailable; using an approximate pinhole model")
        else:
            K = np.asarray(K, dtype=np.float64).copy()
            res = getattr(cam, "resolution", (w, h))
            if tuple(res) != (w, h):  # intrinsics given for another resolution: rescale
                K[0] *= w / res[0]
                K[1] *= h / res[1]
        D = np.zeros(5) if D is None else np.asarray(D, dtype=np.float64)
        self._cam = geometry.CameraModel(K=K, D=D, width=w, height=h)
        return self._cam

    def _run(self) -> None:
        detector: CatDetector | None = None
        last_detect = last_preview = last_fake = 0.0
        frames = 0
        fps_t0 = time.monotonic()
        while not self._stop.is_set():
            s = self.store.settings
            now = time.monotonic()
            frame = self._grab_frame()
            self.camera_ok = frame is not None
            pose = self.mini.get_current_head_pose()

            if s.fake_cat:
                dt = min(now - last_fake, 0.2) if last_fake else 0.0
                last_fake = now
                self._fake.step(now, dt, self.overlay.dot_xy, self.overlay.laser_on)
                with self._lock:
                    self._cat, self._det = CatObs(t=now, xy=self._fake.xy.copy()), None
            elif frame is not None and now - last_detect >= 1.0 / DETECT_HZ:
                last_detect = now
                if detector is None and self.detector_error is None:
                    try:
                        detector = CatDetector()
                    except Exception as e:  # e.g. offline on first run
                        self.detector_error = f"cat detector unavailable: {e}"
                        log.error(self.detector_error)
                if detector is not None:
                    self._detect(detector, frame, pose, s.floor_z, now)

            if now - last_preview >= 1.0 / PREVIEW_HZ:
                last_preview = now
                img = self._render(frame, pose, s) if frame is not None else self._render_map(s)
                ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok:
                    with self._lock:
                        self._jpeg = buf.tobytes()

            frames += 1
            if now - fps_t0 >= 2.0:
                self.fps, frames, fps_t0 = frames / (now - fps_t0), 0, now
            if frame is None:
                time.sleep(0.02)

    def _grab_frame(self) -> npt.NDArray[np.uint8] | None:
        media = self.mini.media
        if getattr(media, "camera", None) is None:  # no camera (media disabled): don't log-spam
            return None
        try:
            return media.get_frame()
        except Exception as e:
            log.debug("get_frame failed: %s", e)
            return None

    def _detect(self, detector: CatDetector, frame, pose, floor_z: float, now: float) -> None:  # type: ignore[no-untyped-def]
        dets = detector.detect(frame)
        if not dets:
            with self._lock:
                self._det = None
            return
        best = dets[0]
        xy = geometry.pixel_to_floor(*best.bottom_center, self._camera_model(frame), pose, floor_z)
        with self._lock:
            self._det = best
            if xy is not None:
                prev = self._cat
                if prev is not None and now - prev.t < 1.0 and np.linalg.norm(prev.xy - xy) < 0.5:
                    xy = 0.5 * prev.xy + 0.5 * xy  # light smoothing
                self._cat = CatObs(t=now, xy=xy)

    def _render(self, frame, pose, s) -> npt.NDArray[np.uint8]:  # type: ignore[no-untyped-def]
        img = frame.copy()
        cam = self._camera_model(frame)
        with self._lock:
            det, cat = self._det, self._cat
        if det is not None:
            cv2.rectangle(img, (int(det.x1), int(det.y1)), (int(det.x2), int(det.y2)), (0, 220, 0), 3)
            cv2.putText(img, f"cat {det.score:.2f}", (int(det.x1), max(30, int(det.y1) - 10)),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 220, 0), 2)
        if s.fake_cat and cat is not None:
            px = geometry.world_to_pixel([*cat.xy, s.floor_z], cam, pose)
            if px:
                cv2.circle(img, px, 28, (0, 160, 255), 4)
                cv2.putText(img, "fake cat", (px[0] + 32, px[1]), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 160, 255), 2)
        dot = self.overlay.dot_xy
        if dot is not None:
            px = geometry.world_to_pixel([*dot, s.floor_z], cam, pose)
            if px:
                cv2.circle(img, px, 12, (0, 0, 255), -1 if self.overlay.laser_on else 3)
        img = self._label(img)
        scale = PREVIEW_WIDTH / img.shape[1]
        return cv2.resize(img, (PREVIEW_WIDTH, int(img.shape[0] * scale)), interpolation=cv2.INTER_AREA)

    def _render_map(self, s) -> npt.NDArray[np.uint8]:  # type: ignore[no-untyped-def]
        """Top-down view (no camera picture available, e.g. headless simulator)."""
        w, h, ppm = PREVIEW_WIDTH, 360, 160  # pixels per meter
        img = np.full((h, w, 3), 40, np.uint8)

        def to_px(xy):  # type: ignore[no-untyped-def]
            return int(w / 2 - xy[1] * ppm), int(h - 20 - xy[0] * ppm)

        cv2.circle(img, to_px((0, 0)), 10, (200, 200, 200), -1)
        cv2.putText(img, "robot", (w // 2 + 14, h - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1)
        cat = self.latest_cat()
        if cat is not None:
            cv2.circle(img, to_px(cat.xy), int(s.cat_radius_m * ppm), (0, 160, 255), 2)
            cv2.putText(img, "cat", to_px(cat.xy), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 160, 255), 2)
        dot = self.overlay.dot_xy
        if dot is not None:
            cv2.circle(img, to_px(dot), 7, (0, 0, 255), -1 if self.overlay.laser_on else 2)
        return self._label(img)

    def _label(self, img):  # type: ignore[no-untyped-def]
        text = self.overlay.text + ("" if self.camera_ok else "  (map view)")
        cv2.putText(img, text, (12, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 4)
        cv2.putText(img, text, (12, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
        return img
