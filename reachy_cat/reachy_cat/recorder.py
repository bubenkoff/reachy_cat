"""Saves camera pictures on the robot for tuning the cat detector (``Settings.record_frames``).

Three kinds, each in its own folder under ``~/.cache/reachy_cat/frames`` with a JSON note beside it:

- ``cat``: the detector found the cat (one every few seconds);
- ``miss``: the cat should be in the picture (seen moments ago, where the camera now looks) but the
  detector didn't find it; the most useful ones;
- ``scene``: nothing detected, now and then; the usual view, for calibrating the INT8 model.

A picture is never saved while a person is (or was just) in view. Each folder keeps its newest
``MAX_PER_KIND`` pictures. Encoding and writing happen on a background thread, so the perception loop
never waits for the SD card.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import numpy.typing as npt

log = logging.getLogger(__name__)

KINDS = ("cat", "miss", "scene")
MIN_GAP_S = {"cat": 3.0, "miss": 1.0, "scene": 60.0}
MAX_PER_KIND = 400
JPEG_QUALITY = 90


class FrameRecorder:
    def __init__(self, folder: Path | None = None):
        self.folder = folder or Path(os.path.expanduser("~/.cache/reachy_cat/frames"))
        self._last = dict.fromkeys(KINDS, -1e9)
        self._queue: queue.Queue[tuple[str, npt.NDArray[np.uint8], dict[str, Any]]] = queue.Queue(maxsize=4)
        self._thread = threading.Thread(target=self._write_loop, name="frame-recorder", daemon=True)
        self._thread.start()

    def offer(self, kind: str, image: npt.NDArray[np.uint8], meta: dict[str, Any], now: float) -> bool:
        """Queue a picture if this kind is due; never blocks. Returns whether it was taken."""
        if now - self._last[kind] < MIN_GAP_S[kind]:
            return False
        try:
            self._queue.put_nowait((kind, image, meta))
        except queue.Full:
            return False
        self._last[kind] = now
        return True

    def counts(self) -> dict[str, int]:
        return {k: len(list((self.folder / k).glob("*.jpg"))) if (self.folder / k).exists() else 0 for k in KINDS}

    def _write_loop(self) -> None:
        while True:
            kind, image, meta = self._queue.get()
            try:
                self._write(kind, image, meta)
            except Exception as e:
                log.warning("saving a %s picture failed: %s", kind, e)

    def _write(self, kind: str, image: npt.NDArray[np.uint8], meta: dict[str, Any]) -> None:
        folder = self.folder / kind
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if not ok:
            return
        (folder / f"{stamp}.jpg").write_bytes(buf.tobytes())
        (folder / f"{stamp}.json").write_text(json.dumps(meta, default=float))
        pictures = sorted(folder.glob("*.jpg"))
        for old in pictures[: max(0, len(pictures) - MAX_PER_KIND)]:
            old.unlink(missing_ok=True)
            old.with_suffix(".json").unlink(missing_ok=True)
