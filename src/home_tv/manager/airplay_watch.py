"""Наблюдение за сеансом AirPlay (UxPlay) из TV Manager.

Признаки активного сеанса: окно, принадлежащее процессу uxplay (видео повтора
экрана), или файл ~/.uxplay.dacp, который UxPlay ведёт при подключённом клиенте.
При начале сеанса текущее приложение ставится на паузу (как при «Домой»),
окно UxPlay выводится на передний план. Автовозобновления по окончании нет —
по решению пользователя паузу снимает он сам.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Awaitable, Callable

from . import windows
from .proc import pids_by_cmdline

log = logging.getLogger("home_tv.airplay")

UXPLAY_CMD = r"(^|/)uxplay( |$)"


class AirPlayWatcher:
    def __init__(self, on_start: Callable[[], Awaitable[None]], on_end: Callable[[], Awaitable[None]],
                 dacp: Path | None = None):
        self.on_start = on_start
        self.on_end = on_end
        self.dacp = dacp or Path.home() / ".uxplay.dacp"
        self.active = False
        self.raised: str | None = None

    async def detect(self) -> tuple[bool, str | None]:
        pids = pids_by_cmdline(UXPLAY_CMD)
        if not pids:
            return False, None
        wins = windows.match(await windows.list_windows(), pids=pids)
        if wins:
            return True, wins[0].wid
        return self.dacp.exists(), None

    async def poll(self) -> None:
        active, wid = await self.detect()
        if active and not self.active:
            self.active = True
            log.info("AirPlay: начат сеанс")
            await self.on_start()
        elif not active and self.active:
            self.active = False
            log.info("AirPlay: сеанс завершён")
            await self.on_end()
        if active and wid and wid != self.raised:
            # однократно: «Домой» во время сеанса не должно перебиваться каждые 2 с
            self.raised = wid
            await windows.activate(wid)
        if not active:
            self.raised = None
