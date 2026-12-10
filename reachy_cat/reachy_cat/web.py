"""HTTP API for the phone UI, mounted on the app's settings server (FastAPI)."""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field, ValidationError

from .config import MAX_LASER_DUTY, Settings, Store

if TYPE_CHECKING:
    from fastapi import FastAPI

    from .calibration import AimMonitor, ProcedureRunner
    from .game import Game
    from .laser import Laser
    from .perception import Perception
    from .voice import Voice


class ApiKey(BaseModel):
    key: str = Field(max_length=500)  # '' removes it


class PhrasePrompt(BaseModel):
    prompt: str = Field("", max_length=500)


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=300)


class Tap(BaseModel):
    x: float = Field(ge=0, le=1)  # position on the live picture, 0..1 from the left
    y: float = Field(ge=0, le=1)  # 0..1 from the top


def register_routes(
    app: "FastAPI",
    store: Store,
    game: "Game",
    perception: "Perception",
    runner: "ProcedureRunner",
    monitor: "AimMonitor",
    laser_ref: dict[str, "Laser"],
    stop_event: threading.Event,
    voice: "Voice | None" = None,
) -> None:
    from fastapi import HTTPException
    import cv2
    from fastapi.responses import Response, StreamingResponse

    def calibration_status() -> dict[str, Any] | None:
        c = store.calibration
        if c is None:
            return None
        return {
            "when": c.when,
            "rms_cm": c.rms_cm,
            "spots": c.spots,
            "laser_mount": c.laser_mount,
            "current": store.calibration_is_current(),
        }

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        laser = laser_ref["laser"]
        return {
            **asdict(game.status),
            "laser": laser.name,
            "camera_ok": perception.camera_ok,
            "simulated_camera": perception.simulated_camera,
            "fps": round(perception.fps, 1),
            "perf": {
                "timings_ms": {k: round(v, 1) for k, v in perception.timings.items()},
                "model": perception.model_name,
                "cat_detection": perception.visibility(),
                "recorded": perception.recorded(),
            },
            "detector_error": perception.detector_error,
            "procedure": runner.status(),
            "calibration": calibration_status(),
            "aim_check": monitor.status(),
            "settings": store.settings.model_dump(),
            "limits": {"max_laser_duty": MAX_LASER_DUTY},
            "voice": voice.status() if voice is not None else None,
        }

    @app.post("/api/voice/key")
    def set_voice_key(body: ApiKey) -> dict[str, Any]:
        if voice is None:
            raise HTTPException(503, "voice unavailable")
        voice.set_key(body.key)
        return voice.status()  # never echoes the key

    @app.get("/api/settings/schema")
    def settings_schema() -> dict[str, Any]:
        return Settings.model_json_schema()

    @app.post("/api/voice/generate")
    def generate_phrases(body: PhrasePrompt) -> dict[str, Any]:
        """Write new phrases from the owner's description, save them (and the description), voice them."""
        if voice is None:
            raise HTTPException(503, "voice unavailable")
        try:
            new = voice.generate_phrases(store.settings.voice_language, body.prompt)
        except Exception as e:
            raise HTTPException(400, str(e)) from e
        store.update_settings({"voice_phrases": new, "voice_prompt": body.prompt})
        _prepare_voice()
        return {"voice_phrases": new}

    @app.post("/api/talk/say")
    def talk_say(body: Message) -> dict[str, str]:
        """The robot says the owner's typed words in the natural voice."""
        if voice is None:
            raise HTTPException(503, "voice unavailable")
        try:
            voice.speak(body.text, store.settings.voice_language, store.settings.voice_volume)
        except (RuntimeError, ValueError) as e:
            raise HTTPException(400, str(e)) from e
        return {"status": "ok"}

    @app.post("/api/talk/sound/{kind}")
    def talk_sound(kind: str) -> dict[str, str]:
        if voice is None:
            raise HTTPException(503, "voice unavailable")
        try:
            voice.play_sound(kind, store.settings.voice_volume)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        return {"status": "ok"}

    def _prepare_voice() -> None:
        if voice is not None:
            voice.prepare(store.settings.voice_language, store.settings.cat_name, store.settings.voice_phrases)

    @app.post("/api/settings")
    def update_settings(changes: dict[str, Any]) -> dict[str, Any]:
        try:
            new = store.update_settings(changes).model_dump()
            _prepare_voice()
            return new
        except ValidationError as e:
            raise HTTPException(status_code=422, detail=e.errors(include_url=False)) from e

    @app.post("/api/game/start")
    def start() -> dict[str, str]:
        if runner.active:
            raise HTTPException(status_code=409, detail="Laser setup is running; stop it first.")
        game.request_start(time.monotonic())
        return {"ok": "start requested"}

    @app.post("/api/game/stop")
    def stop() -> dict[str, str]:
        game.request_stop()
        return {"ok": "stop requested"}

    def need_picture() -> None:
        if perception.latest_frame() is None:
            raise HTTPException(status_code=409, detail="No camera picture: laser setup needs the camera.")

    @app.post("/api/laser/mount")
    def mount() -> dict[str, str]:
        need_picture()
        game.request_stop()
        runner.request("mount")
        return {"ok": "mounting helper started"}

    @app.post("/api/laser/calibrate")
    def calibrate() -> dict[str, str]:
        need_picture()
        game.request_stop()
        runner.request("calibrate")
        return {"ok": "calibration started"}

    @app.post("/api/laser/aim")
    def aim(tap: Tap) -> dict[str, Any]:
        need_picture()
        target = perception.tap_to_floor(tap.x, tap.y)
        if target is None:
            raise HTTPException(status_code=422, detail="That's not on the floor: tap the floor in the picture.")
        game.request_stop()
        runner.request("aim", target_xy=target)
        return {"ok": "aiming", "target_m": [round(float(v), 3) for v in target]}

    @app.post("/api/laser/stop")
    def laser_stop() -> dict[str, str]:
        runner.stop()
        return {"ok": "stopped"}

    @app.get("/api/camera.jpg")
    def camera_picture() -> Response:
        """The latest camera picture as it is (full size, no drawing)."""
        frame = perception.latest_frame()
        if frame is None:
            raise HTTPException(503, "no camera picture")
        ok, buf = cv2.imencode(".jpg", frame.image, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            raise HTTPException(500, "encoding failed")
        return Response(buf.tobytes(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/stream.mjpg")
    async def stream() -> StreamingResponse:
        async def frames():  # type: ignore[no-untyped-def]
            last = None
            while not stop_event.is_set():
                jpeg = perception.preview_jpeg()
                if jpeg is not None and jpeg is not last:
                    last = jpeg
                    yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"
                await asyncio.sleep(0.1)

        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame")
