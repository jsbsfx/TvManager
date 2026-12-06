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


async def stream_nodes_for_pids(pids: set[int], match: str = "") -> list[int]:
    """ID узлов-потоков воспроизведения приложения: по PID либо по regex match
    (pipewire.access.portal.app_id / application.name / binary — для Flatpak/snap)."""
    code, out = await run(["pw-dump"], timeout=5)
    if code != 0:
        return []
    try:
        objs = json.loads(out)
    except json.JSONDecodeError:
        return []
    rx = re.compile(match, re.I) if match else None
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
            pid = -1
        names = [str(props.get(k, "")) for k in ("pipewire.access.portal.app_id", "application.name",
                                                    "application.process.binary", "snap.name")]
        if pid in pids or (rx is not None and any(n and rx.search(n) for n in names)):
            nodes.append(int(obj["id"]))
    return nodes


def _streams(objs: list) -> list[dict]:
    out = []
    for obj in objs:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        info = obj.get("info") or {}
        props = info.get("props") or {}
        if props.get("media.class") != "Stream/Output/Audio":
            continue
        try:
            pid = int(props.get("application.process.id", -1))
        except (TypeError, ValueError):
            pid = -1
        names = [str(props.get(k, "")) for k in ("pipewire.access.portal.app_id", "application.name",
                                                    "application.process.binary", "snap.name")]
        out.append({"id": int(obj["id"]), "pid": pid, "names": [n for n in names if n],
                    "running": info.get("state") == "running"})
    return out


async def playing_streams() -> list[dict]:
    """Потоки воспроизведения, которые сейчас реально выводят звук (узел в состоянии running)."""
    code, out = await run(["pw-dump"], timeout=5)
    if code != 0:
        return []
    try:
        return [s for s in _streams(json.loads(out)) if s["running"]]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return []


def stream_matches(stream: dict, pids: set[int], match: str = "") -> bool:
    if stream["pid"] in pids:
        return True
    if match:
        rx = re.compile(match, re.I)
        return any(rx.search(n) for n in stream["names"])
    return False


async def mute_streams(pids: set[int], muted: bool, match: str = "") -> int:
    """Глушит/включает аудиопотоки приложения. Возвращает число затронутых потоков.

    Это запасной механизм для клиентов без подтверждённой паузы: исключает
    одновременный звук двух приложений, но не останавливает видео.
    """
    nodes = await stream_nodes_for_pids(pids, match)
    for node in nodes:
        await run(["wpctl", "set-mute", str(node), "1" if muted else "0"])
    return len(nodes)
