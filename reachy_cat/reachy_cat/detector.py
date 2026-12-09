"""Cat detector: NanoDet-Plus (COCO, 416x416) from the OpenCV model zoo, run with OpenCV DNN.

Model: https://huggingface.co/opencv/object_detection_nanodet (Apache-2.0), pinned to a
revision. Pre/post-processing follows the zoo's reference implementation (Apache-2.0),
reduced to the classes we need (cat; person for laser safety). Small (3.8 MB) and fast enough for the robot's CM4.
"""

from __future__ import annotations

import logging

from dataclasses import dataclass

import cv2
import numpy as np
import numpy.typing as npt

MODEL_REPO = "opencv/object_detection_nanodet"
MODEL_FILE = "object_detection_nanodet_2022nov.onnx"
MODEL_REVISION = "5bfd47077350a726ad440dd7bd1e1e35e8ebcfb2"

COCO_PERSON = 0
COCO_CAT = 15
INPUT_SIZE = 416
STRIDES = (8, 16, 32, 64)
REG_MAX = 7
MEAN = np.array([103.53, 116.28, 123.675], dtype=np.float32)  # BGR
STD = np.array([57.375, 57.12, 58.395], dtype=np.float32)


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


def download_model() -> str:
    """Fetch the ONNX weights from the Hugging Face Hub (cached after the first call)."""
    from huggingface_hub import hf_hub_download

    return hf_hub_download(MODEL_REPO, MODEL_FILE, revision=MODEL_REVISION)


log = logging.getLogger(__name__)


class CatDetector:
    """Finds cats in BGR images."""

    def __init__(self, model_path: str | None = None, score_threshold: float = 0.35, nms_threshold: float = 0.6):
        self.score_threshold = score_threshold
        self.nms_threshold = nms_threshold
        path = model_path or download_model()
        self._ort = None
        try:  # onnxruntime is ~1.7x faster than OpenCV DNN on the robot's Raspberry Pi CM4
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2  # the robot's other processes keep the CPU busy; more threads was slower
            opts.log_severity_level = 3
            self._ort = ort.InferenceSession(path, opts, providers=["CPUExecutionProvider"])
            self._ort_input = self._ort.get_inputs()[0].name
        except Exception as e:  # not installed: OpenCV DNN works everywhere
            log.info("onnxruntime unavailable (%s); using OpenCV DNN", e)
            self.net = cv2.dnn.readNet(path)
            self._out_names = self.net.getUnconnectedOutLayersNames()
        self._anchors = []
        for stride in STRIDES:
            n = INPUT_SIZE // stride
            xs, ys = np.meshgrid(np.arange(n) * stride, np.arange(n) * stride)
            centers = np.column_stack((xs.ravel(), ys.ravel())).astype(np.float32) + 0.5 * (stride - 1)
            self._anchors.append(centers)
        self._project = np.arange(REG_MAX + 1, dtype=np.float32)

    def detect(self, bgr: npt.NDArray[np.uint8], classes: tuple[int, ...] = (COCO_CAT,)) -> list[Detection]:
        """Return detections of the given COCO classes (default: cats), best first."""
        h, w = bgr.shape[:2]
        scale = INPUT_SIZE / max(h, w)
        nh, nw = int(round(h * scale)), int(round(w * scale))
        top, left = (INPUT_SIZE - nh) // 2, (INPUT_SIZE - nw) // 2
        resized = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA)
        boxed = cv2.copyMakeBorder(
            resized, top, INPUT_SIZE - nh - top, left, INPUT_SIZE - nw - left, cv2.BORDER_CONSTANT, value=0
        )
        blob = cv2.dnn.blobFromImage((boxed.astype(np.float32) - MEAN) / STD)
        outs = self._infer(blob)

        result: list[Detection] = []
        for cls in classes:
            result += self._decode(outs, cls, scale, top, left, w, h)
        return sorted(result, key=lambda d: d.score, reverse=True)

    def _infer(self, blob):  # type: ignore[no-untyped-def]
        """Raw outputs ordered per stride (8, 16, 32): class scores (…, 80), then box distributions (…, 32)."""
        if self._ort is None:
            self.net.setInput(blob)
            return self.net.forward(self._out_names)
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
            boxes.append(np.clip(np.hstack((x1y1, x2y2)), 0, INPUT_SIZE))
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
