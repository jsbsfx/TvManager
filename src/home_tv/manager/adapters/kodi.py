"""Адаптер Kodi: JSON-RPC по TCP 127.0.0.1:9090.

Порт открыт Kodi при «Разрешить управление программами на этой системе»
(services.esenabled, по умолчанию включено) и слушает только localhost; веб-сервер
не нужен. Пауза явная: Player.PlayPause с play=false (не toggle), только для
плееров со скоростью ≠ 0 — остановленное видео не запустится.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

from .base import BaseAdapter

if TYPE_CHECKING:
    from ..lifecycle import AppRuntime

HOST, PORT = "127.0.0.1", 9090


async def rpc(method: str, params: dict | None = None, timeout: float = 3.0) -> Any:
    reader, writer = await asyncio.wait_for(asyncio.open_connection(HOST, PORT), timeout)
    try:
        req = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        writer.write(json.dumps(req).encode())
        await writer.drain()
        dec, buf = json.JSONDecoder(), ""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            chunk = await asyncio.wait_for(reader.read(65536), max(0.1, deadline - loop.time()))
            if not chunk:
                raise ConnectionError("Kodi закрыл соединение")
            buf += chunk.decode("utf-8", "replace")
            pos = 0
            while True:
                while pos < len(buf) and buf[pos].isspace():
                    pos += 1
                if pos >= len(buf):
                    buf = ""
                    break
                try:
                    obj, pos = dec.raw_decode(buf, pos)
                except ValueError:
                    buf = buf[pos:]  # неполный объект — ждём продолжения
                    break
                if obj.get("id") == 1:  # уведомления (без id) пропускаем
                    if "error" in obj:
                        raise RuntimeError(obj["error"].get("message", "ошибка JSON-RPC"))
                    return obj.get("result")
    finally:
        writer.close()


async def player_speeds() -> dict[int, int]:
    players = await rpc("Player.GetActivePlayers") or []
    speeds = {}
    for p in players:
        pid = p.get("playerid")
        if isinstance(pid, int):
            props = await rpc("Player.GetProperties", {"playerid": pid, "properties": ["speed"]}) or {}
            speeds[pid] = int(props.get("speed", 0))
    return speeds


class KodiAdapter(BaseAdapter):
    name = "kodi"

    async def pause(self, rt: "AppRuntime") -> bool:
        try:
            speeds = await player_speeds()
            for pid, speed in speeds.items():
                if speed != 0:
                    await rpc("Player.PlayPause", {"playerid": pid, "play": False})
            return all(s == 0 for s in (await player_speeds()).values())
        except (OSError, asyncio.TimeoutError, RuntimeError, ConnectionError):
            return False

    async def resume(self, rt: "AppRuntime") -> bool:
        try:
            for pid, speed in (await player_speeds()).items():
                if speed == 0:
                    await rpc("Player.PlayPause", {"playerid": pid, "play": True})
            return True
        except (OSError, asyncio.TimeoutError, RuntimeError, ConnectionError):
            return False

    async def play_pause(self, rt: "AppRuntime") -> bool:
        try:
            speeds = await player_speeds()
            for pid in speeds:
                await rpc("Player.PlayPause", {"playerid": pid, "play": "toggle"})
            return bool(speeds)
        except (OSError, asyncio.TimeoutError, RuntimeError, ConnectionError):
            return False

    async def status(self, rt: "AppRuntime") -> dict:
        try:
            speeds = await player_speeds()
        except (OSError, asyncio.TimeoutError, RuntimeError, ConnectionError):
            return {"playback": "unknown"}
        if not speeds:
            return {"playback": "Stopped"}
        return {"playback": "Playing" if any(s != 0 for s in speeds.values()) else "Paused"}
