"""Short spoken cheers during play, played on the robot's speaker by the daemon."""

from __future__ import annotations

import logging
import random
import threading
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)

SOUNDS = Path(__file__).parent / "sounds"  # <cue>_<n>.wav, recorded with macOS `say -v Lesya`
DAEMON_URL = "http://localhost:8000/api/media/play_sound"
MIN_GAP_S = 4.0  # at most one phrase this often: cheering, not chattering


class Voice:
    def __init__(self, rng: random.Random | None = None, url: str = DAEMON_URL):
        self.rng = rng or random.Random()
        self.url = url
        self._last = 0.0
        self._files: dict[str, list[Path]] = {}
        for f in sorted(SOUNDS.glob("*.wav")):
            self._files.setdefault(f.stem.rsplit("_", 1)[0], []).append(f)

    def say(self, cue: str, now: float | None = None) -> bool:
        """Play a random phrase for ``cue`` (start, chase, near, shape, lost) unless one played just now."""
        now = time.monotonic() if now is None else now
        files = self._files.get(cue)
        if not files or now - self._last < MIN_GAP_S:
            return False
        self._last = now
        path = self.rng.choice(files)
        threading.Thread(target=self._play, args=(path,), daemon=True, name="voice").start()
        return True

    def _play(self, path: Path) -> None:
        try:
            r = requests.post(self.url, json={"file": str(path)}, timeout=3)
            if r.status_code >= 400:
                log.warning("play_sound %s: %s %s", path.name, r.status_code, r.text[:200])
        except Exception as e:
            log.warning("play_sound failed: %s", e)
