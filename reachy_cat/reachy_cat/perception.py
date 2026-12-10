"""Perception thread: camera pictures -> cat position on the floor, people in view, the live preview,
and the latest picture (with its head pose) for laser calibration.

Runs beside the control loop. It only *reads* from the robot (pictures, head pose); the control loop
is the only code that moves it or switches the laser.

With ``Settings.fake_cat`` a simulated cat wanders on the floor (and chases the dot). If the robot
also has no camera picture (simulator), a simulated camera renders the floor, the cat and the laser
dot from a deliberately misaligned laser (simcam.py), so mounting help and calibration can be tried.
"""

from __future__ import annotations

import logging
import math
import random
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

import cv2
import numpy as np
import numpy.typing as npt
from reachy_mini import ReachyMini

from . import geometry
from .calibration import Frame
from .config import Store
from .detector import COCO_CAT, COCO_PERSON, INPUT_H, INPUT_W, CatDetector, Detection
from .game import CatObs
from .recorder import FrameRecorder

log = logging.getLogger(__name__)

DETECT_HZ = 8.0  # while the cat is around or the dot is out (play, luring, laser procedures)
DETECT_IDLE_HZ = 2.0  # otherwise: still notices a cat within half a second, at a quarter of the CPU
ACTIVE_AFTER_CAT_S = 30.0  # keep the fast rate this long after the last cat
PREVIEW_HZ = 5.0
PREVIEW_WIDTH = 640
SIM_FPS = 15.0
HAZARD_S = 1.5  # a cat/person seen this recently pauses laser procedures
PLAY_AREA_M = 3.0  # a "cat" farther than this on the floor is on furniture or a false detection: not for play
PREVIEW_IDLE_S = 2.0  # draw the preview only while a page has asked for it this recently
EXPECT_CAT_S = 10.0  # a cat seen this recently is expected where it was (for the miss diagnostic)
NO_PERSON_S = 3.0  # pictures are saved only when nobody was in view for this long
TIMING_ALPHA = 0.2  # smoothing of the stage timings
# Zoom: the whole picture is shrunk 3x for the detector, so a cat more than ~1 m away is only a few dozen
# pixels there and often missed (or taken for a bird or a dog). When the full picture misses a recently seen
# cat, the detector looks again at a crop around where it should be, at full resolution. Simulated with the
# cat's own pictures (tools/simulate_play.py), this finds the cat at 1-2.5 m about twice as often.
ZOOM_CAT_HEIGHTS = 3.0  # the crop is this many (expected) cat heights tall
ZOOM_MAX_FRACTION = 0.6  # no zoom when the crop would be this big a part of the picture (it wouldn't zoom)
ZOOM_SIZE_RANGE = (0.5, 2.0)  # a box found by zooming must be this tall, relative to the expected cat
CAT_SIZE_M = 0.25  # paws to ears, for the expected cat size in the picture


@dataclass
class Overlay:
    """What the control loop wants drawn on the preview."""

    dot_xy: npt.NDArray[np.float64] | None = None
    laser_on: bool = False
    text: str = ""
    guide: dict = field(default_factory=dict)  # from the active laser procedure


@dataclass(frozen=True)
class View:
    """What the latest preview picture shows, to turn a tap on it into a floor point."""

    pose: npt.NDArray[np.float64]
    cam: geometry.CameraModel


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
        self.simulated_camera = False
        self.detector_error: str | None = None
        self._cat: CatObs | None = None
        self._det: Detection | None = None
        self._frame: Frame | None = None
        self._view: View | None = None
        self._last_cat_t = -1e9
        self._last_person_t = -1e9
        self._jpeg: bytes | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="perception", daemon=True)
        self._fake = FakeCat()
        self._cam: geometry.CameraModel | None = None
        self._simcam = None
        self._preview_wanted = -1e9
        self.timings: dict[str, float] = {}  # ms per stage, smoothed: grab, detect, preview
        self.model_name: str | None = None
        self._visibility: Counter[str] = Counter()
        self._zoom_hits = 0  # of the "seen": found only by zooming in
        self._person_rounds = 0  # of the counted rounds: someone was in the picture too
        self._recorder: FrameRecorder | None = None
        # True while something needs every camera picture (a laser procedure measuring the dot); otherwise
        # pictures are taken only as often as the detector runs.
        self.fast_frames: Callable[[], bool] = lambda: False
        # True while a game runs (the detector then runs at its full rate even before the cat shows up).
        self.playing: Callable[[], bool] = lambda: False

    # --- public API (any thread) ---

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=3)

    def latest_cat(self) -> CatObs | None:
        with self._lock:
            return self._cat

    def latest_frame(self) -> Frame | None:
        with self._lock:
            return self._frame

    def head_pose(self) -> npt.NDArray[np.float64] | None:
        try:
            return self.mini.get_current_head_pose()
        except Exception:
            return None

    def hazard(self, people: bool) -> str | None:
        """'a cat' / 'someone' if seen by the camera in the last moments (real detections only)."""
        now = time.monotonic()
        if now - self._last_cat_t < HAZARD_S:
            return "a cat"
        if people and now - self._last_person_t < HAZARD_S:
            return "someone"
        return None

    def seen_recently(self, seconds: float) -> bool:
        """A cat or a person was in view within ``seconds``."""
        return time.monotonic() - max(self._last_cat_t, self._last_person_t) < seconds

    def preview_jpeg(self) -> bytes | None:
        """The latest preview picture; asking for it keeps the preview being drawn."""
        self._preview_wanted = time.monotonic()
        with self._lock:
            return self._jpeg

    def visibility(self) -> dict[str, int]:
        """Detection rounds since the last reset: cat seen / in the picture but not found / out of the picture;
        when there were any, "zoomed" counts the "seen" that only the zoom found, and "person" the rounds with
        someone in the picture too (no pictures are saved then)."""
        with self._lock:
            out = dict(self._visibility)
            if self._zoom_hits:
                out["zoomed"] = self._zoom_hits
            if self._person_rounds:
                out["person"] = self._person_rounds
            return out

    def reset_visibility(self) -> None:
        with self._lock:
            self._visibility.clear()
            self._zoom_hits = 0
            self._person_rounds = 0

    def recorded(self) -> dict[str, int] | None:
        return self._recorder.counts() if self._recorder is not None else None

    def _detect_hz(self, now: float) -> float:
        busy = self.playing() or self.fast_frames() or now - self._last_cat_t < ACTIVE_AFTER_CAT_S
        return DETECT_HZ if busy else DETECT_IDLE_HZ

    def _time(self, stage: str, seconds: float) -> None:
        ms = seconds * 1000.0
        old = self.timings.get(stage)
        self.timings[stage] = ms if old is None else old + TIMING_ALPHA * (ms - old)

    def tap_to_floor(self, x: float, y: float) -> npt.NDArray[np.float64] | None:
        """Floor point under a tap on the preview (x, y in 0..1 of the picture)."""
        with self._lock:
            view = self._view
        if view is None:
            return None
        u, v = x * view.cam.width, y * view.cam.height
        return geometry.pixel_to_floor(u, v, view.cam, view.pose, self.store.settings.floor_z)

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
            K = np.asarray(K, dtype=np.float64).copy()  # the SDK gives K for the current resolution
        D = np.zeros(5) if D is None else np.asarray(D, dtype=np.float64)
        self._cam = geometry.CameraModel(K=K, D=D, width=w, height=h)
        return self._cam

    def _grab_frame(self) -> npt.NDArray[np.uint8] | None:
        media = self.mini.media
        if getattr(media, "camera", None) is None:  # no camera (media disabled): don't log-spam
            return None
        try:
            return media.get_frame()
        except Exception as e:
            log.debug("get_frame failed: %s", e)
            return None

    def _sim_frame(self, pose, floor_z: float):  # type: ignore[no-untyped-def]
        if self._simcam is None:
            from .simcam import SimCamera, sim_camera_model

            self._simcam = SimCamera(sim_camera_model())
        img = self._simcam.render(pose, floor_z, self.overlay.laser_on, self._fake.xy)
        return img, self._simcam.cam

    def _run(self) -> None:
        detector: CatDetector | None = None
        last_detect = last_preview = last_fake = last_sim = 0.0
        frames = 0
        fps_t0 = time.monotonic()
        while not self._stop.is_set():
            s = self.store.settings
            now = time.monotonic()
            t0 = time.perf_counter()
            image = self._grab_frame()
            if image is not None:
                self._time("grab", time.perf_counter() - t0)
            pose = self.head_pose()
            self.camera_ok = image is not None
            cam = self._camera_model(image) if image is not None else None
            self.simulated_camera = image is None and s.fake_cat
            if self.simulated_camera and pose is not None and now - last_sim >= 1.0 / SIM_FPS:
                last_sim = now
                image, cam = self._sim_frame(pose, s.floor_z)
                now = time.monotonic()
            if image is not None and pose is not None and cam is not None:
                with self._lock:
                    self._frame = Frame(t=now, image=image, pose=pose, cam=cam)

            if s.fake_cat:
                dt = min(now - last_fake, 0.2) if last_fake else 0.0
                last_fake = now
                self._fake.step(now, dt, self.overlay.dot_xy, self.overlay.laser_on)
                with self._lock:
                    self._cat, self._det = CatObs(t=now, xy=self._fake.xy.copy()), None
            elif self.camera_ok and pose is not None and now - last_detect >= 1.0 / self._detect_hz(now):
                last_detect = now
                if detector is None and self.detector_error is None:
                    try:
                        detector = CatDetector()
                        self.model_name = detector.model_name
                        log.info("Cat detector: %s", detector.model_name)
                    except Exception as e:
                        self.detector_error = f"cat detector unavailable: {e}"
                        log.error(self.detector_error)
                if detector is not None:
                    t0 = time.perf_counter()
                    self._detect(detector, image, pose, cam, s, now)
                    self._time("detect", time.perf_counter() - t0)

            if now - self._preview_wanted > PREVIEW_IDLE_S:
                if self._jpeg is not None:  # nobody is watching: no stale picture for the next viewer
                    with self._lock:
                        self._jpeg = None
            elif now - last_preview >= 1.0 / PREVIEW_HZ:
                last_preview = now
                t0 = time.perf_counter()
                frame = self.latest_frame()
                if frame is not None and now - frame.t < 1.0:
                    img, view = self._render(frame, s), View(frame.pose, frame.cam)
                else:
                    img, view = self._render_map(s), None
                ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok:
                    with self._lock:
                        self._jpeg, self._view = buf.tobytes(), view
                self._time("preview", time.perf_counter() - t0)

            frames += 1
            if now - fps_t0 >= 2.0:
                self.fps, frames, fps_t0 = frames / (now - fps_t0), 0, now
            if image is None or self.simulated_camera:
                time.sleep(0.02)
            elif not self.fast_frames():
                # Nothing needs every picture: sleep until the next detection (or preview, while watched).
                due = last_detect + 1.0 / self._detect_hz(now)
                if time.monotonic() - self._preview_wanted <= PREVIEW_IDLE_S:
                    due = min(due, last_preview + 1.0 / PREVIEW_HZ)
                wait = due - time.monotonic()
                if wait > 0:
                    self._stop.wait(wait)

    def _expected_cat_px(self, pose, cam, floor_z: float, now: float) -> tuple[float, float] | None | bool:  # type: ignore[no-untyped-def]
        """Where the recently seen cat should be in this picture: pixel, None if outside it, False if no recent cat."""
        prev = self._cat
        if prev is None or now - prev.t > EXPECT_CAT_S:
            return False
        p = geometry.project_point([prev.xy[0], prev.xy[1], floor_z], cam, pose)
        if p is None or not (0 <= p[0] < cam.width and 0 <= p[1] < cam.height):
            return None
        return float(p[0]), float(p[1])

    def _zoom_region(self, pose, cam, floor_z: float, expected: tuple[float, float]):  # type: ignore[no-untyped-def]
        """The crop to look at again for the expected cat, and the cat's expected height in pixels; None if
        the cat would be big enough in the full picture already."""
        prev = self._cat
        assert prev is not None
        top = geometry.project_point([prev.xy[0], prev.xy[1], floor_z + CAT_SIZE_M], cam, pose)
        if top is None:
            return None
        cat_h = expected[1] - top[1]
        if cat_h <= 1:
            return None
        ch = max(float(INPUT_H), ZOOM_CAT_HEIGHTS * cat_h)
        cw = ch * INPUT_W / INPUT_H
        if cw > ZOOM_MAX_FRACTION * cam.width or ch > ZOOM_MAX_FRACTION * cam.height:
            return None
        cw, ch = int(round(cw)), int(round(ch))
        cx, cy = expected[0], expected[1] - cat_h / 2
        x0 = int(np.clip(cx - cw / 2, 0, cam.width - cw))
        y0 = int(np.clip(cy - ch / 2, 0, cam.height - ch))
        return (x0, y0, cw, ch), cat_h

    def _detect(self, detector: CatDetector, frame, pose, cam, s, now: float) -> None:  # type: ignore[no-untyped-def]
        floor_z = s.floor_z
        dets = detector.detect(frame, classes=(COCO_CAT, COCO_PERSON))
        if any(d.label == COCO_PERSON for d in dets):
            self._last_person_t = now
        cats = [d for d in dets if d.label == COCO_CAT]
        expected = self._expected_cat_px(pose, cam, floor_z, now)
        zoomed = None
        if not cats and isinstance(expected, tuple):
            zoom = self._zoom_region(pose, cam, floor_z, expected)
            if zoom is not None:
                region, cat_h = zoom
                t0 = time.perf_counter()
                lo, hi = ZOOM_SIZE_RANGE
                cats = [d for d in detector.detect(frame, (COCO_CAT,), region) if lo * cat_h <= d.y2 - d.y1 <= hi * cat_h]
                self._time("zoom", time.perf_counter() - t0)
                zoomed = list(region)
        outcome = "seen" if cats else ("missed_in_view" if expected else "out_of_view" if expected is None else None)
        if outcome is not None:
            with self._lock:
                self._visibility[outcome] += 1
                if cats and zoomed:
                    self._zoom_hits += 1
                if any(d.label == COCO_PERSON for d in dets):
                    self._person_rounds += 1
        if s.record_frames and now - self._last_person_t > NO_PERSON_S:
            kind = {"seen": "cat", "missed_in_view": "miss"}.get(outcome or "", "scene" if outcome is None and not dets else None)
            if kind is not None:
                if self._recorder is None:
                    self._recorder = FrameRecorder()
                meta = {
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "model": detector.model_name,
                    "head_pose": np.asarray(pose).tolist(), "floor_z": floor_z,
                    "detections": [{"label": d.label, "score": d.score, "box": [d.x1, d.y1, d.x2, d.y2]} for d in dets],
                    "expected_cat_px": list(expected) if isinstance(expected, tuple) else None,
                    "zoom_region": zoomed,
                    "zoom_detections": [{"score": d.score, "box": [d.x1, d.y1, d.x2, d.y2]} for d in cats] if zoomed else [],
                }
                self._recorder.offer(kind, frame, meta, now)
        if not cats:
            with self._lock:
                self._det = None
            return
        self._last_cat_t = now
        best = cats[0]
        xy = geometry.pixel_to_floor(*best.bottom_center, cam, pose, floor_z)
        if xy is not None and float(np.hypot(*xy)) > PLAY_AREA_M:
            xy = None
        with self._lock:
            self._det = best
            if xy is not None:
                prev = self._cat
                if prev is not None and now - prev.t < 1.0 and np.linalg.norm(prev.xy - xy) < 0.5:
                    xy = 0.5 * prev.xy + 0.5 * xy  # light smoothing
                self._cat = CatObs(t=now, xy=xy)

    # --- drawing ---

    def _render(self, frame: Frame, s) -> npt.NDArray[np.uint8]:  # type: ignore[no-untyped-def]
        cam, pose = frame.cam, frame.pose
        r = PREVIEW_WIDTH / frame.image.shape[1]  # drawn on the small picture: camera pixels * r
        img = cv2.resize(frame.image, (PREVIEW_WIDTH, int(round(frame.image.shape[0] * r))), interpolation=cv2.INTER_AREA)
        k = PREVIEW_WIDTH / 1280  # sizes below are for a 1280 px wide picture

        def px(xy):  # type: ignore[no-untyped-def]
            p = geometry.project_point([xy[0], xy[1], s.floor_z], cam, pose)
            if p is None or not (0 <= p[0] < cam.width and 0 <= p[1] < cam.height):
                return None
            return int(round(p[0] * r)), int(round(p[1] * r))

        def n(v: float) -> int:
            return max(1, int(round(v * k)))

        with self._lock:
            det, cat = self._det, self._cat
        if det is not None:
            x1, y1, x2, y2 = (int(v * r) for v in (det.x1, det.y1, det.x2, det.y2))
            cv2.rectangle(img, (x1, y1), (x2, y2), (0, 220, 0), n(3))
            cv2.putText(img, f"cat {det.score:.2f}", (x1, max(n(30), y1 - n(10))),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0 * k, (0, 220, 0), n(2))
        if s.fake_cat and cat is not None and not self.simulated_camera:
            p = px(cat.xy)
            if p:
                cv2.circle(img, p, n(28), (0, 160, 255), n(4))
        if self.overlay.dot_xy is not None:
            p = px(self.overlay.dot_xy)
            if p:
                cv2.circle(img, p, n(16), (0, 0, 255), n(3))

        g = self.overlay.guide
        if g.get("ideal") is not None:  # mounting helper: green ring = good enough, arrow = which way
            c = px(g["ideal"])
            if c:
                edge = px(np.asarray(g["ideal"]) + np.array([0.0, g.get("tolerance_m", 0.05)]))
                radius = int(math.dist(c, edge)) if edge else n(60)
                cv2.circle(img, c, max(radius, n(12)), (0, 200, 0), n(3))
                cv2.drawMarker(img, c, (0, 200, 0), cv2.MARKER_CROSS, n(24), n(2))
                m = px(g["measured"]) if g.get("measured") is not None else None
                if m:
                    cv2.circle(img, m, n(12), (0, 0, 255), n(3))
                    if math.dist(m, c) > n(14):
                        cv2.arrowedLine(img, m, c, (0, 255, 255), n(3), tipLength=0.2)
        else:
            if g.get("target") is not None:  # aim test: where you tapped
                t = px(g["target"])
                if t:
                    cv2.drawMarker(img, t, (255, 255, 0), cv2.MARKER_CROSS, n(36), n(3))
            if g.get("measured") is not None:  # where the dot was measured
                m = px(g["measured"])
                if m:
                    cv2.circle(img, m, n(14), (0, 0, 255), n(3))

        return self._label(img)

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
        return self._label(img, extra="  (map view)")

    def _label(self, img, extra: str = ""):  # type: ignore[no-untyped-def]
        """Status text on a PREVIEW_WIDTH-wide picture."""
        text = self.overlay.text + extra + ("  (simulated camera)" if self.simulated_camera else "")
        cv2.putText(img, text, (10, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 4)
        cv2.putText(img, text, (10, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        return img
