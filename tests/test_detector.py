"""Detector test on a real photo. Needs the model (downloaded once from the HF Hub) and a test
image; set REACHY_CAT_TEST_IMAGE to a photo with cats, e.g. COCO val2017 000000039769.jpg
(two cats on a couch). Skipped otherwise."""

import os

import cv2
import numpy as np
import pytest

from reachy_cat.detector import CatDetector

IMAGE = os.environ.get("REACHY_CAT_TEST_IMAGE")


@pytest.mark.skipif(not IMAGE or not os.path.exists(IMAGE), reason="set REACHY_CAT_TEST_IMAGE to a cat photo")
def test_finds_two_cats():
    img = cv2.imread(IMAGE)
    dets = CatDetector().detect(img)
    assert len(dets) == 2
    assert all(d.score > 0.4 for d in dets)


def test_blank_image_has_no_cat():
    try:
        det = CatDetector()
    except Exception as e:  # offline and not cached
        pytest.skip(f"model unavailable: {e}")
    assert det.detect(np.full((720, 1280, 3), 127, np.uint8)) == []
