"""HDMI-CEC: приставка и телевизор управляют друг другом.

Адаптер Pulse-Eight подключён к драйверу ядра pulse8-cec (служба home-tv-cec-attach,
inputattach) — получается стандартное устройство /dev/cec0 (группа video). Кнопки пульта
телевизора ядро само превращает в нажатия клавиш (устройство «serio0», таблица — hwdb).
Здесь — остальное, напрямую через ioctl ядра, без libcec:

- приставка регистрируется на шине как «плеер» (cec-ctl --playback, физический адрес из EDID);
- отвечает телевизору (состояние питания, имя, «активный источник», меню);
- раз в несколько секунд спрашивает состояние питания телевизора: Sony о своём выключении
  ничего не рассылает — выключение видно только так;
- включает/выключает телевизор (Image View On / Standby), меняет его громкость
  (User Control Pressed «громкость»).

Пока драйвер держит адаптер, тот сам «кнопку питания» приставки не нажимает (иначе он
усыплял приставку при смене входа HDMI).
"""

from __future__ import annotations

import asyncio
import fcntl
import glob
import logging
import os
import re
import struct
import threading
import time
from pathlib import Path
from typing import Awaitable, Callable

from .proc import run

log = logging.getLogger(__name__)

DEV = "/dev/cec0"   # обычно; после сна адаптер переподключается и может стать cec1, cec2…


def find_dev() -> str | None:
    """Устройство CEC адаптера: номер меняется, когда inputattach переподключает адаптер."""
    devs = sorted(glob.glob("/dev/cec[0-9]*"), key=lambda d: int(re.sub(r"\D", "", d) or 0))
    return devs[-1] if devs else None

# linux/cec.h
_MSG = struct.Struct("<QQIIII16sBBBBBBBx")   # struct cec_msg (56 байт)


def _ioc(direction: int, nr: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (ord("a") << 8) | nr


CEC_ADAP_G_PHYS_ADDR = _ioc(2, 1, 2)
CEC_TRANSMIT = _ioc(3, 5, _MSG.size)
CEC_RECEIVE = _ioc(3, 6, _MSG.size)
CEC_S_MODE = _ioc(1, 9, 4)
CEC_MODE_INITIATOR = 0x01
CEC_MODE_FOLLOWER = 0x10
CEC_TX_STATUS_OK = 0x01
CEC_RX_STATUS_OK = 0x01

TV, ME, BROADCAST = 0, 4, 15   # логические адреса: телевизор, «Playback 1» (обычно), всем

# коды сообщений
FEATURE_ABORT = 0x00
IMAGE_VIEW_ON = 0x04
STANDBY = 0x36
USER_CONTROL_PRESSED = 0x44
USER_CONTROL_RELEASED = 0x45
GIVE_OSD_NAME = 0x46
SET_OSD_NAME = 0x47
ROUTING_CHANGE = 0x80
ROUTING_INFORMATION = 0x81
ACTIVE_SOURCE = 0x82
REQUEST_ACTIVE_SOURCE = 0x85
SET_STREAM_PATH = 0x86
MENU_REQUEST = 0x8D
MENU_STATUS = 0x8E
GIVE_DEVICE_POWER_STATUS = 0x8F
REPORT_POWER_STATUS = 0x90
GIVE_DECK_STATUS = 0x1A
DECK_STATUS = 0x1B
INACTIVE_SOURCE = 0x9D

VOLUME_UP, VOLUME_DOWN, MUTE = 0x41, 0x42, 0x43
POWER_ON, POWER_STANDBY, POWER_TO_ON, POWER_TO_STANDBY = 0, 1, 2, 3

# сообщения, которые ядро/мы обрабатываем и которые не требуют ответа «не поддерживается»
_NO_ABORT = {FEATURE_ABORT, USER_CONTROL_PRESSED, USER_CONTROL_RELEASED, REPORT_POWER_STATUS,
             STANDBY, ROUTING_CHANGE, ROUTING_INFORMATION, ACTIVE_SOURCE, INACTIVE_SOURCE,
             SET_OSD_NAME, MENU_STATUS, DECK_STATUS, 0x9E, 0x87, 0x84, 0xA6, 0x32, 0x8A, 0x8B}

OSD_NAME = "Home TV"


def pa_str(pa: int) -> str:
    return ".".join(str((pa >> s) & 0xF) for s in (12, 8, 4, 0))


def connected_edid(drm: Path = Path("/sys/class/drm")) -> Path | None:
    """EDID подключённого телевизора — в нём физический адрес приставки (вход HDMI)."""
    for status in sorted(glob.glob(str(drm / "card*-*" / "status"))):
        p = Path(status)
        try:
            if p.read_text().strip() == "connected" and (p.parent / "edid").stat().st_size >= 128:
                return p.parent / "edid"
        except OSError:
            continue
    return None


def edid_phys_addr(edid: bytes) -> int | None:
    """Физический адрес из блока HDMI VSDB (CEA-861, OUI 00-0C-03)."""
    for base in range(128, len(edid) - 127, 128):
        block = edid[base:base + 128]
        if block[0] != 0x02:
            continue
        end = block[2]
        i = 4
        while 4 <= i < end and i < 127:
            tag, length = block[i] >> 5, block[i] & 0x1F
            if tag == 3 and length >= 5 and block[i + 1:i + 4] == b"\x03\x0c\x00":
                return (block[i + 4] << 8) | block[i + 5]
            i += 1 + length
    return None


class Cec:
    def __init__(self, on_tv_standby: Callable[[], Awaitable[object]] | None = None,
                 on_tv_on: Callable[[], Awaitable[object]] | None = None):
        self.on_tv_standby = on_tv_standby
        self.on_tv_on = on_tv_on   # телевизор включили (был выключен)
        self.fd: int | None = None
        self.dev = DEV
        self.pa = 0xFFFF
        self.la = ME   # свой логический адрес: «Playback 1» (4), но если занят — 8, 9…
        self.tv_power: int | None = None   # последний ответ телевизора
        self.tv_seen_on = False             # телевизор был включён после старта/пробуждения
        self.active = False                 # телевизор показывает наш вход
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()
        self._standby_votes = 0
        self._quiet_until = 0.0
        self._turning_on = False             # после старта/пробуждения не реагировать на «выключен»

    @property
    def available(self) -> bool:
        return self.fd is not None and self.pa != 0xFFFF

    # ---------- настройка адаптера ----------
    async def setup(self) -> bool:
        """Зарегистрироваться на шине (нужно после подключения адаптера и после сна)."""
        dev = find_dev()
        if dev is None:
            return False
        if self.fd is not None and dev != self.dev:
            self._close()   # адаптер переподключился под другим номером
        self.dev = dev
        edid = connected_edid()
        argv = ["cec-ctl", "-d", dev, "--playback", "-o", OSD_NAME]
        pa = edid_phys_addr(edid.read_bytes()) if edid else None
        argv += ["--phys-addr", pa_str(pa if pa is not None else 0x1000)]
        code, _ = await run(argv, timeout=15)
        if code != 0:
            log.warning("CEC: cec-ctl --playback завершился с кодом %s", code)
            return False
        # логический адрес выдаёт ядро: 4, а если он занят (после сна) — 8 или 11
        _, out = await run(["cec-ctl", "-d", dev], timeout=10)
        m = re.search(r"Logical Address\s*:\s*(\d+)", out)
        self.la = int(m.group(1)) if m else ME
        if self.fd is None:
            try:
                self.fd = os.open(dev, os.O_RDWR)
                fcntl.ioctl(self.fd, CEC_S_MODE, struct.pack("<I", CEC_MODE_INITIATOR | CEC_MODE_FOLLOWER))
            except OSError as exc:
                log.warning("CEC: %s недоступен: %s", dev, exc)
                self._close()
                return False
            self._loop = asyncio.get_running_loop()
            threading.Thread(target=self._rx_thread, name="cec-rx", daemon=True).start()
        self.pa = self._phys_addr()
        log.info("CEC: «%s», вход HDMI %s, адрес %d", OSD_NAME, pa_str(self.pa), self.la)
        return True

    def _phys_addr(self) -> int:
        buf = bytearray(2)
        try:
            fcntl.ioctl(self.fd, CEC_ADAP_G_PHYS_ADDR, buf)
        except OSError:
            return 0xFFFF
        return struct.unpack("<H", buf)[0]

    def _close(self) -> None:
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
        self.fd, self.pa = None, 0xFFFF

    # ---------- передача ----------
    def _transmit(self, dest: int, data: bytes, reply: int = 0, timeout_ms: int = 1000) -> bytes | None:
        """Отправить сообщение; с reply — дождаться ответа и вернуть его байты (без заголовка)."""
        if self.fd is None:
            return None
        body = bytes([(self.la << 4) | dest]) + data
        raw = bytearray(_MSG.pack(0, 0, len(body), timeout_ms if reply else 0, 0, 0,
                                  body.ljust(16, b"\0"), reply, 0, 0, 0, 0, 0, 0))
        try:
            with self._lock:
                fcntl.ioctl(self.fd, CEC_TRANSMIT, raw)
        except OSError as exc:
            log.debug("CEC: передача %s: %s", data[:1].hex(), exc)
            return None
        f = _MSG.unpack(bytes(raw))
        length, msg, rx_status, tx_status = f[2], f[6], f[8], f[9]
        if not tx_status & CEC_TX_STATUS_OK:
            return None
        if reply:
            return msg[1:length] if rx_status & CEC_RX_STATUS_OK else None
        return b""

    async def send(self, dest: int, data: bytes, reply: int = 0) -> bytes | None:
        return await asyncio.to_thread(self._transmit, dest, data, reply)

    def _pa_bytes(self) -> bytes:
        return struct.pack(">H", self.pa)

    # ---------- приём ----------
    def _rx_thread(self) -> None:
        fd = self.fd
        while fd is not None and fd == self.fd:
            raw = bytearray(_MSG.pack(0, 0, 0, 1000, 0, 0, b"\0" * 16, 0, 0, 0, 0, 0, 0, 0))
            try:
                fcntl.ioctl(fd, CEC_RECEIVE, raw)
            except OSError as exc:
                if exc.errno in (11, 110):   # EAGAIN/ETIMEDOUT — просто нет сообщений
                    continue
                log.warning("CEC: приём остановлен: %s", exc)
                if self._loop:
                    self._loop.call_soon_threadsafe(self._close)
                return
            f = _MSG.unpack(bytes(raw))
            length, msg = f[2], f[6][:f[2]]
            if length >= 2 and self._loop:
                self._loop.call_soon_threadsafe(self._handle, msg)

    def _handle(self, msg: bytes) -> None:
        src, dest, op, args = msg[0] >> 4, msg[0] & 0xF, msg[1], msg[2:]
        reply = lambda data: asyncio.ensure_future(self.send(src, data))  # noqa: E731
        if op == GIVE_DEVICE_POWER_STATUS:
            reply(bytes([REPORT_POWER_STATUS, POWER_ON]))
        elif op == GIVE_OSD_NAME:
            reply(bytes([SET_OSD_NAME]) + OSD_NAME.encode())
        elif op == MENU_REQUEST:
            reply(bytes([MENU_STATUS, 0x00]))   # меню «активно» — Sony шлёт кнопки пульта
        elif op == GIVE_DECK_STATUS:
            reply(bytes([DECK_STATUS, 0x20]))   # «воспроизведение»
        elif op == REQUEST_ACTIVE_SOURCE and self.active:
            asyncio.ensure_future(self.send(BROADCAST, bytes([ACTIVE_SOURCE]) + self._pa_bytes()))
        elif op == SET_STREAM_PATH and len(args) >= 2:
            self.active = struct.unpack(">H", args[:2])[0] == self.pa
            if self.active:
                asyncio.ensure_future(self.send(BROADCAST, bytes([ACTIVE_SOURCE]) + self._pa_bytes()))
        elif op in (ROUTING_CHANGE, ROUTING_INFORMATION) and len(args) >= 2:
            new = struct.unpack(">H", args[-2:])[0]
            self.active = new == self.pa
        elif op == ACTIVE_SOURCE and src != self.la:
            self.active = False
        elif op == STANDBY and src == TV:
            log.info("CEC: телевизор сообщил о выключении")
            self._tv_standby_seen()
        elif op == REPORT_POWER_STATUS and src == TV and args:
            self._tv_power(args[0])
        elif dest != BROADCAST and op not in _NO_ABORT:
            reply(bytes([FEATURE_ABORT, op, 0x00]))   # не поддерживается

    # ---------- питание телевизора ----------
    def quiet(self, seconds: float) -> None:
        """Какое-то время не считать «телевизор выключен» поводом для сна (старт, пробуждение)."""
        self._quiet_until = time.monotonic() + seconds
        self.tv_seen_on = False
        self._standby_votes = 0

    def _tv_power(self, status: int) -> None:
        prev, self.tv_power = self.tv_power, status
        if status in (POWER_ON, POWER_TO_ON):
            self.tv_seen_on = True
            self._standby_votes = 0
            if prev in (POWER_STANDBY, POWER_TO_STANDBY) and self.on_tv_on:
                asyncio.ensure_future(self.on_tv_on())
        elif status in (POWER_STANDBY, POWER_TO_STANDBY):
            self._standby_votes += 1
            if self._standby_votes >= 2:   # два опроса подряд — не случайный сбой
                self._tv_standby_seen()
        if prev != status:
            log.info("CEC: телевизор — %s", {0: "включён", 1: "выключен", 2: "включается",
                                              3: "выключается"}.get(status, status))

    def _tv_standby_seen(self) -> None:
        if not self.tv_seen_on or time.monotonic() < self._quiet_until:
            log.info("CEC: выключение телевизора не повод для сна (%s)",
                     "ещё не видели включённым" if not self.tv_seen_on else "сразу после пробуждения")
            return
        self.tv_seen_on = False   # один раз на выключение
        self.active = False
        if self.on_tv_standby:
            asyncio.ensure_future(self.on_tv_standby())

    async def poll_tv(self) -> None:
        data = await self.send(TV, bytes([GIVE_DEVICE_POWER_STATUS]), reply=REPORT_POWER_STATUS)
        if data and len(data) >= 2 and data[0] == REPORT_POWER_STATUS:
            self._tv_power(data[1])

    @property
    def turning_on(self) -> bool:
        return self._turning_on

    async def tv_on(self, timeout_s: float = 30.0) -> bool:
        """Включить телевизор и переключить его на вход приставки. Пока телевизор
        засыпает (у Sony — до ~15 с после выключения), Image View On он игнорирует —
        повторяем, пока не включится (до timeout_s). Одновременно — одна попытка."""
        if self._turning_on:
            return False
        self._turning_on = True
        log.info("CEC: включаю телевизор")
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout_s
        try:
            while True:
                await self.send(TV, bytes([IMAGE_VIEW_ON]))
                await asyncio.sleep(0.3)
                await self.send(BROADCAST, bytes([ACTIVE_SOURCE]) + self._pa_bytes())
                self.active = True
                await asyncio.sleep(2.0)
                await self.poll_tv()
                if self.tv_power in (POWER_ON, POWER_TO_ON):
                    return True
                if loop.time() >= end:
                    log.warning("CEC: телевизор не включился за %.0f с", timeout_s)
                    return False
        finally:
            self._turning_on = False

    async def tv_standby(self) -> None:
        log.info("CEC: выключаю телевизор")
        self.quiet(30)   # своё же выключение телевизора — не повод усыплять приставку
        await self.send(TV, bytes([STANDBY]))

    async def tv_key(self, code: int) -> bool:
        """Нажать кнопку телевизору (громкость, без звука)."""
        ok = await self.send(TV, bytes([USER_CONTROL_PRESSED, code]))
        await self.send(TV, bytes([USER_CONTROL_RELEASED]))
        return ok is not None

    # ---------- цикл ----------
    async def loop(self, poll_s: float = 5.0) -> None:
        """Подключение адаптера, опрос телевизора, восстановление после сна."""
        gap = _sleep_gap()
        first = True
        woke = False   # проснулись, но адаптер ещё не вернулся — включить ТВ, когда вернётся
        while True:
            try:
                now_gap = _sleep_gap()
                if now_gap - gap > 2.0:   # система спала
                    gap = now_gap
                    log.info("CEC: пробуждение после сна")
                    woke = True
                    await asyncio.sleep(2)
                    self.pa = 0xFFFF   # перерегистрироваться: адаптер мог переподключиться
                if not self.available or self._phys_addr() == 0xFFFF or find_dev() != self.dev:
                    if await self.setup():
                        if first:
                            # старт системы или менеджера — телевизор не трогаем: после перебоя
                            # питания приставка загрузится сама, а телевизор пусть останется выключенным
                            self.quiet(10)
                        elif woke:
                            await self._after_wake()
                        first = woke = False
                if self.available:
                    await self.poll_tv()
            except Exception:
                log.exception("CEC: ошибка цикла")
            await asyncio.sleep(poll_s)

    async def _after_wake(self) -> None:
        self.quiet(15)
        if self.on_wake:
            await self.on_wake()

    on_wake: Callable[[], Awaitable[object]] | None = None


def _sleep_gap() -> float:
    """Сколько система провела во сне с загрузки (CLOCK_BOOTTIME − CLOCK_MONOTONIC)."""
    return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()

