from __future__ import annotations

import os
from typing import Any

import aiohttp


def get_api_base_url() -> str:
    return os.getenv("API_BASE_URL", "https://scoreboard-khn8.onrender.com").strip().rstrip("/")


def get_board_id() -> str:
    return os.getenv("BOARD_ID", "main").strip() or "main"


async def _request_json(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    url = f"{get_api_base_url()}{path}"
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.request(method, url, json=payload) as resp:
            text = await resp.text()
            if resp.status >= 400:
                raise RuntimeError(f"API {resp.status}: {text}")
            return await resp.json()


async def get_state(board_id: str | None = None) -> dict[str, Any]:
    bid = (board_id or get_board_id()).strip()
    return await _request_json("GET", f"/api/boards/{bid}")


async def set_score(
    *,
    board_id: str | None = None,
    left: int | None = None,
    right: int | None = None,
    left_delta: int = 0,
    right_delta: int = 0,
    switch_mode: bool = True,
) -> dict[str, Any]:
    bid = (board_id or get_board_id()).strip()
    body: dict[str, Any] = {
        "left": left,
        "right": right,
        "left_delta": left_delta,
        "right_delta": right_delta,
        "switch_mode": switch_mode,
    }
    return await _request_json("POST", f"/api/boards/{bid}/score", body)


async def control_timer(
    *,
    board_id: str | None = None,
    seconds: int | None = None,
    running: bool | None = None,
    direction: str | None = None,
    on_finish: str | None = None,
    switch_mode: bool = True,
) -> dict[str, Any]:
    bid = (board_id or get_board_id()).strip()
    body: dict[str, Any] = {"switch_mode": switch_mode}
    if seconds is not None:
        body["seconds"] = seconds
    if running is not None:
        body["running"] = running
    if direction is not None:
        body["direction"] = direction
    if on_finish is not None:
        body["on_finish"] = on_finish
    return await _request_json("POST", f"/api/boards/{bid}/timer", body)


async def update_settings(
    *,
    board_id: str | None = None,
    mode: str = "score",
    brightness: int | None = None,
    colors: dict[str, str] | None = None,
    direction: str | None = None,
    on_finish: str | None = None,
    color_stages: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    bid = (board_id or get_board_id()).strip()
    body: dict[str, Any] = {"mode": mode}
    if brightness is not None:
        body["brightness"] = brightness
    if colors is not None:
        body["colors"] = colors
    if direction is not None:
        body["direction"] = direction
    if on_finish is not None:
        body["on_finish"] = on_finish
    if color_stages is not None:
        body["color_stages"] = color_stages
    return await _request_json("POST", f"/api/boards/{bid}/settings", body)
