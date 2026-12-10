"""Cat detector: NanoDet-Plus (COCO) from the OpenCV model zoo, run with onnxruntime (OpenCV DNN as fallback).

Model: https://huggingface.co/opencv/object_detection_nanodet (Apache-2.0), rebuilt for the robot by
``tools/build_detector_model.py``: a 416x288 input (the camera is 16:9, so the original square input was
44% padding; 288 rather than 256 rows keeps the picture on the original's 32-pixel grid, which makes
the results identical to the original model's), the colour normalisation folded into the first layer, and an INT8 version calibrated on
the robot's own camera pictures. Pre/post-processing follows the zoo's reference implementation
(Apache-2.0), reduced to the classes we need (cat; person for laser safety).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import numpy.typing as npt

# The published model the files in models/ are built from (tools/build_detector_model.py).
MODEL_REPO = "opencv/object_detection_nanodet"
MODEL_FILE = "object_detection_nanodet_2022nov.onnx"
MODEL_REVISION = "5bfd47077350a726ad440dd7bd1e1e35e8ebcfb2"
MODELS = Path(__file__).with_name("models")
MODEL_FP32 = MODELS / "nanodet_416x288.onnx"
MODEL_INT8 = MODELS / "nanodet_416x288_int8.onnx"

COCO_PERSON = 0
COCO_CAT = 15
INPUT_W, INPUT_H = 416, 288  # 16:9 picture: 416x234 + borders; keeps the original grid alignment
STRIDES = (8, 16, 32)
REG_MAX = 7
MEAN = np.array([103.53, 116.28, 123.675], dtype=np.float32)  # BGR; folded into the model
STD = np.array([57.375, 57.12, 58.395], dtype=np.float32)
ORT_THREADS = 2  # the robot's other processes keep the CPU busy; more threads was slower (measured)


def letterbox(bgr: npt.NDArray[np.uint8]) -> tuple[npt.NDArray[np.float32], float, int, int]:
    """Fit a BGR picture into the model input (black borders); return the 1x3xHxW blob, scale, top, left."""
    h, w = bgr.shape[:2]
    scale = min(INPUT_W / w, INPUT_H / h)
    nh, nw = int(round(h * scale)), int(round(w * scale))
    top, left = (INPUT_H - nh) // 2, (INPUT_W - nw) // 2
    resized = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA)
    blob = np.zeros((1, 3, INPUT_H, INPUT_W), np.float32)
    blob[0, :, top:top + nh, left:left + nw] = resized.transpose(2, 0, 1)
    return blob, scale, top, left


@dataclass(frozen=True)
class Detection:
    """A detected object (a cat unless ``label`` says otherwise), in pixels of the original image."""

    x1: float
    y1: float
    x2: float
    y2: float
    score: float
    label: int = COCO_CAT

    @property
    def bottom_center(self) -> tuple[float, float]:
        """Where the cat touches the floor (approximately)."""
        return (self.x1 + self.x2) / 2.0, self.y2

    @property
    def width(self) -> float:
        return self.x2 - self.x1


log = logging.getLogger(__name__)


class CatDetector:
    """Finds cats (and people) in BGR images."""

    def __init__(self, model_path: str | Path | None = None, score_threshold: float = 0.3,
                 nms_threshold: float = 0.6, threads: int = ORT_THREADS):
        self.score_threshold = score_threshold
        self.nms_threshold = nms_threshold
        self._ort = None
        try:  # onnxruntime is ~1.7x faster than OpenCV DNN on the robot's Raspberry Pi CM4
            import onnxruntime as ort

            path = Path(model_path) if model_path else (MODEL_INT8 if MODEL_INT8.exists() else MODEL_FP32)
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = threads
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            # Idle threads sleep instead of spinning: ~20% less CPU per detection at the same speed (measured
            # on the robot), which the daemon and the control loop get back.
            opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
            opts.log_severity_level = 3
            self._ort = ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
            self._ort_input = self._ort.get_inputs()[0].name
        except ImportError as e:  # not installed: OpenCV DNN works everywhere (the FP32 model)
            log.info("onnxruntime unavailable (%s); using OpenCV DNN", e)
            path = Path(model_path) if model_path else MODEL_FP32
            self.net = cv2.dnn.readNet(str(path))
            self._out_names = self.net.getUnconnectedOutLayersNames()
        self.model_name = path.name
        self._anchors = []
        for stride in STRIDES:
            xs, ys = np.meshgrid(np.arange(INPUT_W // stride) * stride, np.arange(INPUT_H // stride) * stride)
            centers = np.column_stack((xs.ravel(), ys.ravel())).astype(np.float32) + 0.5 * (stride - 1)
            self._anchors.append(centers)
        self._project = np.arange(REG_MAX + 1, dtype=np.float32)

    def detect(
        self, bgr: npt.NDArray[np.uint8], classes: tuple[int, ...] = (COCO_CAT,),
        region: tuple[int, int, int, int] | None = None,
    ) -> list[Detection]:
        """Return detections of the given COCO classes (default: cats), best first. With ``region``
        (x, y, width, height), only that part of the picture is looked at, at its full resolution: a
        zoom for a small, far-away cat. Boxes are in pixels of the whole picture either way."""
        x0 = y0 = 0
        if region is not None:
            x0, y0, rw, rh = region
            bgr = np.ascontiguousarray(bgr[y0:y0 + rh, x0:x0 + rw])
        h, w = bgr.shape[:2]
        blob, scale, top, left = letterbox(bgr)
        outs = self._infer(blob)
        result: list[Detection] = []
        for cls in classes:
            result += self._decode(outs, cls, scale, top, left, w, h)
        if x0 or y0:
            result = [Detection(d.x1 + x0, d.y1 + y0, d.x2 + x0, d.y2 + y0, d.score, d.label) for d in result]
        return sorted(result, key=lambda d: d.score, reverse=True)

    def _infer(self, blob):  # type: ignore[no-untyped-def]
        """Raw outputs ordered per stride (8, 16, 32): class scores (…, 80), then box distributions (…, 32)."""
        if self._ort is None:
            self.net.setInput(blob)
            outs = self.net.forward(self._out_names)
        else:
            outs = self._ort.run(None, {self._ort_input: blob})
        return sorted(outs, key=lambda o: (-o.shape[1], -o.shape[2]))

    def _decode(self, outs, cls: int, scale: float, top: int, left: int, w: int, h: int) -> list[Detection]:  # type: ignore[no-untyped-def]
        boxes, scores = [], []
        for stride, cls_out, box_out, anchors in zip(STRIDES, outs[::2], outs[1::2], self._anchors):
            cls_out = cls_out.reshape(-1, cls_out.shape[-1])
            box_out = box_out.reshape(-1, 4 * (REG_MAX + 1))
            cat_scores = cls_out[:, cls]
            keep = cat_scores > self.score_threshold
            if not np.any(keep):
                continue
            dist = box_out[keep].reshape(-1, REG_MAX + 1)
            dist = np.exp(dist - dist.max(axis=1, keepdims=True))
            dist = (dist / dist.sum(axis=1, keepdims=True)) @ self._project
            dist = dist.reshape(-1, 4) * stride
            centers = anchors[keep]
            x1y1 = centers - dist[:, :2]
            x2y2 = centers + dist[:, 2:]
            boxes.append(np.clip(np.hstack((x1y1, x2y2)), 0, [INPUT_W, INPUT_H, INPUT_W, INPUT_H]))
            scores.append(cat_scores[keep])
        if not boxes:
            return []
        all_boxes = np.vstack(boxes)
        all_scores = np.concatenate(scores)
        xywh = np.hstack((all_boxes[:, :2], all_boxes[:, 2:] - all_boxes[:, :2]))
        idx = cv2.dnn.NMSBoxes(xywh.tolist(), all_scores.tolist(), self.score_threshold, self.nms_threshold)
        result = []
        for i in np.asarray(idx).reshape(-1):
            x1, y1, x2, y2 = all_boxes[i]
            result.append(
                Detection(
                    x1=float(np.clip((x1 - left) / scale, 0, w)),
                    y1=float(np.clip((y1 - top) / scale, 0, h)),
                    x2=float(np.clip((x2 - left) / scale, 0, w)),
                    y2=float(np.clip((y2 - top) / scale, 0, h)),
                    score=float(all_scores[i]),
                    label=cls,
                )
            )
        return result
