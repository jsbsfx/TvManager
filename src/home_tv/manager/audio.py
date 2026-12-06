"""Звук через PipeWire/WirePlumber (wpctl, pw-dump)."""

from __future__ import annotations

import json
import re

from .proc import run

DEFAULT_SINK = "@DEFAULT_AUDIO_SINK@"


async def get_volume() -> dict:
    code, out = await run(["wpctl", "get-volume", DEFAULT_SINK])
    if code != 0:
        return {"available": False, "volume": 0, "muted": False}
    m = re.search(r"Volume:\s*([0-9.]+)", out)
    vol = round(float(m.group(1)) * 100) if m else 0
    return {"available": True, "volume": vol, "muted": "[MUTED]" in out}


async def change_volume(delta: int) -> dict:
    sign = "+" if delta >= 0 else "-"
    await run(["wpctl", "set-volume", "-l", "1.0", DEFAULT_SINK, f"{abs(int(delta))}%{sign}"])
    return await get_volume()


async def set_volume(value: int) -> dict:
    value = max(0, min(100, int(value)))
    await run(["wpctl", "set-volume", DEFAULT_SINK, f"{value}%"])
    return await get_volume()


async def toggle_mute() -> dict:
    await run(["wpctl", "set-mute", DEFAULT_SINK, "toggle"])
    return await get_volume()


async def stream_nodes_for_pids(pids: set[int]) -> list[int]:
    """ID узлов-потоков воспроизведения, принадлежащих процессам pids."""
    code, out = await run(["pw-dump"], timeout=5)
    if code != 0:
        return []
    try:
        objs = json.loads(out)
    except json.JSONDecodeError:
        return []
    nodes = []
    for obj in objs:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        if props.get("media.class") != "Stream/Output/Audio":
            continue
        try:
            pid = int(props.get("application.process.id", -1))
        except (TypeError, ValueError):
            continue
        if pid in pids:
            nodes.append(int(obj["id"]))
    return nodes


async def mute_streams(pids: set[int], muted: bool) -> int:
    """Глушит/включает аудиопотоки приложения. Возвращает число затронутых потоков.

    Это запасной механизм для клиентов без подтверждённой паузы: исключает
    одновременный звук двух приложений, но не останавливает видео.
    """
    nodes = await stream_nodes_for_pids(pids)
    for node in nodes:
        await run(["wpctl", "set-mute", str(node), "1" if muted else "0"])
    return len(nodes)
