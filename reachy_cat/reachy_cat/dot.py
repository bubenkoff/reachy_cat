"""Find the laser dot in camera images by blinking: compare a frame with the laser off to one with
it on (same head pose). The dot is the one small spot that got redder/brighter.

Blinking makes this robust where a single-frame "find the red spot" would not be: red objects,
a faint dot in daylight, or a dot the camera sees as white (overexposed center, red halo).
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
import numpy.typing as npt

Image = npt.NDArray[np.uint8]

MIN_PEAK = 18.0  # minimum brightening of the dot (0..255 scale, after blur)
MIN_SNR = 7.0  # peak vs. the noise of the difference image
MAX_AREA_FRACTION = 0.004  # a dot is small; a big changed area is something that moved
SECOND_PEAK_RATIO = 0.5  # a competing spot this strong makes the result ambiguous


@dataclass(frozen=True)
class Dot:
    u: float  # pixel coordinates in the full frame
    v: float
    peak: float
    snr: float
    area: int


def change_score(off: Image, on: Image) -> npt.NDArray[np.float32]:
    """Per-pixel "got redder or brighter" score; global brightness shifts cancel out."""
    d = on.astype(np.float32) - off.astype(np.float32)
    score = d[..., 2] - 0.25 * (d[..., 0] + d[..., 1])  # B, G, R order
    score -= float(np.median(score))
    return cv2.GaussianBlur(score, (5, 5), 0)


def find_dot(
    off: Image,
    on: Image,
    near: tuple[float, float] | None = None,
    radius: float | None = None,
) -> Dot | None:
    """The laser dot in ``on`` (not in ``off``), optionally only within ``radius`` px of ``near``."""
    h, w = on.shape[:2]
    x0, y0, x1, y1 = 0, 0, w, h
    if near is not None and radius is not None:
        x0, y0 = max(0, int(near[0] - radius)), max(0, int(near[1] - radius))
        x1, y1 = min(w, int(near[0] + radius) + 1), min(h, int(near[1] + radius) + 1)
        if x1 - x0 < 8 or y1 - y0 < 8:
            return None
    score = change_score(off[y0:y1, x0:x1], on[y0:y1, x0:x1])
    _, peak, _, (px, py) = cv2.minMaxLoc(score)
    noise = 1.4826 * float(np.median(np.abs(score))) + 0.5
    snr = peak / noise
    if peak < MIN_PEAK or snr < MIN_SNR:
        return None

    mask = (score >= 0.5 * peak).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    label = labels[py, px]
    area = int(stats[label, cv2.CC_STAT_AREA])
    if area > MAX_AREA_FRACTION * w * h:
        return None
    blob = labels == label

    # Ambiguity: another strong spot elsewhere (moving cat, reflection, second dot).
    others = score.copy()
    others[cv2.dilate(blob.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0] = 0
    if float(others.max()) > SECOND_PEAK_RATIO * peak:
        return None

    ys, xs = np.nonzero(blob)
    weights = score[ys, xs]
    u = float(np.sum(xs * weights) / np.sum(weights)) + x0
    v = float(np.sum(ys * weights) / np.sum(weights)) + y0
    return Dot(u=u, v=v, peak=float(peak), snr=float(snr), area=area)
