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
import concurrent.futures
import ctypes
import ctypes.util
import logging
import os

log = logging.getLogger(__name__)

STEPS_OUT, STEPS_IN = 3, 4
DUR_OUT, DUR_IN = 0.04, 0.06
SETTLE_S = 0.02          # дать новому окну отрисоваться до проявления
WATCHDOG_S = 2.0


class _ScreenResources(ctypes.Structure):
    _fields_ = [("timestamp", ctypes.c_ulong), ("configTimestamp", ctypes.c_ulong),
                ("ncrtc", ctypes.c_int), ("crtcs", ctypes.POINTER(ctypes.c_ulong))]


class _CrtcInfo(ctypes.Structure):  # начало XRRCrtcInfo — нужно только поле mode
    _fields_ = [("timestamp", ctypes.c_ulong), ("x", ctypes.c_int), ("y", ctypes.c_int),
                ("width", ctypes.c_uint), ("height", ctypes.c_uint), ("mode", ctypes.c_ulong)]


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
        xr.XRRGetCrtcInfo.restype = ctypes.POINTER(_CrtcInfo)
        xr.XRRGetCrtcInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ScreenResources), ctypes.c_ulong]
        xr.XRRFreeCrtcInfo.argtypes = [ctypes.POINTER(_CrtcInfo)]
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
        crtcs = []
        for i in range(res.contents.ncrtc):  # только включённые выходы
            c = res.contents.crtcs[i]
            info = xr.XRRGetCrtcInfo(self.dpy, res, c)
            if info and info.contents.mode:
                crtcs.append(c)
            if info:
                xr.XRRFreeCrtcInfo(info)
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
            arr_t = ctypes.c_ushort * n
            for dst, src in zip((g.contents.red, g.contents.green, g.contents.blue), chans):
                ctypes.memmove(dst, arr_t(*[int(v * level) for v in src]), ctypes.sizeof(arr_t))
            self.xr.XRRSetCrtcGamma(self.dpy, c, g)
            self.xr.XRRFreeGamma(g)
        self.x11.XSync(self.dpy, 0)


class Fader:
    """Затемнение экрана между окнами. Ошибки X не мешают переключению — просто без эффекта.

    Яркостью управляет один долгоживущий цикл (_run) с целевым уровнем: запросы только
    меняют цель, поэтому отмена запроса или гонка двух переключений не может оставить экран
    тёмным. Все вызовы X — из одного потока. Если цель «темно» держится дольше WATCHDOG_S,
    цикл сам возвращает яркость."""

    def __init__(self, enabled=lambda: True):
        self.enabled = enabled
        self._x: _Gamma_X | None = None
        self._broken = False
        self.level = 1.0
        self.target = 1.0
        self._dark_since = 0.0
        self._wake: asyncio.Event | None = None
        self._reached: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="fade")

    async def _call(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    def _gamma_sync(self) -> _Gamma_X | None:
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
        """Вызывается при старте: запоминает нормальную гамму, ставит полную яркость, запускает цикл."""
        g = await self._call(self._gamma_sync)
        if g:
            await self._call(g.set_level, 1.0)
        self.level = self.target = 1.0
        self._wake, self._reached = asyncio.Event(), asyncio.Event()
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            try:
                if self.level == self.target:
                    self._reached.set()
                    self._wake.clear()
                    timeout = None
                    if self.target < 1.0:
                        timeout = max(0.0, self._dark_since + WATCHDOG_S - loop.time())
                    try:
                        await asyncio.wait_for(self._wake.wait(), timeout)
                    except asyncio.TimeoutError:
                        log.warning("затемнение не снято вовремя — возвращаю яркость")
                        self.target = 1.0
                    continue
                g = self._x
                down = self.target < self.level
                step = 1.0 / (STEPS_OUT if down else STEPS_IN)
                dur = (DUR_OUT / STEPS_OUT) if down else (DUR_IN / STEPS_IN)
                nxt = max(self.target, self.level - step) if down else min(self.target, self.level + step)
                if g:
                    eased = nxt * nxt * (3 - 2 * nxt)
                    await self._call(g.set_level, 1.0 if nxt >= 1.0 else eased)
                self.level = nxt
                if self.level != self.target:
                    await asyncio.sleep(dur)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("ошибка затемнения — возвращаю яркость")
                self.level = self.target = 1.0
                if self._x:
                    try:
                        await self._call(self._x.set_level, 1.0)
                    except Exception:  # noqa: BLE001
                        self._broken, self._x = True, None

    async def _go(self, target: float, wait: float) -> None:
        if not self._task or self._task.done():
            return
        if target < 1.0:
            self._dark_since = asyncio.get_running_loop().time()
        self.target = target
        self._reached.clear()
        self._wake.set()
        try:
            await asyncio.wait_for(self._reached.wait(), wait)
        except asyncio.TimeoutError:
            pass

    async def out(self) -> None:
        if self.enabled() and self._x:
            await self._go(0.0, DUR_OUT + 0.3)

    async def into(self) -> None:
        if self.target >= 1.0 and self.level >= 1.0:
            return
        await asyncio.sleep(SETTLE_S)
        await self._go(1.0, 0.0001)  # ждать проявления не нужно — экран загорится сам
