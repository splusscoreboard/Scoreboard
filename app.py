from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any, Literal

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
STATE_FILE = os.getenv("STATE_FILE", "").strip()


def validate_hex(value: str) -> str:
    if not HEX_RE.match(value):
        raise ValueError("Цвет должен быть в формате #RRGGBB")
    return value.lower()


class ColorsConfig(BaseModel):
    default: str = "#00ff78"
    left: str = "#facc15"
    right: str = "#38bdf8"

    @field_validator("default", "left", "right")
    @classmethod
    def check_hex(cls, v: str) -> str:
        return validate_hex(v)


class ColorStage(BaseModel):
    remaining_pct: float = Field(..., ge=0, le=100)
    color: str

    @field_validator("color")
    @classmethod
    def check_hex(cls, v: str) -> str:
        return validate_hex(v)


class SettingsPayload(BaseModel):
    mode: Literal["score", "timer"]
    brightness: int | None = Field(default=None, ge=1, le=255)
    colors: ColorsConfig | None = None
    direction: Literal["down", "up"] | None = None
    on_finish: Literal["hold", "blink", "score"] | None = None
    color_stages: list[ColorStage] | None = None


class ScorePayload(BaseModel):
    left: int | None = Field(default=None, ge=0, le=9999)
    right: int | None = Field(default=None, ge=0, le=9999)
    left_delta: int = 0
    right_delta: int = 0
    switch_mode: bool = True


class TimerPayload(BaseModel):
    seconds: int | None = Field(default=None, ge=0, le=359999)
    running: bool | None = None
    direction: Literal["down", "up"] | None = None
    on_finish: Literal["hold", "blink", "score"] | None = None
    switch_mode: bool = True


DEFAULT_SCORE_SETTINGS: dict[str, Any] = {
    "brightness": 120,
    "colors": {
        "default": "#00ff78",
        "left": "#facc15",
        "right": "#38bdf8",
    },
}

DEFAULT_TIMER_SETTINGS: dict[str, Any] = {
    "brightness": 120,
    "direction": "down",
    "on_finish": "hold",
    "color_stages": [
        {"remaining_pct": 100, "color": "#00ff78"},
        {"remaining_pct": 44, "color": "#ff9900"},
        {"remaining_pct": 15, "color": "#ff2222"},
    ],
}


def make_default_board(board_id: str) -> dict[str, Any]:
    return {
        "board_id": board_id,
        "seq": 0,
        "active_mode": "score",
        "score": {"left": 0, "right": 0},
        "timer": {
            "seconds": 0,
            "duration_sec": 0,
            "running": False,
            "direction": "down",
            "on_finish": "hold",
            "_last_tick_mono": None,
        },
        "mode_settings": {
            "score": json.loads(json.dumps(DEFAULT_SCORE_SETTINGS)),
            "timer": json.loads(json.dumps(DEFAULT_TIMER_SETTINGS)),
        },
    }


class ConnectionManager:
    def __init__(self) -> None:
        self._rooms: dict[str, set[WebSocket]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, board_id: str, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._rooms.setdefault(board_id, set()).add(ws)

    async def disconnect(self, board_id: str, ws: WebSocket) -> None:
        async with self._lock:
            room = self._rooms.get(board_id)
            if room:
                room.discard(ws)
                if not room:
                    self._rooms.pop(board_id, None)

    async def broadcast(self, board_id: str, payload: dict[str, Any]) -> None:
        async with self._lock:
            targets = list(self._rooms.get(board_id, set()))
        if not targets:
            return
        message = json.dumps(payload, ensure_ascii=False)
        stale: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            await self.disconnect(board_id, ws)


app = FastAPI(title="Scoreboard Hub API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
manager = ConnectionManager()
boards_lock = asyncio.Lock()
boards: dict[str, dict[str, Any]] = {}


def _advance_timer_locked(board: dict[str, Any], now_mono: float) -> bool:
    """Возвращает True, если таймер изменил состояние (остановился на 0 или переключил режим)."""
    timer = board["timer"]
    last_mono = timer.get("_last_tick_mono")
    changed = False
    if timer["running"] and last_mono is not None:
        elapsed = int(now_mono - last_mono)
        if elapsed > 0:
            timer["_last_tick_mono"] = last_mono + elapsed
            if timer["direction"] == "down":
                new_sec = max(0, timer["seconds"] - elapsed)
                timer["seconds"] = new_sec
                if new_sec == 0:
                    timer["running"] = False
                    timer["_last_tick_mono"] = None
                    changed = True
                    if timer["on_finish"] == "score":
                        board["active_mode"] = "score"
            else:
                timer["seconds"] = timer["seconds"] + elapsed
    elif timer["running"] and last_mono is None:
        timer["_last_tick_mono"] = now_mono
    return changed


def _build_ws_frame(board: dict[str, Any]) -> dict[str, Any]:
    active_mode = board["active_mode"]
    timer = board["timer"]
    active_settings = board["mode_settings"][active_mode]
    return {
        "board_id": board["board_id"],
        "seq": board["seq"],
        "active_mode": active_mode,
        "score": dict(board["score"]),
        "timer": {
            "seconds": timer["seconds"],
            "duration_sec": timer["duration_sec"],
            "running": timer["running"],
            "direction": timer["direction"],
            "on_finish": timer["on_finish"],
        },
        "settings": json.loads(json.dumps(active_settings)),
    }


def _save_state_if_configured() -> None:
    if not STATE_FILE:
        return
    tmp_path = f"{STATE_FILE}.tmp"
    serializable: dict[str, Any] = {}
    for b_id, b_data in boards.items():
        copy_b = json.loads(json.dumps(b_data, default=lambda _: None))
        copy_b["timer"].pop("_last_tick_mono", None)
        serializable[b_id] = copy_b
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(serializable, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, STATE_FILE)


def _load_state_if_configured() -> None:
    if not STATE_FILE or not os.path.exists(STATE_FILE):
        return
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for b_id, b_data in raw.items():
                base = make_default_board(b_id)
                if isinstance(b_data, dict):
                    base.update({k: v for k, v in b_data.items() if k != "timer"})
                    if isinstance(b_data.get("timer"), dict):
                        base["timer"].update(b_data["timer"])
                        base["timer"]["running"] = False
                        base["timer"]["_last_tick_mono"] = None
                boards[b_id] = base
    except Exception:
        pass


@app.on_event("startup")
async def on_startup() -> None:
    async with boards_lock:
        _load_state_if_configured()


async def _get_or_create_board_locked(board_id: str) -> dict[str, Any]:
    if board_id not in boards:
        boards[board_id] = make_default_board(board_id)
    _advance_timer_locked(boards[board_id], time.monotonic())
    return boards[board_id]


@app.api_route("/cron", methods=["GET", "POST"])
async def cron_tick() -> dict[str, Any]:
    now_mono = time.monotonic()
    to_broadcast: list[tuple[str, dict[str, Any]]] = []

    async with boards_lock:
        for board_id, board in boards.items():
            if _advance_timer_locked(board, now_mono):
                board["seq"] += 1
                to_broadcast.append((board_id, _build_ws_frame(board)))
        if to_broadcast:
            _save_state_if_configured()
        board_count = len(boards)

    for board_id, frame in to_broadcast:
        await manager.broadcast(board_id, frame)

    return {
        "status": "ok",
        "boards_count": board_count,
        "updated_boards": len(to_broadcast),
    }


@app.get("/api/boards/{board_id}")
async def get_board_state(board_id: str) -> dict[str, Any]:
    async with boards_lock:
        board = await _get_or_create_board_locked(board_id)
        return _build_ws_frame(board)


@app.post("/api/boards/{board_id}/settings")
async def update_mode_settings(board_id: str, payload: SettingsPayload) -> dict[str, Any]:
    async with boards_lock:
        board = await _get_or_create_board_locked(board_id)
        target = board["mode_settings"][payload.mode]

        if payload.brightness is not None:
            target["brightness"] = payload.brightness
        if payload.colors is not None:
            target["colors"] = payload.colors.model_dump()

        if payload.mode == "timer":
            if payload.direction is not None:
                target["direction"] = payload.direction
                board["timer"]["direction"] = payload.direction
            if payload.on_finish is not None:
                target["on_finish"] = payload.on_finish
                board["timer"]["on_finish"] = payload.on_finish
            if payload.color_stages is not None:
                stages = [s.model_dump() for s in payload.color_stages]
                stages.sort(key=lambda item: item["remaining_pct"], reverse=True)
                target["color_stages"] = stages

        board["seq"] += 1
        _save_state_if_configured()
        frame = _build_ws_frame(board)

    await manager.broadcast(board_id, frame)
    return frame


@app.post("/api/boards/{board_id}/score")
async def update_score(board_id: str, payload: ScorePayload) -> dict[str, Any]:
    async with boards_lock:
        board = await _get_or_create_board_locked(board_id)
        score = board["score"]

        if payload.left is not None:
            score["left"] = payload.left
        elif payload.left_delta != 0:
            score["left"] = max(0, min(9999, score["left"] + payload.left_delta))

        if payload.right is not None:
            score["right"] = payload.right
        elif payload.right_delta != 0:
            score["right"] = max(0, min(9999, score["right"] + payload.right_delta))

        # Строго один активный режим: при работе со счётом всегда включаем score
        board["active_mode"] = "score"

        board["seq"] += 1
        _save_state_if_configured()
        frame = _build_ws_frame(board)

    await manager.broadcast(board_id, frame)
    return frame


@app.post("/api/boards/{board_id}/timer")
async def update_timer(board_id: str, payload: TimerPayload) -> dict[str, Any]:
    async with boards_lock:
        board = await _get_or_create_board_locked(board_id)
        timer = board["timer"]
        timer_settings = board["mode_settings"]["timer"]
        now_mono = time.monotonic()

        if payload.direction is not None:
            timer["direction"] = payload.direction
            timer_settings["direction"] = payload.direction
        elif not timer.get("direction"):
            timer["direction"] = timer_settings.get("direction", "down")

        if payload.on_finish is not None:
            timer["on_finish"] = payload.on_finish
            timer_settings["on_finish"] = payload.on_finish

        if payload.seconds is not None:
            timer["seconds"] = payload.seconds
            timer["duration_sec"] = payload.seconds

        if payload.running is not None:
            if payload.running:
                timer["running"] = True
                timer["_last_tick_mono"] = now_mono
            else:
                timer["running"] = False
                timer["_last_tick_mono"] = None
        elif timer["running"]:
            timer["_last_tick_mono"] = now_mono

        if payload.switch_mode:
            board["active_mode"] = "timer"

        board["seq"] += 1
        _save_state_if_configured()
        frame = _build_ws_frame(board)

    await manager.broadcast(board_id, frame)
    return frame


@app.websocket("/ws/boards/{board_id}")
async def board_websocket(websocket: WebSocket, board_id: str) -> None:
    await manager.connect(board_id, websocket)
    try:
        async with boards_lock:
            board = await _get_or_create_board_locked(board_id)
            initial_frame = _build_ws_frame(board)
        await websocket.send_text(json.dumps(initial_frame, ensure_ascii=False))

        while True:
            msg = await websocket.receive_text()
            if msg.strip().lower() == "ping":
                await websocket.send_text('{"type":"pong"}')
    except WebSocketDisconnect:
        pass
    finally:
        await manager.disconnect(board_id, websocket)
