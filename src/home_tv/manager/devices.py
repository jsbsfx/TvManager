"""Аудиовыходы и Bluetooth для настроек лаунчера.

Аудиовыход — устройство PipeWire «Audio/Sink» по умолчанию (wpctl set-default): звук всех
приложений идёт туда (HDMI телевизора, Bluetooth-наушники…).

Bluetooth — BlueZ: состояние одной командой (busctl, ObjectManager), действия — bluetoothctl;
подтверждает сопряжение постоянный агент (служба home-tv-bt-agent, NoInputNoOutput): наушники и
геймпады без PIN. Подключили наушники —
звук сразу переключается на них.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re

from .proc import run

log = logging.getLogger(__name__)

MAC_RE = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")
AUDIO_ICONS = ("audio-headset", "audio-headphones", "audio-card", "audio-speakers")


# ---------- аудиовыходы ----------
def parse_outputs(dump: list) -> list[dict]:
    default_name = ""
    for o in dump:
        if o.get("type") == "PipeWire:Interface:Metadata" and (o.get("props") or {}).get("metadata.name") == "default":
            for m in o.get("metadata") or []:
                if m.get("key") == "default.audio.sink":
                    v = m.get("value")
                    default_name = (v or {}).get("name", "") if isinstance(v, dict) else ""
    outs = []
    for o in dump:
        if o.get("type") != "PipeWire:Interface:Node":
            continue
        props = (o.get("info") or {}).get("props") or {}
        if props.get("media.class") != "Audio/Sink":
            continue
        name = props.get("node.name", "")
        kind = "bluetooth" if props.get("device.api") == "bluez5" or name.startswith("bluez") else (
            "hdmi" if "hdmi" in name else "other")
        title = props.get("node.description") or props.get("node.nick") or name
        if kind == "hdmi":
            title = "Телевизор (HDMI)"
        outs.append({"id": o.get("id"), "name": name, "kind": kind, "title": title,
                     "address": props.get("api.bluez5.address", ""),
                     "default": name == default_name})
    return sorted(outs, key=lambda x: (OUTPUT_PRIORITY.get(x["kind"], 3), x["title"]))   # порядок не скачет при смене выхода


async def outputs() -> list[dict]:
    code, out = await run(["pw-dump"], timeout=5)
    if code != 0:
        return []
    try:
        return parse_outputs(json.loads(out))
    except (json.JSONDecodeError, AttributeError):
        return []


OUTPUT_PRIORITY = {"bluetooth": 0, "hdmi": 1, "other": 2}


def pick_auto(outs: list[dict]) -> dict | None:
    """Автовыбор: подключённые Bluetooth-наушники/колонка → телевизор (HDMI) → остальное."""
    if not outs:
        return None
    return min(outs, key=lambda o: (OUTPUT_PRIORITY.get(o["kind"], 3), o["title"]))


async def set_output(node_id: int) -> bool:
    if not isinstance(node_id, int) or isinstance(node_id, bool) or node_id <= 0:
        raise ValueError("id выхода — целое число")
    if node_id not in {o["id"] for o in await outputs()}:
        raise ValueError("нет такого аудиовыхода")
    code, _ = await run(["wpctl", "set-default", str(node_id)])
    return code == 0


# ---------- Bluetooth ----------
def _v(prop: dict, key: str, default=None):
    item = prop.get(key)
    return item.get("data", default) if isinstance(item, dict) else default


def parse_bluez(objects: dict) -> dict:
    """GetManagedObjects (busctl --json) → адаптер и устройства для показа."""
    adapter = {"present": False, "powered": False, "discovering": False}
    devices = []
    for path, ifaces in objects.items():
        if "org.bluez.Adapter1" in ifaces:
            a = ifaces["org.bluez.Adapter1"]
            adapter = {"present": True, "powered": bool(_v(a, "Powered", False)),
                       "discovering": bool(_v(a, "Discovering", False))}
        d = ifaces.get("org.bluez.Device1")
        if not d:
            continue
        mac = _v(d, "Address", "")
        name = _v(d, "Name") or ""
        paired, connected = bool(_v(d, "Paired", False)), bool(_v(d, "Connected", False))
        # безымянные BLE-маячки (имя = адрес) не показываем
        if not (paired or connected) and (not name or name.replace("-", ":").upper() == mac):
            continue
        devices.append({"mac": mac, "name": _v(d, "Alias") or name or mac, "icon": _v(d, "Icon") or "",
                        "paired": paired, "connected": connected, "rssi": _v(d, "RSSI")})
    devices.sort(key=lambda x: (not x["connected"], not x["paired"], -(x["rssi"] or -999)))
    return {"adapter": adapter, "devices": devices[:30]}


async def bluetooth() -> dict:
    code, out = await run(["busctl", "--system", "--json=short", "call", "org.bluez", "/",
                           "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"], timeout=5)
    if code != 0:
        return {"adapter": {"present": False, "powered": False, "discovering": False}, "devices": []}
    try:
        return parse_bluez(json.loads(out)["data"][0])
    except (json.JSONDecodeError, KeyError, IndexError, TypeError):
        return {"adapter": {"present": False, "powered": False, "discovering": False}, "devices": []}


def _mac(mac: str) -> str:
    mac = str(mac).upper()
    if not MAC_RE.match(mac):
        raise ValueError("неверный адрес Bluetooth")
    return mac


async def _btctl(*args: str, timeout: float = 15, agent: bool = False) -> str:
    argv = ["bluetoothctl"] + (["--agent", "NoInputNoOutput"] if agent else []) + ["--timeout", str(int(timeout))] + list(args)
    _, out = await run(argv, timeout=timeout + 5)
    return out


async def bt_power(on: bool) -> None:
    await _btctl("power", "on" if on else "off", timeout=5)


async def bt_scan(seconds: int = 20) -> None:
    """Поиск устройств (в фоне): bluetoothctl держит обнаружение, пока работает."""
    await _btctl("power", "on", timeout=5)
    await _btctl("scan", "on", timeout=seconds)


async def bt_connect(mac: str) -> bool:
    mac = _mac(mac)
    st = {d["mac"]: d for d in (await bluetooth())["devices"]}.get(mac, {})
    if not st.get("paired"):
        # подтверждение сопряжения — постоянный агент home-tv-bt-agent (bt-agent NoInputNoOutput)
        out = await _btctl("pair", mac, timeout=25)
        if "Pairing successful" not in out and "AlreadyExists" not in out:
            log.info("Bluetooth: спаривание %s не удалось", mac)
    await _btctl("trust", mac, timeout=5)
    out = await _btctl("connect", mac, timeout=20)
    ok = "Connection successful" in out
    log.info("Bluetooth: %s %s", mac, "подключено" if ok else "не подключилось")
    if ok:
        # наушники/колонка — звук сразу на них (выход появляется через пару секунд)
        for _ in range(10):
            outs = [o for o in await outputs() if o["address"].upper() == mac]
            if outs:
                await set_output(outs[0]["id"])
                break
            await asyncio.sleep(0.8)
    return ok


async def bt_disconnect(mac: str) -> None:
    await _btctl("disconnect", _mac(mac), timeout=10)


async def bt_forget(mac: str) -> None:
    await _btctl("remove", _mac(mac), timeout=10)
