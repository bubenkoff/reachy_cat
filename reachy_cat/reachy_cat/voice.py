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

from . import sounds as cat_sounds

log = logging.getLogger(__name__)

SOUNDS = Path(__file__).parent / "sounds"  # <lang>/<cue>_<n>.wav, recorded with macOS `say`
DAEMON_URL = "http://localhost:8000/api/media/play_sound"
TTS_URL = "https://api.openai.com/v1/audio/speech"
CHAT_URL = "https://api.openai.com/v1/chat/completions"
CHAT_MODEL = "gpt-4o-mini"
CUE_MEANING = {
    "seen": "the robot has just noticed the cat walking in",
    "start": "a laser-dot game is starting",
    "chase": "the dot dashes off and the cat should chase it",
    "near": "the cat almost caught the dot",
    "shape": "the dot is drawing a figure (eight, square, circle) on the floor",
    "lost": "the cat wandered off and should come back",
}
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
        self._sound_files: dict[str, list[Path]] = {}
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
                if not self._sound_files:
                    self._sound_files = cat_sounds.make_all(self.cache_dir / "sounds")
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
                            if not self.has_key:
                                continue
                            try:
                                self._tts(lang, text, raw)
                            except RuntimeError as e:
                                self.tts_error = str(e)
                                log.warning("%s", self.tts_error)
                                return
                        make_loud(raw, loud)
                self.tts_error = None
                log.info("Voice phrases ready (%s%s)", lang, ", OpenAI TTS" if self.has_key else "")
            except Exception as e:
                self.tts_error = f"Voice preparation failed: {e}"
                log.warning("%s", self.tts_error)

    def generate_phrases(self, language: str, prompt: str, per_cue: int = 6) -> dict[str, list[str]]:
        """New phrases for every moment, written by an OpenAI model from the owner's description."""
        import json

        key = self._key()
        if key is None:
            raise RuntimeError("Save an OpenAI key first")
        moments = "\n".join(f"- {cue}: {meaning}" for cue, meaning in CUE_MEANING.items())
        ask = (
            f"Write short spoken phrases (1-5 words) a robot says to a cat while playing with a laser dot, in "
            f"{language}. Write {per_cue} per moment. Use {{name}} where the cat's name fits, in about a third of "
            "them, in the form you would call the cat. Words must suit a cat of either sex.\n"
            f"Moments:\n{moments}\n"
            f"Owner's wishes: {prompt.strip() or 'warm, playful, encouraging'}\n"
            'Answer as JSON: {"seen": [...], "start": [...], "chase": [...], "near": [...], "shape": [...], "lost": [...]}'
        )
        r = requests.post(
            CHAT_URL,
            headers={"Authorization": f"Bearer {key}"},
            json={"model": CHAT_MODEL, "messages": [{"role": "user", "content": ask}],
                  "response_format": {"type": "json_object"}, "temperature": 0.9},
            timeout=60,
        )
        if r.status_code != 200:
            raise RuntimeError(f"OpenAI {r.status_code}: {r.text[:200]}")
        data = json.loads(r.json()["choices"][0]["message"]["content"])
        out = {cue: [str(t).strip()[:80] for t in data.get(cue, []) if str(t).strip()][:12] for cue in CUES}
        if not all(out.values()):
            raise RuntimeError("The model's answer missed some moments; try again")
        return out

    def _tts(self, lang: str, text: str, raw: Path) -> None:
        key = self._key()
        if key is None:
            raise RuntimeError("No OpenAI key: add one under Voice & sounds")
        r = requests.post(
            TTS_URL,
            headers={"Authorization": f"Bearer {key}"},
            json={"model": TTS_MODEL, "voice": TTS_VOICE, "input": text,
                  "instructions": TTS_TONE.format(language=lang.strip()), "response_format": "wav"},
            timeout=30,
        )
        if r.status_code != 200:
            raise RuntimeError(f"OpenAI TTS {r.status_code}: {r.text[:200]}")
        raw.parent.mkdir(parents=True, exist_ok=True)
        tmp = raw.with_name(raw.name + ".tmp")
        tmp.write_bytes(r.content)
        tmp.replace(raw)

    def speak(self, text: str, lang: str = "Ukrainian", volume: int = 100) -> None:
        """Say the owner's own words now (typed on the page, e.g. from away over a VPN). Needs the key."""
        text = text.strip()
        if not text:
            raise ValueError("Nothing to say")
        raw, loud = self._cached(lang, text), self._loud(lang, text)
        if not loud.exists():
            if not raw.exists():
                self._tts(lang, text, raw)
            make_loud(raw, loud)
        self._last = time.monotonic()
        threading.Thread(target=self._play, args=(loud, volume), daemon=True, name="voice").start()

    def play_sound(self, kind: str, volume: int = 100) -> None:
        """Play one of the cat sounds now (a button on the page)."""
        if kind not in cat_sounds.KINDS:
            raise ValueError(f"Unknown sound {kind!r}")
        if not self._sound_files:
            self._sound_files = cat_sounds.make_all(self.cache_dir / "sounds")
        self._last = time.monotonic()
        path = self.rng.choice(self._sound_files[kind])
        threading.Thread(target=self._play, args=(path, volume), daemon=True, name="voice").start()

    def say(self, cue: str, now: float | None = None, min_gap_s: float = 15.0, lang: str = "Ukrainian",
            name: str = "", custom: dict[str, list[str]] | None = None, volume: int = 100,
            use_voice: bool = True, use_sounds: bool = False) -> bool:
        """Play a random phrase for ``cue`` (seen, start, chase, near, shape, lost) unless one played lately."""
        now = time.monotonic() if now is None else now
        if now - self._last < (3.0 if cue == "seen" else min_gap_s):  # always greet the cat
            return False
        if (lang, name, dict(custom or {})) != self._want:
            self.prepare(lang, name, custom)
        sound_files = [f for kind in cat_sounds.CUE_SOUNDS.get(cue, ()) for f in self._sound_files.get(kind, [])]
        if use_sounds and sound_files and (not use_voice or self.rng.random() < 0.5):
            self._last = now
            path = self.rng.choice(sound_files)
            threading.Thread(target=self._play, args=(path, volume), daemon=True, name="voice").start()
            return True
        if not use_voice:
            return False
        made = [self._loud(lang, t) for t in phrases(lang, name, custom).get(cue, [])] if self.has_key else []
        files = [p for p in made if p.exists()]
        if not files:  # recorded fallback (built-in phrases, no name)
            files = [self._recorded_loud(f) if self._recorded_loud(f).exists() else f
                     for f in sorted((SOUNDS / builtin_table(lang)).glob(f"{cue}_*.wav"))]
        if not files:
            return False
        self._last = now
        path = self.rng.choice(files)
        threading.Thread(target=self._play, args=(path, volume), daemon=True, name="voice").start()
        return True

    def _play(self, path: Path, volume: int = 100) -> None:
        try:
            if volume < 100:  # a quieter copy (the daemon plays files as they are)
                import soundfile as sf

                data, sr = sf.read(str(path), dtype="float32")
                quiet = self.cache_dir / f"play-{threading.get_ident()}.wav"
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                sf.write(str(quiet), data * (volume / 100.0), sr, format="WAV", subtype="PCM_16")
                path = quiet
            r = requests.post(self.url, json={"file": str(path)}, timeout=3)
            if r.status_code >= 400:
                log.warning("play_sound %s: %s %s", path.name, r.status_code, r.text[:200])
        except Exception as e:
            log.warning("play_sound failed: %s", e)
