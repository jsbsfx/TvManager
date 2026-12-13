"""Геймпад как пульт: лаунчер и приложения без своей поддержки геймпада.

Читаем события ядра (/dev/input/eventN устройств с ID_INPUT_JOYSTICK=1; доступ — правило
udev 73-home-tv-gamepads, uaccess) без захвата: Steam Link, RetroArch, Kodi, YouTube и Plex
видят геймпад сами, им клавиши не дублируем. Остальным (лаунчер, Lampa, Android-плитки)
кнопки превращаются в клавиши пульта:

  крестовина / левый стик — стрелки (удержание — повтор), A — OK, B — Назад,
  Menu (≡, Start, Options) — меню/настройки, Xbox / PS — домой (в любом приложении; в Steam
  Link и RetroArch — удержание 1 с, короткое нажатие остаётся игре).

Любая кнопка при выключенном телевизоре включает его (как кнопка пульта).
"""

from __future__ import annotations

import asyncio
import fcntl
import glob
import logging
import os
import re
import struct
from typing import Awaitable, Callable

log = logging.getLogger(__name__)

EV_KEY, EV_ABS = 0x01, 0x03
_EVENT = struct.Struct("llHHi")          # struct input_event (64-бит: timeval + type, code, value)
_ABSINFO = struct.Struct("iiiiii")       # value, minimum, maximum, fuzz, flat, resolution

BUTTONS = {
    0x130: "ok",      # BTN_SOUTH (A)
    0x131: "back",    # BTN_EAST (B)
    0x13B: "menu",    # BTN_START (≡)
    0x13C: "home",    # BTN_MODE (Xbox / PS)
    0x9E: "back",     # KEY_BACK (кнопка «Назад» у некоторых геймпадов по Bluetooth)
    0x220: "up", 0x221: "down", 0x222: "left", 0x223: "right",   # BTN_DPAD_*
}
ABS_X, ABS_Y, ABS_HAT0X, ABS_HAT0Y = 0x00, 0x01, 0x10, 0x11
DIRECTIONS = ("up", "down", "left", "right")
REPEAT_DELAY, REPEAT_EVERY = 0.40, 0.13
HOLD_S = 1.0


def _eviocgabs(axis: int) -> int:
    return (2 << 30) | (_ABSINFO.size << 16) | (ord("E") << 8) | (0x40 + axis)


def joystick_devices(udev_data: str = "/run/udev/data") -> list[str]:
    """Узлы /dev/input/eventN, которые udev пометил как геймпад."""
    out = []
    for dev in glob.glob("/dev/input/event*"):
        try:
            minor = os.minor(os.stat(dev).st_rdev)
            with open(f"{udev_data}/c13:{minor}", encoding="utf-8", errors="replace") as f:
                props = f.read()
            # датчик движения и тачпад (PlayStation) — отдельные устройства, не стик
            if ("E:ID_INPUT_JOYSTICK=1" in props and "E:ID_INPUT_ACCELEROMETER=1" not in props
                    and "E:ID_INPUT_TOUCHPAD=1" not in props):
                out.append(dev)
        except OSError:
            continue
    return sorted(out, key=lambda d: int(re.sub(r"\D", "", d) or 0))


class Stick:
    """Левый стик → направление с гистерезисом (нажато > 60 % хода, отпущено < 35 %)."""

    def __init__(self, lo: int, hi: int):
        self.mid = (lo + hi) / 2
        self.half = max(1.0, (hi - lo) / 2)
        self.x = self.y = 0.0
        self.dir: str | None = None

    def update(self, axis: int, value: int) -> tuple[str | None, str | None]:
        """→ (отпущено, нажато) направление."""
        v = (value - self.mid) / self.half
        if axis == ABS_X:
            self.x = v
        else:
            self.y = v
        prev = self.dir
        mag = max(abs(self.x), abs(self.y))
        if prev is None and mag > 0.6:
            self.dir = (("right" if self.x > 0 else "left") if abs(self.x) >= abs(self.y)
                        else ("down" if self.y > 0 else "up"))
        elif prev is not None and mag < 0.35:
            self.dir = None
        return (prev if prev != self.dir else None), (self.dir if prev != self.dir else None)


class Pad:
    def __init__(self, path: str, fd: int):
        self.path, self.fd = path, fd
        self.sticks: dict[int, Stick] = {}
        self.buf = b""
        for axis in (ABS_X, ABS_Y):
            try:
                info = bytearray(_ABSINFO.size)
                fcntl.ioctl(fd, _eviocgabs(axis), info)
                _, lo, hi, *_ = _ABSINFO.unpack(info)
                if hi > lo:
                    self.sticks[axis] = Stick(lo, hi)
            except OSError:
                pass
        # оси X и Y — один стик
        if ABS_X in self.sticks and ABS_Y in self.sticks:
            self.sticks[ABS_Y] = self.sticks[ABS_X]
        self.hat = {ABS_HAT0X: 0, ABS_HAT0Y: 0}


def translate(pad: Pad, etype: int, code: int, value: int) -> list[tuple[str, bool]]:
    """Событие ядра → [(кнопка, нажата?)]."""
    if etype == EV_KEY and code in BUTTONS and value in (0, 1):
        return [(BUTTONS[code], value == 1)]
    if etype == EV_ABS and code in (ABS_HAT0X, ABS_HAT0Y):
        prev, pad.hat[code] = pad.hat[code], max(-1, min(1, value))
        neg, pos = ("left", "right") if code == ABS_HAT0X else ("up", "down")
        out = []
        if prev:
            out.append((neg if prev < 0 else pos, False))
        if pad.hat[code]:
            out.append((neg if pad.hat[code] < 0 else pos, True))
        return out
    if etype == EV_ABS and code in pad.sticks:
        released, pressed = pad.sticks[code].update(code, value)
        return ([(released, False)] if released else []) + ([(pressed, True)] if pressed else [])
    return []


class Gamepads:
    def __init__(self, on_button: Callable[[str], Awaitable[object]]):
        self.on_button = on_button
        self.pads: dict[str, Pad] = {}
        self._repeat: dict[str, asyncio.Task] = {}

    async def loop(self, rescan_s: float = 3.0) -> None:
        loop = asyncio.get_running_loop()
        while True:
            try:
                for path in joystick_devices():
                    if path in self.pads:
                        continue
                    try:
                        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                    except OSError:
                        continue
                    pad = Pad(path, fd)
                    self.pads[path] = pad
                    loop.add_reader(fd, self._readable, pad)
                    log.info("геймпад подключён: %s", path)
            except Exception:
                log.exception("геймпады: ошибка поиска")
            await asyncio.sleep(rescan_s)

    def _drop(self, pad: Pad) -> None:
        asyncio.get_running_loop().remove_reader(pad.fd)
        try:
            os.close(pad.fd)
        except OSError:
            pass
        self.pads.pop(pad.path, None)
        for t in self._repeat.values():
            t.cancel()
        self._repeat.clear()
        log.info("геймпад отключён: %s", pad.path)

    def _readable(self, pad: Pad) -> None:
        try:
            data = os.read(pad.fd, _EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:
            self._drop(pad)
            return
        if not data:
            self._drop(pad)
            return
        pad.buf += data
        while len(pad.buf) >= _EVENT.size:
            _, _, etype, code, value = _EVENT.unpack(pad.buf[:_EVENT.size])
            pad.buf = pad.buf[_EVENT.size:]
            for name, down in translate(pad, etype, code, value):
                self._button(name, down)

    def _button(self, name: str, down: bool) -> None:
        old = self._repeat.pop(name, None)
        if old:
            old.cancel()
        if not down:
            return
        asyncio.ensure_future(self.on_button(name))
        if name in DIRECTIONS:
            self._repeat[name] = asyncio.ensure_future(self._repeat_key(name))
        elif name == "home":
            self._repeat[name] = asyncio.ensure_future(self._hold(name))

    async def _hold(self, name: str) -> None:
        """Удержание 1 с — «…_hold» (домой из игр, где короткое нажатие — меню игры/Steam)."""
        await asyncio.sleep(HOLD_S)
        self._repeat.pop(name, None)
        await self.on_button(name + "_hold")

    async def _repeat_key(self, name: str) -> None:
        await asyncio.sleep(REPEAT_DELAY)
        while True:
            await self.on_button(name)
            await asyncio.sleep(REPEAT_EVERY)
