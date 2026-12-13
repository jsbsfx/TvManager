"""Wi-Fi для настроек лаунчера.

Поиск сетей и подключение требуют root — их делает помощник bin/home-tv-wifi по заявкам
(служба home-tv-wifi.path): менеджер кладёт файл в $XDG_RUNTIME_DIR/home-tv/wifi, помощник
отвечает в /run/home-tv-wifi/state.json. Пароль — только в файле заявки (0600), не в argv
и не в логах. Текущее подключение (сеть, адрес, сигнал) менеджер узнаёт сам, без root.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path

from .proc import run

log = logging.getLogger(__name__)

STATE = Path("/run/home-tv-wifi/state.json")


def queue_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "home-tv" / "wifi"


def wired() -> str | None:
    try:
        for name in sorted(os.listdir("/sys/class/net")):
            p = f"/sys/class/net/{name}"
            if os.path.exists(p + "/device") and not os.path.isdir(p + "/wireless"):
                return name
    except OSError:
        pass
    return None


def link_up(dev: str) -> bool:
    """Интерфейс включён (флаг IFF_UP), даже если кабель не вставлен."""
    try:
        return int(Path(f"/sys/class/net/{dev}/flags").read_text(), 16) & 1 == 1
    except (OSError, ValueError):
        return True


def iface() -> str | None:
    try:
        for name in sorted(os.listdir("/sys/class/net")):
            if os.path.isdir(f"/sys/class/net/{name}/wireless"):
                return name
    except OSError:
        pass
    return None


def read_state() -> dict:
    try:
        return json.loads(STATE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def parse_link(text: str) -> dict:
    """`iw dev X link` → {"ssid", "signal"}; не подключено — пусто."""
    if not text.startswith("Connected"):
        return {}
    out: dict = {}
    m = re.search(r"^\s*SSID: (.*)$", text, re.M)
    if m:
        out["ssid"] = m.group(1)
    m = re.search(r"signal: (-?\d+)", text)
    if m:
        out["signal"] = int(m.group(1))
    m = re.search(r"tx bitrate: ([\d.]+) MBit/s", text)
    if m:
        out["bitrate"] = round(float(m.group(1)))
    return out


def eth_link(dev: str, sysfs: str = "/sys/class/net") -> dict:
    """Скорость кабеля: {"carrier", "speed" (Мбит/с или None), "duplex"} из sysfs."""
    def read(name: str) -> str:
        try:
            return Path(f"{sysfs}/{dev}/{name}").read_text().strip()
        except (OSError, ValueError):
            return ""
    carrier = read("carrier") == "1"
    try:
        speed = int(read("speed"))
    except ValueError:
        speed = 0
    return {"carrier": carrier, "speed": speed if carrier and speed > 0 else None,
            "duplex": read("duplex") if carrier else ""}


async def state() -> dict:
    dev = iface()
    st = read_state()
    if dev is None:
        return {"available": False, "networks": [], "error": "нет Wi-Fi-адаптера"}
    _, link = await run(["iw", "dev", dev, "link"], timeout=5)
    cur = parse_link(link)
    _, addr = await run(["ip", "-4", "-o", "addr", "show", "dev", dev], timeout=5)
    m = re.search(r" inet (\d+\.\d+\.\d+\.\d+)", addr)
    busy = st.get("busy") or ""
    if busy and time.time() - float(st.get("updated", 0)) > 90:
        busy = ""   # помощник не ответил — не висеть в «подключаю…»
    return {
        "available": True,
        "iface": dev,
        "connected": cur.get("ssid", ""),
        "signal": cur.get("signal"),
        "ip": m.group(1) if m else "",
        "saved": st.get("saved") or "",
        "networks": st.get("networks") or [],
        "busy": busy,
        "target": st.get("target") or "",
        "error": st.get("error") or "",
        "eth": wired() or "",
        "eth_on": link_up(wired()) if wired() else True,
        "eth_link": eth_link(wired()) if wired() else {},
        "bitrate": cur.get("bitrate"),
    }


def _request(name: str, body: bytes = b"") -> None:
    q = queue_dir()
    q.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = q.parent / f".wifi-{name}.tmp"   # вне каталога заявок: помощник видит файл целиком
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, body)
    finally:
        os.close(fd)
    os.replace(tmp, q / name)


def valid(ssid: str, psk: str) -> bool:
    if not isinstance(ssid, str) or not 1 <= len(ssid.encode("utf-8")) <= 32:
        return False
    if any(ord(c) < 32 or c == "\x7f" for c in ssid):
        return False
    if not psk:
        return True
    if re.fullmatch(r"[0-9a-fA-F]{64}", psk):
        return True
    return 8 <= len(psk) <= 63 and all(32 <= ord(c) < 127 for c in psk)


def scan() -> None:
    _request("scan")


def connect(ssid: str, psk: str) -> None:
    if not valid(ssid, psk):
        raise ValueError("пароль Wi-Fi — от 8 до 63 символов (латиница, цифры, знаки)")
    _request("connect", json.dumps({"ssid": ssid, "psk": psk}).encode("utf-8"))
    log.info("Wi-Fi: заявка на подключение к сети %r", ssid)


def ethernet(on: bool) -> None:
    _request("eth_on" if on else "eth_off")


def forget() -> None:
    _request("forget")
