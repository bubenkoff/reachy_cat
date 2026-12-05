"""HTTP API for the phone UI, mounted on the app's settings server (FastAPI)."""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from .config import MAX_LASER_DUTY, Settings, Store

if TYPE_CHECKING:
    from fastapi import FastAPI

    from .game import Game
    from .laser import Laser
    from .perception import Perception


def register_routes(
    app: "FastAPI",
    store: Store,
    game: "Game",
    perception: "Perception",
    laser_ref: dict[str, "Laser"],
    stop_event: threading.Event,
) -> None:
    from fastapi import HTTPException
    from fastapi.responses import StreamingResponse

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        laser = laser_ref["laser"]
        return {
            **asdict(game.status),
            "laser": laser.name,
            "camera_ok": perception.camera_ok,
            "fps": round(perception.fps, 1),
            "detector_error": perception.detector_error,
            "settings": store.settings.model_dump(),
            "limits": {"max_laser_duty": MAX_LASER_DUTY},
        }

    @app.get("/api/settings/schema")
    def settings_schema() -> dict[str, Any]:
        return Settings.model_json_schema()

    @app.post("/api/settings")
    def update_settings(changes: dict[str, Any]) -> dict[str, Any]:
        try:
            return store.update_settings(changes).model_dump()
        except ValidationError as e:
            raise HTTPException(status_code=422, detail=e.errors(include_url=False)) from e

    @app.post("/api/game/start")
    def start() -> dict[str, str]:
        game.request_start(time.monotonic())
        return {"ok": "start requested"}

    @app.post("/api/game/stop")
    def stop() -> dict[str, str]:
        game.request_stop()
        return {"ok": "stop requested"}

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
