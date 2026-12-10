"""User settings and daily play statistics, persisted as JSON in the user's home directory."""

from __future__ import annotations

import datetime as dt
import json
import logging
import threading
from pathlib import Path

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

log = logging.getLogger(__name__)

STATE_DIR = Path.home() / ".config" / "reachy_cat"

# Hard safety limits that no setting can exceed.
MAX_LASER_DUTY = 0.5  # fraction of time the laser is on (PWM); ~2.5 mW average for a 5 mW module (default 0.2, ~1 mW)
MIN_PITCH_DEG = 5.0  # the beam always points at least this much downward


class Settings(BaseModel):
    """Everything the phone UI can change."""

    auto_mode: bool = Field(True, description="Start games by itself when the cat shows up")
    game_minutes: float = Field(5.0, ge=0.5, le=30)
    cooldown_minutes: float = Field(10.0, ge=0, le=24 * 60)
    lure_minutes: float = Field(2.0, ge=0.5, le=30, description="Play now with no cat in view: lure it this long")
    daily_limit: bool = Field(True, description="Limit the number of automatic games a day")
    max_games_per_day: int = Field(30, ge=0, le=500)

    @model_validator(mode="before")
    @classmethod
    def _zero_games_meant_no_limit(cls, data: Any) -> Any:
        """Older settings used max_games_per_day = 0 for 'no limit'; that's the daily_limit switch now."""
        if isinstance(data, dict) and data.get("max_games_per_day") == 0:
            data = {**data, "max_games_per_day": 30, "daily_limit": False}
        return data
    nonstop: bool = Field(
        False,
        description="Non-stop play (for practising the game): plays whenever the cat is in view, "
        "with no time limit, no rest between games and no daily limit",
    )
    voice: bool = Field(True, description="Cheer the cat on with short spoken phrases during play")
    sounds: bool = Field(True, description="Play sounds cats like during play: bird chirps, mouse squeaks, crinkling, a bell")
    voice_gap_s: float = Field(15.0, ge=3, le=600, description="At most one phrase this often (seconds)")
    voice_volume: int = Field(100, ge=5, le=100, description="Voice loudness, percent")
    voice_prompt: str = Field(
        "", max_length=500,
        description="What the phrases should be like, for generating them (e.g. short and funny, for a lazy old cat)",
    )
    voice_language: str = Field(
        "Ukrainian", min_length=2, max_length=40,
        description="Language the robot cheers in (any language the voice can speak, e.g. Ukrainian, English, Polish)",
    )
    voice_phrases: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Your own phrases per moment (seen, start, chase, near, shape, lost); {name} = the cat's name. "
        "A moment left out uses the built-in phrases for the language",
    )
    cat_name: str = Field("", max_length=40, description="The cat's name, as you call it (used in the voice)")
    quiet_hours: bool = Field(True, description="No automatic games (or self-recalibration) during quiet hours")
    quiet_start: str = Field("23:00", pattern=r"^\d{2}:\d{2}$", description="No automatic games from...")
    quiet_end: str = Field("08:00", pattern=r"^\d{2}:\d{2}$", description="...until")

    robot_height_m: float = Field(
        0.177, ge=0.05, le=2.0,
        description="Height of the head's center above the floor: 0.177 m when the robot stands on the floor; "
        "add the table height if it stands on a table",
    )
    min_pitch_deg: float = Field(10.0, ge=MIN_PITCH_DEG, le=40, description="Beam points at least this far down")
    max_range_m: float = Field(1.8, ge=0.3, le=5.0, description="Farthest dot distance from the robot")
    max_yaw_deg: float = Field(60.0, ge=10, le=150, description="How far left/right the dot may go")

    laser_duty: float = Field(0.2, gt=0, le=MAX_LASER_DUTY, description="Laser brightness (PWM duty, capped)")
    laser_port: str = Field("auto", description="'auto', 'virtual' or a serial port path")
    laser_mount: Literal["left", "right", "top"] = Field(
        "left", description="Where the laser is on the head: the robot's left side, right side, or on top (mounting.md)"
    )
    # Manual fine-tuning on top of the calibration (normally 0; calibration resets them).
    laser_yaw_offset_deg: float = Field(0.0, ge=-10, le=10, description="Nudge the dot left (+) / right (-)")
    laser_pitch_offset_deg: float = Field(0.0, ge=-10, le=10, description="Nudge the dot farther (+) / closer (-)")
    auto_recalibrate: bool = Field(True, description="Recalibrate by itself when the live check sees the aim drift")

    cat_radius_m: float = Field(0.25, ge=0.1, le=0.6, description="Keep-out radius around the cat")
    cat_height_m: float = Field(0.40, ge=0.1, le=1.0, description="Cat height for beam clearance")
    dot_near_m: float = Field(0.35, ge=0.2, le=2.0, description="Closest the dot plays to the cat")
    dot_far_m: float = Field(1.0, ge=0.3, le=3.0, description="Farthest the dot plays from the cat")

    record_frames: bool = Field(False, description="Save camera pictures on the robot to tune the cat detector (never with people in view)")
    fake_cat: bool = Field(False, description="Testing: a simulated cat instead of the camera")

    @property
    def floor_z(self) -> float:
        return -self.robot_height_m


class Calibration(BaseModel):
    """The measured laser beam, in the head frame (see aiming.py)."""

    origin: list[float]
    direction: list[float]
    rms_cm: float
    spots: int
    robot_height_m: float  # the head height it was measured with
    laser_mount: str
    when: str  # ISO time


class PlayLog(BaseModel):
    """What happened today, for the daily limit and cooldown."""

    day: str = ""
    games_today: int = 0
    last_game_end: float = 0.0  # unix time


class Store:
    """Thread-safe holder for settings and play log, saved to disk on every change."""

    def __init__(self, directory: Path | str = STATE_DIR):
        self._dir = Path(directory)
        self._lock = threading.Lock()
        self.settings = self._load(self._dir / "settings.json", Settings)
        self.play_log = self._load(self._dir / "play_log.json", PlayLog)
        self.calibration: Calibration | None = None
        try:
            self.calibration = Calibration.model_validate_json((self._dir / "calibration.json").read_text())
        except FileNotFoundError:
            pass
        except (ValidationError, OSError) as e:
            log.warning("Ignoring unreadable calibration: %s", e)

    @staticmethod
    def _load(path: Path, model: type[BaseModel]):  # type: ignore[no-untyped-def]
        try:
            return model.model_validate_json(path.read_text())
        except FileNotFoundError:
            return model()
        except (ValidationError, json.JSONDecodeError, OSError) as e:
            log.warning("Ignoring unreadable %s: %s", path, e)
            return model()

    def _save(self, name: str, obj: BaseModel) -> None:
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            (self._dir / name).write_text(obj.model_dump_json(indent=2))
        except OSError as e:
            log.warning("Could not save %s: %s", name, e)

    def update_settings(self, changes: dict) -> Settings:
        """Apply a partial update; raises ValidationError on bad values."""
        with self._lock:
            merged = self.settings.model_dump() | changes
            self.settings = Settings.model_validate(merged)
            self._save("settings.json", self.settings)
            return self.settings

    def save_calibration(self, calibration: Calibration) -> None:
        with self._lock:
            self.calibration = calibration
            self._save("calibration.json", calibration)
            # The calibration replaces any manual nudges.
            self.settings = self.settings.model_copy(update={"laser_yaw_offset_deg": 0.0, "laser_pitch_offset_deg": 0.0})
            self._save("settings.json", self.settings)

    def calibration_is_current(self) -> bool:
        c = self.calibration
        return (
            c is not None
            and c.laser_mount == self.settings.laser_mount
            and abs(c.robot_height_m - self.settings.robot_height_m) < 0.01
        )

    def _rollover(self, today: str) -> None:
        if self.play_log.day != today:
            self.play_log = PlayLog(day=today, games_today=0, last_game_end=self.play_log.last_game_end)

    def games_today(self, now: dt.datetime) -> int:
        with self._lock:
            self._rollover(now.date().isoformat())
            return self.play_log.games_today

    def record_game(self, now: dt.datetime) -> None:
        with self._lock:
            self._rollover(now.date().isoformat())
            self.play_log.games_today += 1
            self.play_log.last_game_end = now.timestamp()
            self._save("play_log.json", self.play_log)


def in_quiet_hours(now: dt.datetime, start: str, end: str) -> bool:
    """True if ``now`` falls in [start, end), which may wrap past midnight."""
    s = dt.time.fromisoformat(start)
    e = dt.time.fromisoformat(end)
    t = now.time()
    if s == e:
        return False
    if s < e:
        return s <= t < e
    return t >= s or t < e
