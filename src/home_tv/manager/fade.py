"""Плавное переключение окон «через затемнение».

Композитора нет, поэтому окна нельзя полупрозрачно наложить друг на друга. Вместо этого
меняется гамма-таблица CRTC (XRandR): экран за доли секунды гаснет, окно переключается,
экран загорается. Видео и производительность это не затрагивает — меняется только таблица
цветов на выходе видеокарты.

Безопасность: исходная гамма запоминается при первом использовании; если экран остался
затемнённым (менеджер упал посреди перехода), при старте таблица восстанавливается,
а каждое затемнение само снимается через несколько секунд (сторож).
"""
from __future__ import annotations

import asyncio
import ctypes
import ctypes.util
import logging
import os

log = logging.getLogger(__name__)

STEPS_OUT, STEPS_IN = 7, 9
DUR_OUT, DUR_IN = 0.16, 0.22
SETTLE_S = 0.06          # дать новому окну отрисоваться до проявления
WATCHDOG_S = 4.0


class _ScreenResources(ctypes.Structure):
    _fields_ = [("timestamp", ctypes.c_ulong), ("configTimestamp", ctypes.c_ulong),
                ("ncrtc", ctypes.c_int), ("crtcs", ctypes.POINTER(ctypes.c_ulong))]


class _Gamma(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int), ("red", ctypes.POINTER(ctypes.c_ushort)),
                ("green", ctypes.POINTER(ctypes.c_ushort)), ("blue", ctypes.POINTER(ctypes.c_ushort))]


class _Gamma_X:
    """Тонкая обёртка над libXrandr; все вызовы блокирующие — выполняются в потоке."""

    def __init__(self):
        x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        xr = ctypes.CDLL(ctypes.util.find_library("Xrandr") or "libXrandr.so.2")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        xr.XRRGetScreenResourcesCurrent.restype = ctypes.POINTER(_ScreenResources)
        xr.XRRGetScreenResourcesCurrent.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        xr.XRRFreeScreenResources.argtypes = [ctypes.POINTER(_ScreenResources)]
        xr.XRRGetCrtcGammaSize.restype = ctypes.c_int
        xr.XRRGetCrtcGammaSize.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        xr.XRRGetCrtcGamma.restype = ctypes.POINTER(_Gamma)
        xr.XRRGetCrtcGamma.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        xr.XRRAllocGamma.restype = ctypes.POINTER(_Gamma)
        xr.XRRAllocGamma.argtypes = [ctypes.c_int]
        xr.XRRSetCrtcGamma.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_Gamma)]
        xr.XRRFreeGamma.argtypes = [ctypes.POINTER(_Gamma)]
        self.x11, self.xr = x11, xr
        self.dpy = x11.XOpenDisplay(None)
        if not self.dpy:
            raise OSError("нет доступа к X-дисплею")
        root = x11.XDefaultRootWindow(self.dpy)
        res = xr.XRRGetScreenResourcesCurrent(self.dpy, root)
        crtcs = [res.contents.crtcs[i] for i in range(res.contents.ncrtc)]
        xr.XRRFreeScreenResources(res)
        # исходные таблицы: crtc -> (r, g, b)
        self.base: dict[int, tuple[list[int], list[int], list[int]]] = {}
        for c in crtcs:
            n = xr.XRRGetCrtcGammaSize(self.dpy, c)
            if n <= 1:
                continue
            g = xr.XRRGetCrtcGamma(self.dpy, c)
            r_, g_, b_ = ([ch[i] for i in range(n)] for ch in (g.contents.red, g.contents.green, g.contents.blue))
            xr.XRRFreeGamma(g)
            if max(r_ + g_ + b_) < 0x8000:  # экран остался тёмным после сбоя — берём линейную
                lin = [min(0xFFFF, i * 0xFFFF // (n - 1)) for i in range(n)]
                r_, g_, b_ = lin, lin[:], lin[:]
                log.warning("гамма CRTC %s была затемнена — восстанавливаю линейную", c)
            self.base[c] = (r_, g_, b_)

    def set_level(self, level: float) -> None:
        level = max(0.0, min(1.0, level))
        for c, chans in self.base.items():
            n = len(chans[0])
            g = self.xr.XRRAllocGamma(n)
            for dst, src in zip((g.contents.red, g.contents.green, g.contents.blue), chans):
                for i in range(n):
                    dst[i] = int(src[i] * level)
            self.xr.XRRSetCrtcGamma(self.dpy, c, g)
            self.xr.XRRFreeGamma(g)
        self.x11.XSync(self.dpy, 0)


class Fader:
    """Затемнение экрана между окнами. Ошибки X не мешают переключению — просто без эффекта."""

    def __init__(self, enabled=lambda: True):
        self.enabled = enabled
        self._x: _Gamma_X | None = None
        self._broken = False
        self.level = 1.0
        self._lock = asyncio.Lock()
        self._watchdog: asyncio.Task | None = None

    def _gamma(self) -> _Gamma_X | None:
        if self._x is None and not self._broken and os.environ.get("DISPLAY"):
            try:
                self._x = _Gamma_X()
                if not self._x.base:
                    raise OSError("у выходов нет гамма-таблиц")
            except Exception as e:  # noqa: BLE001
                log.warning("затемнение недоступно: %s", e)
                self._x, self._broken = None, True
        return self._x

    async def restore(self) -> None:
        """Вызывается при старте: гарантирует нормальную яркость."""
        g = await asyncio.to_thread(self._gamma)
        if g:
            await asyncio.to_thread(g.set_level, 1.0)
            self.level = 1.0

    async def _ramp(self, target: float, steps: int, dur: float) -> None:
        g = self._gamma()
        if not g:
            return
        start = self.level
        for k in range(1, steps + 1):
            t = k / steps
            t = t * t * (3 - 2 * t)  # плавный старт и финиш
            self.level = start + (target - start) * t
            await asyncio.to_thread(g.set_level, self.level)
            await asyncio.sleep(dur / steps)

    async def out(self) -> None:
        if not self.enabled():
            return
        async with self._lock:
            await self._ramp(0.0, STEPS_OUT, DUR_OUT)
        if self._watchdog:
            self._watchdog.cancel()
        self._watchdog = asyncio.create_task(self._guard())

    async def into(self) -> None:
        if self._watchdog:
            self._watchdog.cancel()
            self._watchdog = None
        if self.level >= 1.0:
            return
        await asyncio.sleep(SETTLE_S)
        async with self._lock:
            await self._ramp(1.0, STEPS_IN, DUR_IN)

    async def _guard(self) -> None:
        await asyncio.sleep(WATCHDOG_S)
        log.warning("затемнение не снято вовремя — возвращаю яркость")
        self._watchdog = None
        async with self._lock:
            await self._ramp(1.0, STEPS_IN, DUR_IN)
