"""Detector test on a real photo. Needs the model (downloaded once from the HF Hub) and a test
image; set REACHY_CAT_TEST_IMAGE to a photo with cats, e.g. COCO val2017 000000039769.jpg
(two cats on a couch). Skipped otherwise."""

import os

import cv2
import numpy as np
import pytest

from reachy_cat.detector import INPUT_H, INPUT_W, MODEL_FP32, MODEL_INT8, CatDetector, letterbox

IMAGE = os.environ.get("REACHY_CAT_TEST_IMAGE")


@pytest.mark.skipif(not IMAGE or not os.path.exists(IMAGE), reason="set REACHY_CAT_TEST_IMAGE to a cat photo")
def test_finds_two_cats():
    img = cv2.imread(IMAGE)
    dets = CatDetector().detect(img)
    assert len(dets) == 2
    assert all(d.score > 0.4 for d in dets)


MODELS = [p for p in (MODEL_FP32, MODEL_INT8) if p.exists()]


def test_shipped_model_is_built():
    assert MODEL_FP32.exists(), "run tools/build_detector_model.py"


@pytest.mark.parametrize("model", MODELS, ids=lambda p: p.name)
def test_model_input_is_wide(model):
    import onnx

    dims = [d.dim_value for d in onnx.load(str(model)).graph.input[0].type.tensor_type.shape.dim]
    assert dims == [1, 3, INPUT_H, INPUT_W]


@pytest.mark.parametrize("model", MODELS, ids=lambda p: p.name)
def test_blank_image_has_no_cat(model):
    assert CatDetector(model).detect(np.full((720, 1280, 3), 127, np.uint8)) == []


@pytest.mark.parametrize("shape", [(720, 1280), (480, 640), (1280, 720)])
def test_letterbox_maps_back_to_the_picture(shape):
    h, w = shape
    img = np.zeros((h, w, 3), np.uint8)
    blob, scale, top, left = letterbox(img)
    assert blob.shape == (1, 3, INPUT_H, INPUT_W)
    assert abs(w * scale - (INPUT_W - 2 * left)) <= 1 and abs(h * scale - (INPUT_H - 2 * top)) <= 1
    assert scale == min(INPUT_W / w, INPUT_H / h)


@pytest.mark.skipif(not IMAGE or not os.path.exists(IMAGE), reason="set REACHY_CAT_TEST_IMAGE to a cat photo")
def test_a_region_is_looked_at_alone_and_mapped_back():
    img = cv2.imread(IMAGE)
    det = CatDetector()
    whole = det.detect(img)
    c = whole[0]
    m = 40
    x0, y0 = max(0, int(c.x1) - m), max(0, int(c.y1) - m)
    region = (x0, y0, min(img.shape[1], int(c.x2) + m) - x0, min(img.shape[0], int(c.y2) + m) - y0)
    zoomed = det.detect(img, region=region)
    assert zoomed, "the cat is found in a crop around it"
    z = zoomed[0]
    assert abs((z.x1 + z.x2) / 2 - (c.x1 + c.x2) / 2) < 30 and abs(z.y2 - c.y2) < 30  # in whole-picture pixels
