"""Процесс веб-пульта (служба home-tv-webremote.service).

Два сервера на одном приложении:
  http://<IP>:8088  — работает сразу, без установки сертификатов (QR ведёт сюда);
  https://<IP>:8443 — с локальным CA; после установки CA на iPhone даёт «безопасный
                       контекст» (service worker, работа как приложение без адресной строки).
Порт 8080 занят веб-сервером Kodi, поэтому по умолчанию 8088/8443.
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import struct
import subprocess
import sys
import zlib
from pathlib import Path

from ..config import Config, user_state_dir
from . import app as webapp
from . import tls

log = logging.getLogger("home_tv.webremote")


def lan_ips() -> list[str]:
    try:
        out = subprocess.run(["ip", "-j", "-4", "addr", "show", "scope", "global"],
                             capture_output=True, text=True, timeout=5, check=False).stdout
        ips = [a["local"] for i in json.loads(out or "[]") for a in i.get("addr_info", []) if a.get("local")]
    except (OSError, ValueError, subprocess.TimeoutExpired):
        ips = []
    return ips


def qr_rows(text: str) -> list[str]:
    import qrcode
    qr = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(text)
    qr.make(fit=True)
    return ["".join("1" if c else "0" for c in row) for row in qr.get_matrix()]


# ---------- PNG-иконки без внешних библиотек ----------
def _png(w: int, h: int, pixels: bytearray) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(pixels[y * w * 3:(y + 1) * w * 3]) for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def render_icon(size: int) -> bytes:
    """Градиентный фон и белое кольцо-крестовина с точкой OK (как кнопки пульта)."""
    c1, c2 = (0x1b, 0x2a, 0x55), (0x3b, 0x7b, 0xd8)
    px = bytearray(size * size * 3)
    cx = cy = size / 2
    r_out, r_in, r_dot = size * 0.33, size * 0.235, size * 0.105
    ss = 3  # сглаживание: 3×3 выборки на пиксель
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * size)
            bg = [c1[i] + (c2[i] - c1[i]) * t for i in range(3)]
            cov = 0
            for sy in range(ss):
                for sx in range(ss):
                    dx, dy = x + (sx + .5) / ss - cx, y + (sy + .5) / ss - cy
                    d = (dx * dx + dy * dy) ** .5
                    if r_in <= d <= r_out or d <= r_dot:
                        cov += 1
            a = cov / (ss * ss)
            o = (y * size + x) * 3
            for i in range(3):
                px[o + i] = int(bg[i] * (1 - a) + 255 * a)
    return _png(size, size, px)


def ensure_icons(d: Path) -> None:
    d.mkdir(parents=True, exist_ok=True)
    for size in (180, 192, 512):
        p = d / f"icon-{size}.png"
        if not p.is_file():
            p.write_bytes(render_icon(size))


async def serve() -> int:
    cfg = Config.load().get("webremote", {}) or {}
    if not cfg.get("enabled", True):
        print("веб-пульт отключён ([webremote] enabled = false)")
        return 0
    import uvicorn

    http_port = int(cfg.get("http_port", 8088))
    https_port = int(cfg.get("https_port", 8443))
    state = user_state_dir() / "webremote"
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    icons = state / "icons"
    ensure_icons(icons)

    host = socket.gethostname()
    ips = lan_ips()
    names = [host, f"{host}.local", "localhost"]
    tls_dir = state / "tls"
    cert = key = None
    if https_port:
        try:
            cert, key = tls.ensure_server(tls_dir, names, ips + ["127.0.0.1"])
        except Exception:
            log.exception("не удалось подготовить сертификат; HTTPS выключен")

    def pairing_url() -> tuple[str, list[str]]:
        cur = lan_ips() or ips
        url = f"http://{cur[0]}:{http_port}/" if cur else f"http://{host}.local:{http_port}/"
        return url, qr_rows(url)

    def allowed_hosts() -> set[str]:
        return {h.lower() for h in names + lan_ips() + ips + ["127.0.0.1"]}

    remote = webapp.Remote(cfg, state, pairing_url, allowed_hosts)
    application = webapp.create_app(remote, tls_dir if cert else None, icons)

    common = dict(log_level="warning", access_log=False, proxy_headers=False, server_header=False,
                  date_header=False, ws_max_size=webapp.MAX_WS_MSG * 2, ws_ping_interval=20,
                  ws_ping_timeout=20, limit_concurrency=64, timeout_keep_alive=30, lifespan="off")
    servers = [uvicorn.Server(uvicorn.Config(application, host="0.0.0.0", port=http_port, **common))]
    if cert:
        servers.append(uvicorn.Server(uvicorn.Config(application, host="0.0.0.0", port=https_port,
                                                     ssl_certfile=str(cert), ssl_keyfile=str(key), **common)))
    for s in servers:
        s.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    log.info("веб-пульт: http :%s%s; адреса %s", http_port, f", https :{https_port}" if cert else "", ips)

    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    import signal
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    tasks = [asyncio.create_task(remote.ipc.run()), asyncio.create_task(remote.expire_loop())]
    tasks += [asyncio.create_task(s.serve()) for s in servers]
    waiter = asyncio.create_task(stop.wait())
    done, _ = await asyncio.wait([waiter, *tasks[2:]], return_when=asyncio.FIRST_COMPLETED)
    for s in servers:
        s.should_exit = True
    await asyncio.sleep(0.5)
    for t in tasks + [waiter]:
        t.cancel()
    # если один из серверов завершился сам (порт занят и т.п.) — код ошибки для systemd
    return 0 if waiter in done else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    if args and args[0] == "icons":
        ensure_icons(user_state_dir() / "webremote" / "icons")
        return 0
    return asyncio.run(serve())


if __name__ == "__main__":
    sys.exit(main())
