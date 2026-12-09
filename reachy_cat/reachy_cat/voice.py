"""Short spoken cheers during play, played on the robot's speaker by the daemon.

With an OpenAI API key (entered on the app page, kept in ~/.config/reachy_cat/openai_key) the phrases
are spoken by OpenAI's text-to-speech, made once and cached on the robot. Without one, or until a
phrase is ready, pre-recorded phrases (macOS voice "Lesya") play instead.
"""

from __future__ import annotations

import hashlib
import logging
import os
import random
import threading
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)

SOUNDS = Path(__file__).parent / "sounds"  # <cue>_<n>.wav, recorded with macOS `say -v Lesya`
DAEMON_URL = "http://localhost:8000/api/media/play_sound"
TTS_URL = "https://api.openai.com/v1/audio/speech"
TTS_MODEL = "gpt-4o-mini-tts"
TTS_VOICE = "coral"
TTS_STYLE = (
    "Speak Ukrainian. You are playing with a cat: warm, playful, excited, a bit high-pitched, "
    "like an owner cheering their cat on. Short and lively."
)

PHRASES: dict[str, list[str]] = {
    "start": ["Кицю, дивись!", "Кіс-кіс-кіс!", "Ой, що це там?", "Глянь, що тут!", "Хто це в нас бігає?"],
    "chase": ["Лови!", "Ну ж бо, лови!", "Швидше!", "Хапай!", "Біжи, біжи!", "Ось вона, лови!", "Тримай її!"],
    "near": ["Майже!", "Молодець!", "Ай, втекла!", "Ще трошки!", "Розумниця!", "Оце так стрибок!"],
    "shape": ["Дивись, дивись!", "Ого, що робить!", "Дивись, кружляє!", "Слідкуй!"],
    "lost": ["Кіс-кіс, де ти?", "Кицю, повертайся!", "Ти куди пішла?", "Іди сюди, тут цікаво!"],
}


class Voice:
    def __init__(self, key_path: Path, cache_dir: Path | None = None, rng: random.Random | None = None,
                 url: str = DAEMON_URL):
        self.key_path = key_path
        self.cache_dir = cache_dir or Path(os.path.expanduser("~/.cache/reachy_cat/voice"))
        self.rng = rng or random.Random()
        self.url = url
        self._last = 0.0
        self._recorded: dict[str, list[Path]] = {}
        for f in sorted(SOUNDS.glob("*.wav")):
            self._recorded.setdefault(f.stem.rsplit("_", 1)[0], []).append(f)
        self._making = threading.Lock()
        self.tts_error: str | None = None
        self.prepare()

    # --- key -----------------------------------------------------------------------------------------
    def _key(self) -> str | None:
        env = os.environ.get("OPENAI_API_KEY", "").strip()
        if env:
            return env
        try:
            return self.key_path.read_text().strip() or None
        except OSError:
            return None

    @property
    def has_key(self) -> bool:
        return self._key() is not None

    def set_key(self, key: str) -> None:
        """Store the key (owner-only file) and make the phrases in the background; '' removes it."""
        key = key.strip()
        if not key:
            self.key_path.unlink(missing_ok=True)
            return
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(key)
        self.tts_error = None
        self.prepare()

    def status(self) -> dict:
        made = sum(self._cached(t).exists() for ts in PHRASES.values() for t in ts)
        total = sum(len(ts) for ts in PHRASES.values())
        return {"key_set": self.has_key, "tts_phrases": f"{made}/{total}", "tts_error": self.tts_error}

    # --- phrases -------------------------------------------------------------------------------------
    def _cached(self, text: str) -> Path:
        h = hashlib.sha1(f"{TTS_MODEL}|{TTS_VOICE}|{TTS_STYLE}|{text}".encode()).hexdigest()[:16]
        return self.cache_dir / f"{h}.wav"

    def prepare(self) -> None:
        """Make the missing phrases with OpenAI TTS, in the background."""
        if self.has_key:
            threading.Thread(target=self._make_all, daemon=True, name="voice-tts").start()

    def _make_all(self) -> None:
        if not self._making.acquire(blocking=False):
            return
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            for texts in PHRASES.values():
                for text in texts:
                    key = self._key()
                    if key is None or self._cached(text).exists():
                        continue
                    r = requests.post(
                        TTS_URL,
                        headers={"Authorization": f"Bearer {key}"},
                        json={"model": TTS_MODEL, "voice": TTS_VOICE, "input": text,
                              "instructions": TTS_STYLE, "response_format": "wav"},
                        timeout=30,
                    )
                    if r.status_code != 200:
                        self.tts_error = f"OpenAI TTS {r.status_code}: {r.text[:200]}"
                        log.warning("%s", self.tts_error)
                        return
                    tmp = self._cached(text).with_suffix(".tmp")
                    tmp.write_bytes(r.content)
                    tmp.replace(self._cached(text))
            self.tts_error = None
            log.info("Voice phrases ready (OpenAI TTS)")
        except Exception as e:
            self.tts_error = f"OpenAI TTS failed: {e}"
            log.warning("%s", self.tts_error)
        finally:
            self._making.release()

    def say(self, cue: str, now: float | None = None, min_gap_s: float = 15.0) -> bool:
        """Play a random phrase for ``cue`` (start, chase, near, shape, lost) unless one played lately."""
        now = time.monotonic() if now is None else now
        if now - self._last < min_gap_s:
            return False
        made = [self._cached(t) for t in PHRASES.get(cue, [])]
        made = [p for p in made if p.exists()] if self.has_key else []
        files = made or self._recorded.get(cue, [])
        if not files:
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
