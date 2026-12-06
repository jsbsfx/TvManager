"""Курсор для тачпада веб-пульта: относительное движение, клик, прокрутка.

Через XTEST (libXtst, ctypes) в одном соединении с X — без запуска процесса на каждое
движение пальца. Принимаются только ограниченные значения; кнопки — левая/правая,
прокрутка — колёсико.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import ctypes
import ctypes.util
import os

MAX_STEP = 400      # пикселей за одно сообщение
MAX_SCROLL = 10     # «щелчков» колёсика за сообщение
BUTTONS = {"left": 1, "right": 3}


def check_move(dx, dy) -> tuple[int, int]:
    for v in (dx, dy):
        if not isinstance(v, int) or isinstance(v, bool) or abs(v) > MAX_STEP:
            raise ValueError(f"смещение: целое до ±{MAX_STEP}")
    return dx, dy


def check_scroll(dy) -> int:
    if not isinstance(dy, int) or isinstance(dy, bool) or dy == 0 or abs(dy) > MAX_SCROLL:
        raise ValueError(f"прокрутка: целое от 1 до ±{MAX_SCROLL}")
    return dy


class _X:
    def __init__(self):
        x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        xt = ctypes.CDLL(ctypes.util.find_library("Xtst") or "libXtst.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        xt.XTestFakeRelativeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
        xt.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.x11, self.xt = x11, xt
        self.dpy = x11.XOpenDisplay(None)
        if not self.dpy:
            raise OSError("нет доступа к X-дисплею")

    def move(self, dx: int, dy: int) -> None:
        self.xt.XTestFakeRelativeMotionEvent(self.dpy, dx, dy, 0)
        self.x11.XFlush(self.dpy)

    def press(self, button: int, times: int = 1) -> None:
        for _ in range(times):
            self.xt.XTestFakeButtonEvent(self.dpy, button, 1, 0)
            self.xt.XTestFakeButtonEvent(self.dpy, button, 0, 0)
        self.x11.XFlush(self.dpy)


class Pointer:
    def __init__(self):
        self._x: _X | None = None
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="pointer")

    def _get(self) -> _X:
        if self._x is None:
            if not os.environ.get("DISPLAY"):
                raise OSError("нет DISPLAY")
            self._x = _X()
        return self._x

    async def _do(self, fn_name: str, *args) -> None:
        def call():
            getattr(self._get(), fn_name)(*args)
        await asyncio.get_running_loop().run_in_executor(self._pool, call)

    async def move(self, dx, dy) -> None:
        dx, dy = check_move(dx, dy)
        if dx or dy:
            await self._do("move", dx, dy)

    async def click(self, button) -> None:
        if button not in BUTTONS:
            raise ValueError("кнопка: left или right")
        await self._do("press", BUTTONS[button])

    async def scroll(self, dy) -> None:
        dy = check_scroll(dy)
        await self._do("press", 5 if dy > 0 else 4, abs(dy))  # 4 — вверх, 5 — вниз
