"""Версионируемый JSON-протокол IPC между TV Manager и клиентами.

Кадр — одна строка JSON, завершённая '\\n' (NDJSON).

Запрос:   {"v": 1, "type": "request",  "id": "<str>", "method": "<str>", "params": {...}}
Ответ:    {"v": 1, "type": "response", "id": "<str>", "ok": true,  "result": ...}
Ошибка:   {"v": 1, "type": "response", "id": "<str>", "ok": false, "error": {"code": "...", "message": "..."}}
Событие:  {"v": 1, "type": "event", "event": "<str>", "data": {...}}
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = 1
MAX_FRAME_BYTES = 64 * 1024


class ProtocolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def socket_path() -> Path:
    override = os.environ.get("HOME_TV_SOCKET")
    if override:
        return Path(override)
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return Path(runtime) / "home-tv" / "manager.sock"


def encode(msg: dict[str, Any]) -> bytes:
    data = json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
    if len(data) > MAX_FRAME_BYTES:
        raise ProtocolError("frame_too_large", "сообщение превышает лимит")
    return data


def decode(line: bytes) -> dict[str, Any]:
    if len(line) > MAX_FRAME_BYTES:
        raise ProtocolError("frame_too_large", "сообщение превышает лимит")
    try:
        msg = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("bad_json", f"некорректный JSON: {exc}") from None
    if not isinstance(msg, dict):
        raise ProtocolError("bad_frame", "кадр должен быть объектом")
    if msg.get("v") != PROTOCOL_VERSION:
        raise ProtocolError("bad_version", f"ожидается версия протокола {PROTOCOL_VERSION}")
    return msg


def parse_request(msg: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    if msg.get("type") != "request":
        raise ProtocolError("bad_frame", "ожидается type=request")
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params", {})
    if not isinstance(req_id, str) or not req_id or len(req_id) > 64:
        raise ProtocolError("bad_frame", "некорректный id")
    if not isinstance(method, str) or not method:
        raise ProtocolError("bad_frame", "некорректный method")
    if not isinstance(params, dict):
        raise ProtocolError("bad_frame", "params должен быть объектом")
    return req_id, method, params


def response(req_id: str, result: Any = None) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "response", "id": req_id, "ok": True, "result": result}


def error(req_id: str | None, code: str, message: str) -> dict[str, Any]:
    return {
        "v": PROTOCOL_VERSION,
        "type": "response",
        "id": req_id,
        "ok": False,
        "error": {"code": code, "message": message},
    }


def event(name: str, data: dict[str, Any]) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "event", "event": name, "data": data}


def request(req_id: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "request", "id": req_id, "method": method, "params": params or {}}
