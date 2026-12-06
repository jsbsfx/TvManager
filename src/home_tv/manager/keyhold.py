"""Долгое нажатие «Назад» на пульте — закрыть текущее приложение.

Слушает «сырые» события клавиатуры XInput2 (XI_RawKeyPress/Release) на корневом окне:
это пассивное наблюдение, клавиши не перехватываются — приложения получают «Назад»
как обычно. Если клавишу держат дольше HOLD_S, вызывается колбэк (в цикле asyncio).

Только libX11/libXi через ctypes, без лишних процессов; отдельный поток блокируется
в XNextEvent.
"""
from __future__ import annotations

import asyncio
import ctypes
import ctypes.util
import logging
import os
import threading
import time
from typing import Awaitable, Callable

log = logging.getLogger("home_tv.manager.keyhold")

HOLD_S = 1.0
KEYSYMS = ("Escape", "XF86Back")  # «Назад» пульта приходит одной из них

_GenericEvent = 35
_XI_RawKeyPress, _XI_RawKeyRelease = 13, 14
_XIAllMasterDevices = 1


class _Cookie(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("extension", ctypes.c_int), ("evtype", ctypes.c_int),
                ("cookie", ctypes.c_uint), ("data", ctypes.c_void_p)]


class _XEvent(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("xcookie", _Cookie), ("pad", ctypes.c_long * 24)]


class _RawEvent(ctypes.Structure):  # начало XIRawEvent — нужны только detail (keycode) и flags
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("extension", ctypes.c_int), ("evtype", ctypes.c_int),
                ("time", ctypes.c_ulong), ("deviceid", ctypes.c_int), ("sourceid", ctypes.c_int),
                ("detail", ctypes.c_int), ("flags", ctypes.c_int)]


class _EventMask(ctypes.Structure):
    _fields_ = [("deviceid", ctypes.c_int), ("mask_len", ctypes.c_int),
                ("mask", ctypes.POINTER(ctypes.c_ubyte))]


class HoldDetector:
    """Счётчик удержания без X — проверяется тестами."""

    def __init__(self, hold_s: float = HOLD_S):
        self.hold_s = hold_s
        self.down_at: float | None = None
        self.fired = False

    def press(self, now: float) -> None:
        if self.down_at is None:       # автоповтор при удержании — не новое нажатие
            self.down_at, self.fired = now, False

    def release(self) -> None:
        self.down_at, self.fired = None, False

    def due(self, now: float) -> bool:
        """True один раз за удержание, когда прошло hold_s."""
        if self.down_at is not None and not self.fired and now - self.down_at >= self.hold_s:
            self.fired = True
            return True
        return False


class BackHold:
    def __init__(self, on_hold: Callable[[], Awaitable[object]], hold_s: float = HOLD_S):
        self.on_hold = on_hold
        self.det = HoldDetector(hold_s)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._timer: asyncio.TimerHandle | None = None

    def start(self) -> None:
        if not os.environ.get("DISPLAY"):
            log.info("нет DISPLAY — долгое «Назад» выключено")
            return
        self._loop = asyncio.get_running_loop()
        threading.Thread(target=self._thread, name="keyhold", daemon=True).start()

    # --- поток X ---
    def _thread(self) -> None:
        try:
            x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
            xi = ctypes.CDLL(ctypes.util.find_library("Xi") or "libXi.so.6")
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XDefaultRootWindow.restype = ctypes.c_ulong
            x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            x11.XQueryExtension.argtypes = [ctypes.c_void_p, ctypes.c_char_p] + [ctypes.POINTER(ctypes.c_int)] * 3
            x11.XStringToKeysym.restype = ctypes.c_ulong
            x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
            x11.XKeysymToKeycode.restype = ctypes.c_ubyte
            x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            x11.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.POINTER(_XEvent)]
            x11.XGetEventData.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Cookie)]
            x11.XFreeEventData.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Cookie)]
            x11.XFlush.argtypes = [ctypes.c_void_p]
            xi.XIQueryVersion.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
            xi.XISelectEvents.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_EventMask), ctypes.c_int]

            dpy = x11.XOpenDisplay(None)
            if not dpy:
                raise OSError("нет доступа к X-дисплею")
            opcode, ev, err = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
            if not x11.XQueryExtension(dpy, b"XInputExtension", ctypes.byref(opcode), ctypes.byref(ev), ctypes.byref(err)):
                raise OSError("нет XInputExtension")
            major, minor = ctypes.c_int(2), ctypes.c_int(0)
            if xi.XIQueryVersion(dpy, ctypes.byref(major), ctypes.byref(minor)) != 0:
                raise OSError("нет XInput 2")
            codes = {x11.XKeysymToKeycode(dpy, x11.XStringToKeysym(k.encode())) for k in KEYSYMS} - {0}
            bits = (ctypes.c_ubyte * 4)()
            for t in (_XI_RawKeyPress, _XI_RawKeyRelease):
                bits[t >> 3] |= 1 << (t & 7)
            mask = _EventMask(_XIAllMasterDevices, len(bits), bits)
            xi.XISelectEvents(dpy, x11.XDefaultRootWindow(dpy), ctypes.byref(mask), 1)
            x11.XFlush(dpy)
            log.info("долгое «Назад» (%.1f с) закрывает приложение; keycodes %s", self.det.hold_s, sorted(codes))
        except Exception as exc:
            log.warning("долгое «Назад» недоступно: %s", exc)
            return

        event = _XEvent()
        while True:
            x11.XNextEvent(dpy, ctypes.byref(event))
            ck = event.xcookie
            if ck.type != _GenericEvent or ck.extension != opcode.value:
                continue
            if not x11.XGetEventData(dpy, ctypes.byref(event.xcookie)):
                continue
            try:
                if ck.evtype in (_XI_RawKeyPress, _XI_RawKeyRelease):
                    raw = ctypes.cast(event.xcookie.data, ctypes.POINTER(_RawEvent)).contents
                    if raw.detail in codes:
                        self._loop.call_soon_threadsafe(self._on_key, ck.evtype == _XI_RawKeyPress)
            finally:
                x11.XFreeEventData(dpy, ctypes.byref(event.xcookie))

    # --- цикл asyncio ---
    def _on_key(self, pressed: bool) -> None:
        if pressed:
            was_down = self.det.down_at is not None
            self.det.press(time.monotonic())
            if not was_down:
                if self._timer:
                    self._timer.cancel()
                self._timer = self._loop.call_later(self.det.hold_s, self._check)
        else:
            self.det.release()
            if self._timer:
                self._timer.cancel()
                self._timer = None

    def _check(self) -> None:
        self._timer = None
        if self.det.due(time.monotonic()):
            asyncio.ensure_future(self._fire())

    async def _fire(self) -> None:
        try:
            await self.on_hold()
        except Exception:
            log.exception("долгое «Назад»: ошибка")
