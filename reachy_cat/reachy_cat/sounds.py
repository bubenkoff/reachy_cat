"""Sounds that catch a cat's ear, synthesised (no recordings): bird chirps and trills, mouse squeaks,
crinkling, a small bell, and "pss-pss". Cats hear well up to ~60 kHz and react most to high, short,
prey-like sounds; a small speaker manages up to ~8-10 kHz, so these sit at 2-9 kHz.
"""

from __future__ import annotations

import random
import wave
from pathlib import Path

import numpy as np

SR = 44100
KINDS = ("chirp", "trill", "squeak", "rustle", "bell", "pspsps")
# Which sounds fit each moment of the game.
CUE_SOUNDS: dict[str, tuple[str, ...]] = {
    "seen": ("pspsps", "chirp"),
    "start": ("bell", "chirp", "trill"),
    "chase": ("squeak", "rustle", "chirp"),
    "near": ("squeak", "trill"),
    "shape": ("rustle", "bell"),
    "lost": ("pspsps", "bell", "chirp"),
}
VARIANTS = 3  # different takes of each sound, so it doesn't get stale


def _t(seconds: float) -> np.ndarray:
    return np.arange(int(seconds * SR)) / SR


def _env(n: int, attack: float = 0.005, release: float = 0.02) -> np.ndarray:
    e = np.ones(n)
    a, r = max(1, int(attack * SR)), max(1, int(release * SR))
    e[:a] = np.linspace(0, 1, a)
    e[-r:] *= np.linspace(1, 0, r)
    return e


def _band(noise: np.ndarray, lo: float, hi: float) -> np.ndarray:
    spec = np.fft.rfft(noise)
    f = np.fft.rfftfreq(len(noise), 1 / SR)
    spec[(f < lo) | (f > hi)] = 0
    return np.fft.irfft(spec, len(noise))


def _sweep(f0: float, f1: float, seconds: float, shape: float = 1.0) -> np.ndarray:
    t = _t(seconds)
    f = f0 + (f1 - f0) * (t / seconds) ** shape
    return np.sin(2 * np.pi * np.cumsum(f) / SR)


def _gap(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SR))


def chirp(rng: random.Random) -> np.ndarray:
    """A small bird: a few quick rising whistles."""
    parts = []
    for _ in range(rng.randint(3, 5)):
        d = rng.uniform(0.04, 0.07)
        s = _sweep(rng.uniform(2300, 3200), rng.uniform(4800, 6500), d, shape=rng.uniform(0.6, 1.6))
        parts += [s * _env(len(s), 0.004, 0.015), _gap(rng.uniform(0.03, 0.07))]
    return np.concatenate(parts)


def trill(rng: random.Random) -> np.ndarray:
    """A warbling bird trill."""
    d = rng.uniform(0.35, 0.6)
    t = _t(d)
    f = rng.uniform(3500, 4500) + rng.uniform(500, 900) * np.sin(2 * np.pi * rng.uniform(18, 30) * t)
    s = np.sin(2 * np.pi * np.cumsum(f) / SR)
    am = 0.6 + 0.4 * np.sin(2 * np.pi * rng.uniform(18, 30) * t)
    return s * am * _env(len(s), 0.02, 0.08)


def squeak(rng: random.Random) -> np.ndarray:
    """A mouse: short high squeaks that bend down."""
    parts = []
    for _ in range(rng.randint(2, 3)):
        d = rng.uniform(0.06, 0.1)
        f0 = rng.uniform(6500, 8500)
        s = _sweep(f0, f0 * rng.uniform(0.75, 0.9), d, shape=0.7)
        s = s + 0.3 * _sweep(f0 / 2, f0 * 0.42, d, shape=0.7)
        parts += [s * _env(len(s), 0.003, 0.02), _gap(rng.uniform(0.05, 0.12))]
    return np.concatenate(parts)


def rustle(rng: random.Random, np_rng: np.random.Generator | None = None) -> np.ndarray:
    """Crinkling paper / leaves: bursts of high noise."""
    gen = np_rng or np.random.default_rng(rng.randrange(1 << 30))
    d = rng.uniform(0.5, 0.8)
    n = int(d * SR)
    noise = _band(gen.standard_normal(n), 2000, 9000)
    env = np.zeros(n)
    for _ in range(rng.randint(8, 16)):
        start, length = rng.randrange(0, n - 2000), rng.randint(600, 3500)
        env[start:start + length] += np.exp(-np.linspace(0, 5, len(env[start:start + length])))
    return noise * np.clip(env, 0, 1.2) * _env(n)


def bell(rng: random.Random) -> np.ndarray:
    """A small jingle bell, like on a cat toy: a few bright, quickly fading tings."""
    d = 0.9
    out = np.zeros(int(d * SR))
    for _ in range(rng.randint(3, 5)):
        f = rng.uniform(2200, 3200)
        start = rng.randrange(0, int(0.35 * SR))
        t = _t(d - start / SR)
        ting = sum(a * np.sin(2 * np.pi * f * k * t) * np.exp(-t * dk)
                   for k, a, dk in ((1, 1.0, 9), (2.76, 0.5, 14), (5.4, 0.25, 20), (8.9, 0.12, 28)))
        out[start:start + len(ting)] += ting[: len(out) - start]
    return out * _env(len(out), 0.001, 0.05)


def pspsps(rng: random.Random) -> np.ndarray:
    """'Pss-pss-pss': the sound people make to call a cat."""
    gen = np.random.default_rng(rng.randrange(1 << 30))
    parts = []
    for _ in range(rng.randint(3, 4)):
        d = rng.uniform(0.1, 0.16)
        n = int(d * SR)
        hiss = _band(gen.standard_normal(n), 3500, 10000)
        p = _band(gen.standard_normal(int(0.012 * SR)), 300, 3000) * 0.8  # the 'p'
        parts += [p, hiss * _env(n, 0.01, 0.04), _gap(rng.uniform(0.05, 0.09))]
    return np.concatenate(parts)


MAKERS = {"chirp": chirp, "trill": trill, "squeak": squeak, "rustle": rustle, "bell": bell, "pspsps": pspsps}


def write_wav(path: Path, data: np.ndarray, peak: float = 0.95) -> None:
    data = data / (np.max(np.abs(data)) or 1.0) * peak
    pcm = (np.clip(data, -1, 1) * 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    tmp.replace(path)


def make_all(folder: Path) -> dict[str, list[Path]]:
    """Write every sound (a few variants each) into ``folder`` once; return {kind: [files]}."""
    out: dict[str, list[Path]] = {}
    for kind in KINDS:
        for v in range(VARIANTS):
            path = folder / f"{kind}_{v}.wav"
            if not path.exists():
                write_wav(path, MAKERS[kind](random.Random(f"{kind}-{v}")))
            out.setdefault(kind, []).append(path)
    return out
