"""Постоянное подключение веб-пульта к TV Manager (Unix-сокет, NDJSON) с переподключением."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Awaitable, Callable

from .. import protocol

log = logging.getLogger("home_tv.webremote.ipc")


class ManagerClient:
    def __init__(self, on_event: Callable[[str, dict], Awaitable[None]] | None = None,
                 on_connect: Callable[[], Awaitable[None]] | None = None):
        self.on_event = on_event
        self.on_connect = on_connect
        self.connected = False
        self._writer: asyncio.StreamWriter | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self._lock = asyncio.Lock()

    async def run(self) -> None:
        delay = 0.5
        while True:
            try:
                reader, writer = await asyncio.open_unix_connection(
                    str(protocol.socket_path()), limit=protocol.MAX_FRAME_BYTES)
            except OSError:
                await asyncio.sleep(delay)
                delay = min(5.0, delay * 2)
                continue
            delay = 0.5
            self._writer, self.connected = writer, True
            log.info("подключён к TV Manager")
            if self.on_connect:
                asyncio.create_task(self.on_connect())
            try:
                while True:
                    line = await reader.readuntil(b"\n")
                    try:
                        msg = protocol.decode(line)
                    except protocol.ProtocolError:
                        continue
                    if msg.get("type") == "response":
                        fut = self._pending.pop(str(msg.get("id")), None)
                        if fut and not fut.done():
                            fut.set_result(msg)
                    elif msg.get("type") == "event" and self.on_event:
                        await self.on_event(str(msg.get("event")), msg.get("data") or {})
            except (asyncio.IncompleteReadError, ConnectionError, asyncio.LimitOverrunError):
                pass
            finally:
                self.connected = False
                self._writer = None
                for fut in self._pending.values():
                    if not fut.done():
                        fut.set_exception(ConnectionError("TV Manager недоступен"))
                self._pending.clear()
                writer.close()
                log.warning("соединение с TV Manager потеряно")

    async def call(self, method: str, params: dict | None = None, timeout: float = 15.0) -> Any:
        if not self._writer:
            raise ConnectionError("TV Manager недоступен")
        req_id = uuid.uuid4().hex[:12]
        fut = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        async with self._lock:
            self._writer.write(protocol.encode(protocol.request(req_id, method, params)))
            await self._writer.drain()
        try:
            msg = await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(req_id, None)
        if not msg.get("ok"):
            err = msg.get("error") or {}
            raise RuntimeError(err.get("message", "ошибка TV Manager"))
        return msg.get("result")
