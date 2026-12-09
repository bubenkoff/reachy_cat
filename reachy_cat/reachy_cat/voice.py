"""Short spoken cheers during play, played on the robot's speaker by the daemon.

With an OpenAI API key (entered on the app page, kept in ~/.config/reachy_cat/openai_key) the phrases,
including ones with the cat's name, are spoken by OpenAI's text-to-speech, made once and cached on
the robot. Without one, or until a phrase is ready, pre-recorded phrases (no name) play instead.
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

SOUNDS = Path(__file__).parent / "sounds"  # <lang>/<cue>_<n>.wav, recorded with macOS `say`
DAEMON_URL = "http://localhost:8000/api/media/play_sound"
TTS_URL = "https://api.openai.com/v1/audio/speech"
TTS_MODEL = "gpt-4o-mini-tts"
TTS_VOICE = "coral"
TTS_TONE = (
    "Speak {language}. "
    "You are playing with a cat: warm, playful, excited, a bit high-pitched, like an owner cheering "
    "their cat on. Short, lively and loud."
)
LOUD_RMS = 0.25  # phrases are made this loud (the speaker is already at 100%; TTS comes out quiet)

# {name} phrases are used only when the cat's name is set. Words fit a cat of either sex.
PHRASES: dict[str, dict[str, list[str]]] = {
    "uk": {
        "seen": ["О, кицю бачу!", "Привіт, кицю!", "Хто це прийшов?", "{name}, привіт!", "{name}, я тебе бачу!"],
        "start": ["Кицю, дивись!", "Кіс-кіс-кіс!", "Ой, що це там?", "Глянь, що тут!", "{name}, дивись!",
                  "{name}, ходи гратися!"],
        "chase": ["Лови!", "Ну ж бо, лови!", "Швидше!", "Хапай!", "Біжи, біжи!", "Ось вона, лови!",
                  "{name}, лови!", "{name}, хапай!"],
        "near": ["Майже!", "Браво!", "Ай, втекла!", "Ще трошки!", "Оце так стрибок!", "{name}, майже!",
                 "{name}, браво!"],
        "shape": ["Дивись, дивись!", "Ого, що робить!", "Дивись, кружляє!", "Слідкуй!", "{name}, дивись!"],
        "lost": ["Кіс-кіс, де ти?", "Кицю, повертайся!", "Ти куди?", "Іди сюди, тут цікаво!", "{name}, де ти?",
                 "{name}, кіс-кіс-кіс!"],
    },
    "en": {
        "seen": ["Oh, I see a kitty!", "Hi, kitty!", "Look who's here!", "Hi, {name}!", "{name}, I see you!"],
        "start": ["Kitty, look!", "Here, kitty kitty!", "Ooh, what's that?", "Look what's here!", "{name}, look!",
                  "{name}, let's play!"],
        "chase": ["Get it!", "Come on, catch it!", "Faster!", "Grab it!", "Run, run!", "There it is, get it!",
                  "{name}, get it!", "{name}, grab it!"],
        "near": ["Almost!", "Bravo!", "Oops, it got away!", "So close!", "What a jump!", "{name}, almost!",
                 "Good job, {name}!"],
        "shape": ["Look, look!", "Wow, look at that!", "Look, it's spinning!", "Watch it!", "{name}, watch!"],
        "lost": ["Kitty, where are you?", "Come back, kitty!", "Where did you go?", "Come here, it's fun!",
                 "{name}, where are you?", "{name}, here kitty kitty!"],
    },
}


CUES = ("seen", "start", "chase", "near", "shape", "lost")


def builtin_table(language: str) -> str:
    """Which built-in phrase set fits ``language`` (anything else gets English, to rewrite in settings)."""
    low = language.strip().lower()
    return "uk" if low.startswith(("uk", "укр")) else "en"


def default_phrases(language: str) -> dict[str, list[str]]:
    return {cue: list(PHRASES[builtin_table(language)][cue]) for cue in CUES}


def phrases(language: str, name: str, custom: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    """Phrases per moment, the cat's name filled in; phrases with {name} are skipped while no name is set."""
    name = name.strip()
    table = default_phrases(language)
    for cue, texts in (custom or {}).items():
        texts = [t.strip() for t in texts if t.strip()]
        if cue in table and texts:
            table[cue] = texts
    return {cue: [t.replace("{name}", name) for t in texts if name or "{name}" not in t] for cue, texts in table.items()}


def make_loud(src: Path, dst: Path) -> None:
    """Raise the level and soft-limit the peaks, so short phrases carry across a room."""
    import numpy as np
    import soundfile as sf

    data, sr = sf.read(str(src), dtype="float32", always_2d=False)
    rms = float(np.sqrt(np.mean(np.square(data)))) or 1e-6
    loud = 0.98 * np.tanh(data * (LOUD_RMS / rms) / 0.98)
    tmp = dst.with_name(dst.name + ".tmp")
    sf.write(str(tmp), loud, sr, format="WAV", subtype="PCM_16")
    tmp.replace(dst)


class Voice:
    def __init__(self, key_path: Path, cache_dir: Path | None = None, rng: random.Random | None = None,
                 url: str = DAEMON_URL):
        self.key_path = key_path
        self.cache_dir = cache_dir or Path(os.path.expanduser("~/.cache/reachy_cat/voice"))
        self.rng = rng or random.Random()
        self.url = url
        self._last = 0.0
        self._making = threading.Lock()
        self._want: tuple[str, str, dict] = ("Ukrainian", "", {})
        self.tts_error: str | None = None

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
        self.prepare(*self._want)

    def status(self) -> dict:
        texts = [t for ts in phrases(*self._want).values() for t in ts]
        made = sum(self._loud(self._want[0], t).exists() for t in texts)
        return {"key_set": self.has_key, "tts_phrases": f"{made}/{len(texts)}", "tts_error": self.tts_error,
                "defaults": default_phrases(self._want[0])}

    # --- phrases -------------------------------------------------------------------------------------
    def _cached(self, lang: str, text: str) -> Path:
        style = TTS_TONE.format(language=lang.strip())
        h = hashlib.sha1(f"{TTS_MODEL}|{TTS_VOICE}|{style}|{text}".encode()).hexdigest()[:16]
        return self.cache_dir / f"{h}.wav"

    def _loud(self, lang: str, text: str) -> Path:
        return self._cached(lang, text).with_suffix(".loud.wav")

    def _recorded_loud(self, src: Path) -> Path:
        return self.cache_dir / "recorded" / src.parent.name / src.name

    def prepare(self, lang: str, name: str, custom: dict[str, list[str]] | None = None) -> None:
        """Get the phrases for this language and name ready (loud copies; OpenAI TTS with a key), in the background."""
        self._want = (lang, name, dict(custom or {}))
        threading.Thread(target=self._make_all, args=self._want, daemon=True, name="voice-prepare").start()

    def _make_all(self, lang: str, name: str, custom: dict[str, list[str]] | None = None) -> None:
        with self._making:
            try:
                for src in sorted((SOUNDS / builtin_table(lang)).glob("*.wav")):
                    dst = self._recorded_loud(src)
                    if not dst.exists():
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        make_loud(src, dst)
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                for texts in phrases(lang, name, custom).values():
                    for text in texts:
                        raw, loud = self._cached(lang, text), self._loud(lang, text)
                        if loud.exists():
                            continue
                        if not raw.exists():
                            key = self._key()
                            if key is None:
                                continue
                            r = requests.post(
                                TTS_URL,
                                headers={"Authorization": f"Bearer {key}"},
                                json={"model": TTS_MODEL, "voice": TTS_VOICE, "input": text,
                                      "instructions": TTS_TONE.format(language=lang.strip()), "response_format": "wav"},
                                timeout=30,
                            )
                            if r.status_code != 200:
                                self.tts_error = f"OpenAI TTS {r.status_code}: {r.text[:200]}"
                                log.warning("%s", self.tts_error)
                                return
                            tmp = raw.with_name(raw.name + ".tmp")
                            tmp.write_bytes(r.content)
                            tmp.replace(raw)
                        make_loud(raw, loud)
                self.tts_error = None
                log.info("Voice phrases ready (%s%s)", lang, ", OpenAI TTS" if self.has_key else "")
            except Exception as e:
                self.tts_error = f"Voice preparation failed: {e}"
                log.warning("%s", self.tts_error)

    def say(self, cue: str, now: float | None = None, min_gap_s: float = 15.0, lang: str = "Ukrainian",
            name: str = "", custom: dict[str, list[str]] | None = None) -> bool:
        """Play a random phrase for ``cue`` (seen, start, chase, near, shape, lost) unless one played lately."""
        now = time.monotonic() if now is None else now
        if now - self._last < (3.0 if cue == "seen" else min_gap_s):  # always greet the cat
            return False
        if (lang, name, dict(custom or {})) != self._want:
            self.prepare(lang, name, custom)
        made = [self._loud(lang, t) for t in phrases(lang, name, custom).get(cue, [])] if self.has_key else []
        files = [p for p in made if p.exists()]
        if not files:  # recorded fallback (built-in phrases, no name)
            files = [self._recorded_loud(f) if self._recorded_loud(f).exists() else f
                     for f in sorted((SOUNDS / builtin_table(lang)).glob(f"{cue}_*.wav"))]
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
