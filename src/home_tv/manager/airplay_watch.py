"""Наблюдение за сеансом AirPlay (UxPlay) из TV Manager.

Сеанс активен, пока запущен uxplay и существует файл ~/.uxplay.dacp, который
UxPlay ведёт при подключённом клиенте (-dacp). Окно видео UxPlay — окно GStreamer
(WM_CLASS «<имя приёмника>», «GStreamer»); его ищем через xdotool по классу:
в имени экземпляра есть пробел, и разбор вывода wmctrl -lx для него ненадёжен.

При начале сеанса текущее приложение ставится на паузу, окно UxPlay
разворачивается на весь экран и выводится вперёд (однократно на окно, чтобы Home
во время сеанса работал). Окончание сеанса подтверждается после нескольких опросов
подряд: iPhone при смене ориентации/блокировке кратко переподключается.
Автовозобновления приложения нет — паузу снимает пользователь.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Awaitable, Callable

from . import windows
from .proc import pids_by_cmdline, run

log = logging.getLogger("home_tv.airplay")

UXPLAY_CMD = r"(^|/)uxplay( |$)"
END_POLLS = 4  # ~8 с при опросе раз в 2 с


async def find_video_window() -> str | None:
    code, out = await run(["xdotool", "search", "--onlyvisible", "--class", "^GStreamer$"], timeout=5)
    if code != 0:
        return None
    for line in out.split():
        if line.isdigit():
            return hex(int(line))
    return None


async def show_fullscreen(wid: str) -> None:
    await run(["wmctrl", "-i", "-r", wid, "-b", "add,fullscreen"], timeout=5)
    await windows.activate(wid)


class AirPlayWatcher:
    def __init__(self, on_start: Callable[[], Awaitable[None]], on_end: Callable[[], Awaitable[None]],
                 dacp: Path | None = None):
        self.on_start = on_start
        self.on_end = on_end
        self.dacp = dacp or Path.home() / ".uxplay.dacp"
        self.active = False
        self.raised: str | None = None
        self.inactive_polls = 0

    async def detect(self) -> bool:
        if not pids_by_cmdline(UXPLAY_CMD):
            return False
        return self.dacp.exists()

    async def poll(self) -> None:
        active = await self.detect()
        if active:
            self.inactive_polls = 0
            if not self.active:
                self.active = True
                log.info("AirPlay: начат сеанс")
                await self.on_start()
            wid = await find_video_window()
            if wid and wid != self.raised:
                self.raised = wid
                log.info("AirPlay: окно видео %s на весь экран", wid)
                await show_fullscreen(wid)
        elif self.active:
            self.inactive_polls += 1
            if self.inactive_polls >= END_POLLS:
                self.active = False
                self.raised = None
                log.info("AirPlay: сеанс завершён")
                await self.on_end()
