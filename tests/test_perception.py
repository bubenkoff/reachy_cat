"""Perception bookkeeping: how often it detects, how it classifies a missed cat, which pictures it saves."""

import time

import numpy as np
import pytest

from reachy_cat import geometry
from reachy_cat.config import Settings, Store
from reachy_cat.detector import COCO_CAT, COCO_PERSON, Detection
from reachy_cat.game import CatObs
from reachy_cat.perception import ACTIVE_AFTER_CAT_S, DETECT_HZ, DETECT_IDLE_HZ, Perception
from reachy_cat.recorder import MIN_GAP_S, FrameRecorder

W, H = 1280, 720
CAM = geometry.CameraModel(K=np.array([[640.0, 0, W / 2], [0, 640.0, H / 2], [0, 0, 1]]), D=np.zeros(5), width=W, height=H)


def head_down(pitch_deg: float = 30.0) -> np.ndarray:
    """Head looking straight ahead and down (its height comes from Settings.floor_z)."""
    from scipy.spatial.transform import Rotation

    T = np.eye(4)
    T[:3, :3] = Rotation.from_euler("y", pitch_deg, degrees=True).as_matrix()
    return T


class FakeDetector:
    model_name = "fake"

    def __init__(self, dets, zoomed=()):
        self.dets, self.zoomed, self.regions = dets, list(zoomed), []

    def detect(self, image, classes, region=None):
        if region is not None:
            self.regions.append(region)
            return [d for d in self.zoomed if d.label in classes]
        return [d for d in self.dets if d.label in classes]


@pytest.fixture
def perception(tmp_path):
    p = Perception(mini=None, store=Store(tmp_path))  # the robot is only used by the thread, not started here
    return p


def cat_box(score: float = 0.8) -> Detection:
    return Detection(600, 400, 700, 500, score, COCO_CAT)


def test_detects_fast_only_when_needed(perception):
    now = 1000.0
    assert perception._detect_hz(now) == DETECT_IDLE_HZ
    perception.playing = lambda: True
    assert perception._detect_hz(now) == DETECT_HZ
    perception.playing = lambda: False
    perception.fast_frames = lambda: True
    assert perception._detect_hz(now) == DETECT_HZ
    perception.fast_frames = lambda: False
    perception._last_cat_t = now - ACTIVE_AFTER_CAT_S / 2
    assert perception._detect_hz(now) == DETECT_HZ
    perception._last_cat_t = now - ACTIVE_AFTER_CAT_S - 1
    assert perception._detect_hz(now) == DETECT_IDLE_HZ


def test_a_missed_cat_is_told_apart_from_one_out_of_the_picture(perception):
    s = Settings()
    pose = head_down()
    img = np.zeros((H, W, 3), np.uint8)
    # Where the camera looks: a floor point straight ahead of the head, in the middle of the picture.
    ahead = geometry.pixel_to_floor(W / 2, H * 0.7, CAM, pose, s.floor_z)
    assert ahead is not None

    perception._detect(FakeDetector([]), img, pose, CAM, s, now=10.0)  # no cat known yet: not counted
    assert perception.visibility() == {}

    perception._detect(FakeDetector([cat_box()]), img, pose, CAM, s, now=11.0)
    assert perception.visibility() == {"seen": 1}

    perception._cat = CatObs(t=11.0, xy=np.asarray(ahead))  # it was right where the camera looks
    perception._detect(FakeDetector([]), img, pose, CAM, s, now=11.5)
    assert perception.visibility()["missed_in_view"] == 1

    perception._cat = CatObs(t=11.0, xy=np.array([-1.0, 0.0]))  # behind the robot
    perception._detect(FakeDetector([]), img, pose, CAM, s, now=11.6)
    assert perception.visibility()["out_of_view"] == 1

    person = Detection(100, 100, 300, 600, 0.9, COCO_PERSON)
    perception._detect(FakeDetector([cat_box(), person]), img, pose, CAM, s, now=11.7)
    assert perception.visibility()["person"] == 1  # someone was in the picture too: why nothing was saved

    perception.reset_visibility()
    assert perception.visibility() == {}


def test_a_far_cat_missed_in_the_whole_picture_is_looked_for_zoomed_in(perception):
    s = Settings()
    pose = head_down(10.0)
    img = np.zeros((H, W, 3), np.uint8)
    far = np.array([2.0, 0.1])  # a cat 2 m away is small in the picture
    perception._cat = CatObs(t=10.0, xy=far)
    base = geometry.project_point([far[0], far[1], s.floor_z], CAM, pose)
    top = geometry.project_point([far[0], far[1], s.floor_z + 0.25], CAM, pose)
    cat_h = base[1] - top[1]
    right_size = Detection(base[0] - cat_h, base[1] - cat_h, base[0] + cat_h, base[1], 0.4, COCO_CAT)
    too_big = Detection(base[0] - 4 * cat_h, base[1] - 4 * cat_h, base[0] + 4 * cat_h, base[1], 0.9, COCO_CAT)

    det = FakeDetector([], zoomed=[too_big])
    perception._detect(det, img, pose, CAM, s, now=10.2)
    assert len(det.regions) == 1  # looked again, zoomed in around the cat
    x0, y0, cw, ch = det.regions[0]
    assert x0 <= base[0] <= x0 + cw and y0 <= base[1] <= y0 + ch and cw < W / 2
    assert perception.visibility() == {"missed_in_view": 1}  # a box of the wrong size is not the cat

    perception._detect(FakeDetector([], zoomed=[right_size]), img, pose, CAM, s, now=10.3)
    assert perception.visibility() == {"missed_in_view": 1, "seen": 1, "zoomed": 1}
    assert perception._cat.t == 10.3 and np.linalg.norm(perception._cat.xy - far) < 0.1

    near = np.asarray(geometry.pixel_to_floor(W / 2, H * 0.8, CAM, head_down(30.0), s.floor_z))
    perception._cat = CatObs(t=10.3, xy=near)  # a near cat is big enough in the whole picture: no zoom
    det = FakeDetector([])
    perception._detect(det, img, head_down(30.0), CAM, s, now=10.4)
    assert det.regions == []


def test_pictures_are_saved_by_kind_and_never_with_people(perception, tmp_path):
    s = Settings(record_frames=True)
    pose = head_down()
    img = np.zeros((H, W, 3), np.uint8)
    offered = []

    class Recorder:
        def offer(self, kind, image, meta, now):
            offered.append((kind, meta))
            return True

    perception._recorder = Recorder()
    perception._detect(FakeDetector([]), img, pose, CAM, s, now=100.0)
    perception._detect(FakeDetector([cat_box()]), img, pose, CAM, s, now=101.0)
    assert [k for k, _ in offered] == ["scene", "cat"]
    assert offered[1][1]["detections"][0]["label"] == COCO_CAT

    person = Detection(100, 100, 300, 700, 0.9, COCO_PERSON)
    perception._detect(FakeDetector([person, cat_box()]), img, pose, CAM, s, now=102.0)
    perception._detect(FakeDetector([cat_box()]), img, pose, CAM, s, now=103.0)  # person seen just before
    assert len(offered) == 2

    perception._detect(FakeDetector([cat_box()]), img, pose, CAM, Settings(record_frames=False), now=200.0)
    assert len(offered) == 2


def test_recorder_spaces_pictures_and_keeps_the_newest(tmp_path, monkeypatch):
    import reachy_cat.recorder as rec

    monkeypatch.setattr(rec, "MAX_PER_KIND", 3)
    r = FrameRecorder(tmp_path)
    img = np.zeros((72, 128, 3), np.uint8)
    assert r.offer("miss", img, {"n": 0}, now=0.0)
    assert not r.offer("miss", img, {"n": 1}, now=MIN_GAP_S["miss"] / 2)
    t = 0.0
    for n in range(5):
        t += MIN_GAP_S["miss"]
        assert r.offer("miss", img, {"n": n}, now=t)
        time.sleep(0.01)  # distinct file names (milliseconds)
        deadline = time.time() + 2
        while r._queue.qsize() and time.time() < deadline:
            time.sleep(0.01)
    time.sleep(0.2)
    assert r.counts()["miss"] == 3
    assert len(list((tmp_path / "miss").glob("*.json"))) == 3
