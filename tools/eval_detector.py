"""Compare the app's detector models with the original published NanoDet pipeline.

    python tools/eval_detector.py DIR [--model reachy_cat/reachy_cat/models/nanodet_416x256_int8.onnx]

If a picture has a ``<name>.json`` beside it with ``"cat_region": [x1, y1, x2, y2]`` (where the cat
is known to be), both models are also scored against that: found the cat there, and cat boxes elsewhere.

For every picture in DIR it runs the original model (416x416 input, normalised, as published) as the
reference, and the given model through the app's own CatDetector. It reports, for cats and people
separately: how many reference detections the model also finds (same object: IoU >= 0.5), how many
extra ones it adds, and how their scores differ; and the time per picture.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "reachy_cat"))
from reachy_cat.detector import (  # noqa: E402
    COCO_CAT, COCO_PERSON, MEAN, MODEL_FILE, MODEL_FP32, MODEL_REPO, MODEL_REVISION, REG_MAX, STD, CatDetector,
    Detection,
)

REF = 416


class Reference(CatDetector):
    """The published pipeline: 416x416 model, centred letterbox, normalised input."""

    def __init__(self, score_threshold: float) -> None:
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download

        path = hf_hub_download(MODEL_REPO, MODEL_FILE, revision=MODEL_REVISION)
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        self._ort = ort.InferenceSession(path, opts, providers=["CPUExecutionProvider"])
        self._ort_input = self._ort.get_inputs()[0].name
        self.score_threshold, self.nms_threshold = score_threshold, 0.6
        self.model_name = "original 416x416"
        self._anchors = []
        for stride in (8, 16, 32):
            n = REF // stride
            xs, ys = np.meshgrid(np.arange(n) * stride, np.arange(n) * stride)
            self._anchors.append(np.column_stack((xs.ravel(), ys.ravel())).astype(np.float32) + 0.5 * (stride - 1))
        self._project = np.arange(REG_MAX + 1, dtype=np.float32)

    def detect(self, bgr, classes=(COCO_CAT,)):  # type: ignore[no-untyped-def]
        h, w = bgr.shape[:2]
        scale = REF / max(h, w)
        nh, nw = int(round(h * scale)), int(round(w * scale))
        top, left = (REF - nh) // 2, (REF - nw) // 2
        boxed = cv2.copyMakeBorder(cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA),
                                   top, REF - nh - top, left, REF - nw - left, cv2.BORDER_CONSTANT, value=0)
        blob = cv2.dnn.blobFromImage((boxed.astype(np.float32) - MEAN) / STD)
        outs = self._infer(blob)
        res = []
        for c in classes:
            res += self._decode_ref(outs, c, scale, top, left, w, h)
        return sorted(res, key=lambda d: d.score, reverse=True)

    def _decode_ref(self, outs, cls, scale, top, left, w, h):  # type: ignore[no-untyped-def]
        import reachy_cat.detector as d

        saved = d.INPUT_W, d.INPUT_H
        d.INPUT_W = d.INPUT_H = REF  # the shared decoder clips to the input size
        try:
            return self._decode(outs, cls, scale, top, left, w, h)
        finally:
            d.INPUT_W, d.INPUT_H = saved


def iou(a: Detection, b: Detection) -> float:
    ix = max(0.0, min(a.x2, b.x2) - max(a.x1, b.x1))
    iy = max(0.0, min(a.y2, b.y2) - max(a.y1, b.y1))
    inter = ix * iy
    union = (a.x2 - a.x1) * (a.y2 - a.y1) + (b.x2 - b.x1) * (b.y2 - b.y1) - inter
    return inter / union if union > 0 else 0.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--model", type=Path, default=MODEL_FP32)
    ap.add_argument("--threshold", type=float, default=0.3, help="score threshold of the reference")
    ap.add_argument("--model-threshold", type=float, help="score threshold of the model (default: --threshold)")
    args = ap.parse_args()
    files = sorted(p for p in args.folder.rglob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    mt = args.model_threshold if args.model_threshold is not None else args.threshold
    ref, new = Reference(args.threshold), CatDetector(args.model, score_threshold=mt)
    stats = {c: {"ref": 0, "found": 0, "extra": 0, "dscore": []} for c in (COCO_CAT, COCO_PERSON)}
    t_ref = t_new = 0.0
    images_with_cat = {"ref": 0, "new": 0, "both": 0}
    truth = {"pictures": 0, "ref_hit": 0, "new_hit": 0, "ref_false": 0, "new_false": 0}

    def inside(d: Detection, region: list[float]) -> bool:
        cx, cy = (d.x1 + d.x2) / 2, (d.y1 + d.y2) / 2
        return region[0] <= cx <= region[2] and region[1] <= cy <= region[3]

    for p in files:
        img = cv2.imread(str(p))
        if img is None:
            continue
        t0 = time.perf_counter(); r = ref.detect(img, (COCO_CAT, COCO_PERSON)); t1 = time.perf_counter()
        n = new.detect(img, (COCO_CAT, COCO_PERSON)); t2 = time.perf_counter()
        t_ref += t1 - t0; t_new += t2 - t1
        note = p.with_suffix(".json")
        if note.exists():
            region = json.loads(note.read_text()).get("cat_region")
            if region:
                truth["pictures"] += 1
                for key, dets in (("ref", r), ("new", n)):
                    cats_ = [d for d in dets if d.label == COCO_CAT]
                    truth[f"{key}_hit"] += any(inside(d, region) for d in cats_)
                    truth[f"{key}_false"] += sum(not inside(d, region) for d in cats_)
        rc, nc = any(d.label == COCO_CAT for d in r), any(d.label == COCO_CAT for d in n)
        images_with_cat["ref"] += rc; images_with_cat["new"] += nc; images_with_cat["both"] += rc and nc
        for c, st in stats.items():
            rs, ns = [d for d in r if d.label == c], [d for d in n if d.label == c]
            used = set()
            for a in rs:
                st["ref"] += 1
                best = max(((iou(a, b), i) for i, b in enumerate(ns) if i not in used), default=(0.0, -1))
                if best[0] >= 0.5:
                    used.add(best[1]); st["found"] += 1; st["dscore"].append(ns[best[1]].score - a.score)
            st["extra"] += len(ns) - len(used)
    k = max(1, len(files))
    print(f"{len(files)} pictures; model {new.model_name} vs {ref.model_name}")
    print(f"time per picture: reference {t_ref / k * 1000:.0f} ms, model {t_new / k * 1000:.0f} ms (this machine)")
    print(f"pictures with a cat: reference {images_with_cat['ref']}, model {images_with_cat['new']}, both {images_with_cat['both']}")
    if truth["pictures"]:
        t = truth
        print(f"known cat location ({t['pictures']} pictures): found the cat: reference {t['ref_hit']} "
              f"({100 * t['ref_hit'] / t['pictures']:.1f}%), model {t['new_hit']} ({100 * t['new_hit'] / t['pictures']:.1f}%); "
              f"cat boxes elsewhere: reference {t['ref_false']}, model {t['new_false']}")
    for c, st in stats.items():
        name = "cat" if c == COCO_CAT else "person"
        ds = np.array(st["dscore"]) if st["dscore"] else np.zeros(1)
        print(f"{name:6s}: reference {st['ref']}, also found {st['found']} "
              f"({100 * st['found'] / max(1, st['ref']):.0f}%), extra {st['extra']}, "
              f"score change mean {ds.mean():+.3f} (min {ds.min():+.3f}, max {ds.max():+.3f})")


if __name__ == "__main__":
    main()
