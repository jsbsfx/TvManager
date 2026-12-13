"""FastAPI-приложение веб-пульта.

Доступ только из локальной сети. Без сопряжения доступны лишь статика, /ca.crt и
API сопряжения. Все изменяющие HTTP-запросы требуют совпадения Origin с Host и
заголовка X-Home-TV (CSRF); cookie сессии — HttpOnly, SameSite=Strict. WebSocket
проверяет Origin и cookie, принимает только команды из белого списка, ограничен
по размеру и частоте сообщений. Произвольных команд, файлов и секретов API не даёт.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response

from . import auth
from .ipc import ManagerClient

log = logging.getLogger("home_tv.webremote")

STATIC = Path(__file__).resolve().parent / "static"
COOKIE = "htv_session"
APK_MAX = 1024 * 1024 * 1024   # 1 ГиБ
KEYS = {"up", "down", "left", "right", "ok", "back", "menu", "home", "playpause", "rewind", "forward", "backspace"}
MAX_WS_MSG = 2048
APP_ICON_DIRS = [Path("/opt/home-tv/apps"), Path.home() / ".local/share/home-tv/apps"]


class Remote:
    """Состояние веб-пульта: подключение к менеджеру, сопряжение, устройства, клиенты WS."""

    def __init__(self, cfg: dict, state_dir: Path, url_for_pairing, allowed_hosts=None):
        self.cfg = cfg
        self.allowed_hosts = allowed_hosts or (lambda: {"127.0.0.1", "localhost"})
        self._refresh_task: asyncio.Task | None = None
        self.devices = auth.Devices(state_dir / "devices.json")
        self.pairing = auth.Pairing(ttl=float(cfg.get("pin_ttl_s", 120)), max_attempts=5)
        self.pair_limit = auth.RateLimiter(rate=1 / 10, burst=2)      # запрос PIN: раз в 10 с
        self.verify_limit = auth.RateLimiter(rate=1 / 6, burst=5)     # ввод PIN
        self.url_for_pairing = url_for_pairing
        self.clients: set[WebSocket] = set()
        self.state: dict[str, Any] = {"foreground": None, "apps": [], "audio": {}, "manager": False}
        self.ipc = ManagerClient(on_event=self.on_event, on_connect=self.refresh)

    # ---------- состояние ----------
    async def refresh(self) -> None:
        try:
            apps = (await self.ipc.call("apps.list")).get("apps", [])
            st = await self.ipc.call("status")
        except Exception:
            return
        self.state.update(
            manager=True, foreground=st.get("foreground"), audio=st.get("audio") or {},
            apps=[{k: a.get(k) for k in ("id", "name", "state", "colors")} | {"audio": bool(a.get("audio"))} | {"icon": bool(a.get("icon"))}
                  for a in apps if a.get("installed", True) and a.get("kind") != "system"])
        await self.push()

    async def on_event(self, name: str, data: dict) -> None:
        if name == "audio":
            self.state["audio"] = data
            await self.push()
        elif name in ("app.state", "apps.changed", "launcher.show"):
            self.schedule_refresh()
        elif name == "webremote.show":
            await self.show_pairing()
        elif name == "apk":
            msg = json.dumps({"type": "apk", "state": data.get("state"), "message": str(data.get("message", ""))[:200]},
                             ensure_ascii=False)
            for ws in list(self.clients):
                try:
                    await ws.send_text(msg)
                except Exception:
                    self.clients.discard(ws)

    def schedule_refresh(self) -> None:
        # события состояния приходят пачками — одно обновление на 0,4 с
        if self._refresh_task and not self._refresh_task.done():
            return

        async def later():
            await asyncio.sleep(0.4)
            await self.refresh()
        self._refresh_task = asyncio.create_task(later())

    async def expire_loop(self) -> None:
        # убрать PIN с экрана ТВ, когда срок истёк
        shown = False
        while True:
            await asyncio.sleep(1)
            if self.pairing.active:
                shown = True
            elif shown:
                shown = False
                self.pairing.cancel()
                try:
                    await self.ipc.call("pairing.hide")
                except Exception:
                    pass

    def host_ok(self, host: str | None) -> bool:
        # защита от DNS rebinding: Host — только наши адреса и имена
        if not host:
            return False
        name = host.rsplit(":", 1)[0] if not host.startswith("[") else host[1:].split("]")[0]
        return name.lower() in self.allowed_hosts()

    async def push(self) -> None:
        self.state["manager"] = self.ipc.connected
        msg = json.dumps({"type": "state", **self.state}, ensure_ascii=False)
        for ws in list(self.clients):
            try:
                await ws.send_text(msg)
            except Exception:
                self.clients.discard(ws)

    async def show_pairing(self) -> None:
        pin = self.pairing.start()
        url, qr = self.url_for_pairing()
        await self.ipc.call("pairing.show", {"pin": pin, "url": url, "qr": qr, "ttl": int(self.pairing.ttl)})

    async def icon_path(self, app_id: str) -> Path | None:
        try:
            apps = (await self.ipc.call("apps.list")).get("apps", [])
        except Exception:
            return None
        for a in apps:
            if a.get("id") == app_id and a.get("icon"):
                p = Path(a["icon"]).resolve()
                if p.suffix in (".svg", ".png") and any(d.resolve() in p.parents for d in APP_ICON_DIRS):
                    return p
        return None


def client_ip(req: Request | WebSocket) -> str:
    return req.client.host if req.client else ""


def create_app(remote: Remote, tls_dir: Path | None, icons_dir: Path) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not auth.is_local_ip(client_ip(request)):
            return Response("Доступ только из локальной сети", status_code=403)
        if not remote.host_ok(request.headers.get("host")):
            return Response("Неизвестный адрес", status_code=421)
        if request.method not in ("GET", "HEAD"):
            if not auth.origin_ok(request.headers.get("origin"), request.headers.get("host")) \
                    or request.headers.get("x-home-tv") != "1":
                return JSONResponse({"error": "csrf"}, status_code=403)
            limit = APK_MAX if request.url.path == "/api/apk" else 4096
            try:
                length = int(request.headers.get("content-length") or 0)
            except ValueError:
                return JSONResponse({"error": "bad_length"}, status_code=400)
            if length > limit:
                return JSONResponse({"error": "too_large"}, status_code=413)
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def session(request: Request | WebSocket) -> dict | None:
        return remote.devices.check(request.cookies.get(COOKIE))

    # ---------- статика ----------
    def static(name: str, media: str | None = None):
        return FileResponse(STATIC / name, media_type=media)

    @app.get("/")
    async def index():
        return static("index.html", "text/html; charset=utf-8")

    @app.get("/app.js")
    async def js():
        return static("app.js", "text/javascript; charset=utf-8")

    @app.get("/style.css")
    async def css():
        return static("style.css", "text/css; charset=utf-8")

    @app.get("/sw.js")
    async def sw():
        resp = static("sw.js", "text/javascript; charset=utf-8")
        resp.headers["Service-Worker-Allowed"] = "/"
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/manifest.webmanifest")
    async def manifest():
        return static("manifest.webmanifest", "application/manifest+json")

    @app.get("/icon-{size}.png")
    async def icon(size: int):
        p = icons_dir / f"icon-{size}.png"
        if size not in (180, 192, 512) or not p.is_file():
            return Response(status_code=404)
        return FileResponse(p, media_type="image/png")

    @app.get("/ca.crt")
    async def ca():
        if tls_dir is None or not (tls_dir / "ca.crt").is_file():
            return Response(status_code=404)
        from .tls import ca_der
        return Response(ca_der(tls_dir), media_type="application/x-x509-ca-cert",
                        headers={"Content-Disposition": 'attachment; filename="home-tv-ca.crt"'})

    @app.get("/apps/{app_id}/icon")
    async def app_icon(app_id: str, request: Request):
        if session(request) is None or len(app_id) > 48:
            return Response(status_code=401)
        p = await remote.icon_path(app_id)
        if p is None:
            return Response(status_code=404)
        return FileResponse(p, media_type="image/svg+xml" if p.suffix == ".svg" else "image/png",
                            headers={"Cache-Control": "max-age=3600"})

    # ---------- сопряжение ----------
    @app.get("/api/session")
    async def get_session(request: Request):
        dev = session(request)
        return {"paired": dev is not None, "device": dev and {"id": dev["id"], "name": dev["name"]},
                "pairing_active": remote.pairing.active, "secure": request.url.scheme == "https"}

    @app.post("/api/pair/start")
    async def pair_start(request: Request):
        if not remote.pair_limit.allow(client_ip(request)):
            return JSONResponse({"error": "Подождите несколько секунд"}, status_code=429)
        try:
            await remote.show_pairing()
        except Exception:
            return JSONResponse({"error": "ТВ недоступен"}, status_code=503)
        return {"ok": True, "ttl": int(remote.pairing.ttl)}

    @app.post("/api/pair/confirm")
    async def pair_confirm(request: Request):
        ip = client_ip(request)
        if not remote.verify_limit.allow(ip):
            return JSONResponse({"error": "Слишком много попыток, подождите"}, status_code=429)
        try:
            body = await request.json()
        except ValueError:
            return JSONResponse({"error": "bad_json"}, status_code=400)
        pin = str(body.get("pin", ""))[:12]
        name = str(body.get("name", "iPhone"))[:40]
        if not remote.pairing.verify(pin):
            return JSONResponse({"error": "Неверный или устаревший PIN"}, status_code=403)
        dev_id, token = remote.devices.add(name)
        log.info("сопряжено устройство %s (%s)", dev_id, ip)
        try:
            await remote.ipc.call("pairing.hide")
        except Exception:
            pass
        resp = JSONResponse({"ok": True, "id": dev_id})
        resp.set_cookie(COOKIE, token, max_age=400 * 86400, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https", path="/")
        return resp

    @app.get("/api/devices")
    async def devices(request: Request):
        dev = session(request)
        if dev is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return {"devices": remote.devices.public(), "current": dev["id"]}

    @app.post("/api/devices/{dev_id}/revoke")
    async def revoke(dev_id: str, request: Request):
        if session(request) is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        ok = remote.devices.revoke(dev_id)
        # открытые соединения отозванного устройства закрываются при следующей команде
        return {"ok": ok}

    @app.post("/api/apk")
    async def upload_apk(request: Request):
        """APK с телефона → ~/.cache/home-tv/apk (0600) → менеджер ставит в Android."""
        if session(request) is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        length = int(request.headers.get("content-length") or 0)
        if length <= 0:
            return JSONResponse({"error": "Нужен размер файла (Content-Length)"}, status_code=411)
        d = Path.home() / ".cache" / "home-tv" / "apk"
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        for old in d.glob("*.apk"):          # прерванные загрузки
            if time.time() - old.stat().st_mtime > 3600:
                old.unlink(missing_ok=True)
        path = d / f"{secrets.token_hex(8)}.apk"
        size = 0
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > APK_MAX or size > length:
                        raise ValueError("слишком большой файл")
                    fh.write(chunk)
            with path.open("rb") as fh:
                if fh.read(4) != b"PK\x03\x04":
                    raise ValueError("это не APK")
            await remote.ipc.call("android.install", {"path": str(path)})
        except Exception as exc:  # noqa: BLE001 — любая ошибка: файл удалить, ответить текстом
            path.unlink(missing_ok=True)
            return JSONResponse({"error": str(exc)[:200] or "ошибка"}, status_code=400)
        return {"ok": True, "size": size}

    @app.post("/api/logout")
    async def logout(request: Request):
        dev = session(request)
        if dev:
            remote.devices.revoke(dev["id"])
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE, path="/")
        return resp

    # ---------- команды ----------
    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        if not auth.is_local_ip(client_ip(ws)) or not remote.host_ok(ws.headers.get("host")) \
                or not auth.origin_ok(ws.headers.get("origin"), ws.headers.get("host")):
            await ws.close(code=4403)
            return
        dev = session(ws)
        await ws.accept()
        if dev is None:
            await ws.close(code=4401)  # после accept, иначе браузер увидит лишь 1006
            return
        remote.clients.add(ws)
        limiter = auth.RateLimiter(rate=25, burst=40)
        move_limiter = auth.RateLimiter(rate=60, burst=60)  # тачпад шлёт движение ~30 раз в секунду
        try:
            await ws.send_text(json.dumps({"type": "state", **remote.state, "manager": remote.ipc.connected},
                                          ensure_ascii=False))
            while True:
                raw = await ws.receive_text()
                if len(raw) <= MAX_WS_MSG and raw.startswith('{"cmd":"move"'):
                    if remote.devices.check(ws.cookies.get(COOKIE)) is None:
                        await ws.close(code=4401)
                        return
                    if move_limiter.allow("m"):  # движение курсора: без ответа, лишнее отбрасываем
                        try:
                            await handle_command(remote, json.loads(raw))
                        except Exception:  # noqa: BLE001
                            pass
                    continue
                if len(raw) > MAX_WS_MSG or not limiter.allow("c"):
                    await ws.send_text('{"type":"error","message":"слишком часто или слишком длинно"}')
                    continue
                if remote.devices.check(ws.cookies.get(COOKIE)) is None:
                    await ws.close(code=4401)  # доступ отозван
                    return
                try:
                    msg = json.loads(raw)
                    reply = await handle_command(remote, msg)
                except (ValueError, TypeError, KeyError) as exc:
                    reply = {"type": "error", "message": str(exc)[:200]}
                except Exception as exc:  # менеджер недоступен и т.п.
                    reply = {"type": "error", "message": str(exc)[:200] or "ошибка"}
                if reply:
                    await ws.send_text(json.dumps(reply, ensure_ascii=False))
        except WebSocketDisconnect:
            pass
        finally:
            remote.clients.discard(ws)

    return app


async def handle_command(remote: Remote, msg: Any) -> dict | None:
    if not isinstance(msg, dict):
        raise ValueError("ожидается объект")
    cmd = msg.get("cmd")
    if cmd == "ping":
        return {"type": "pong", "t": time.time()}
    if cmd == "key":
        key = msg.get("key")
        if key not in KEYS:
            raise ValueError("недопустимая клавиша")
        await remote.ipc.call("input.key", {"key": key})
        return None
    if cmd == "text":
        text = msg.get("text")
        if not isinstance(text, str) or not 0 < len(text) <= 256:
            raise ValueError("текст: 1–256 символов")
        await remote.ipc.call("input.text", {"text": text})  # текст не логируется
        return {"type": "ack", "cmd": "text"}
    if cmd == "volume":
        delta = msg.get("delta")
        if delta not in (-5, 5):
            raise ValueError("громкость: ±5")
        await remote.ipc.call("volume.change", {"delta": delta})
        return None
    if cmd == "mute":
        await remote.ipc.call("volume.mute")
        return None
    if cmd == "close":  # долгое «Назад»: закрыть приложение на экране
        await remote.ipc.call("app.close_foreground", timeout=30)
        return None
    if cmd == "launch":
        app_id = msg.get("id")
        if not isinstance(app_id, str) or not any(a["id"] == app_id for a in remote.state["apps"]):
            raise ValueError("неизвестное приложение")
        await remote.ipc.call("app.launch", {"id": app_id}, timeout=120)
        return None
    if cmd == "move":
        dx, dy = msg.get("dx"), msg.get("dy")
        for v in (dx, dy):
            if not isinstance(v, int) or isinstance(v, bool) or abs(v) > 400:
                raise ValueError("смещение: целое до ±400")
        await remote.ipc.call("input.pointer", {"dx": dx, "dy": dy})
        return None
    if cmd == "click":
        button = msg.get("button", "left")
        if button not in ("left", "right"):
            raise ValueError("кнопка: left или right")
        await remote.ipc.call("input.click", {"button": button})
        return None
    if cmd == "scroll":
        dy = msg.get("dy")
        if not isinstance(dy, int) or isinstance(dy, bool) or dy == 0 or abs(dy) > 10:
            raise ValueError("прокрутка: целое от 1 до ±10")
        await remote.ipc.call("input.scroll", {"dy": dy})
        return None
    if cmd == "sleep":
        if msg.get("confirm") is not True:
            raise ValueError("нужно подтверждение")
        await remote.ipc.call("power", {"action": "suspend", "confirm": True})
        return None
    raise ValueError("неизвестная команда")


__all__ = ["create_app", "Remote", "handle_command"]
