"""TV Manager: пользовательский asyncio-сервис с IPC через Unix-сокет (0600)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import socket
import stat
import sys
import time
from pathlib import Path
from typing import Any

from .. import __version__, display, protocol
from ..config import Config
from .. import android_apps
from ..registry import Registry, is_installed
from . import apk, audio, devices, freeze, inputs, power, wifi, windows
from .gamepad import Gamepads
from .cec import MUTE, POWER_STANDBY, POWER_TO_STANDBY, VOLUME_DOWN, VOLUME_UP, Cec
from .adapters import get_adapter
from .airplay_watch import AirPlayWatcher
from .fade import Fader
from .keyhold import BackHold
from .pointer import Pointer
from .lifecycle import Lifecycle
from .proc import run
from . import weather as weathermod
from .weather import Weather

log = logging.getLogger("home_tv.manager")

ANDROID_HOME = "com.tvlauncher"   # домашний экран Android (bin/home-tv-waydroid: HOME_PKG)
ANDROID_TILE = "android"          # плитка «Android» (apps/android)


def android_front(package: str, proc: Path = Path("/proc")) -> bool:
    """Android-приложение на переднем плане: oom_score_adj его процесса (имя = пакет) равен 0."""
    want = package.encode()
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            if (d / "cmdline").read_bytes().rstrip(b"\0") == want:
                return (d / "oom_score_adj").read_text().strip() == "0"
        except OSError:
            continue
    return False


class Manager:
    def __init__(self, config: Config):
        self.config = config
        self.registry = Registry([Path(p).expanduser() for p in config.get("apps.dirs", [])],
                                 android_marks=android_apps.MARKS)
        self.registry.scan()
        self.clients: set[asyncio.StreamWriter] = set()
        self.lifecycle = Lifecycle(
            self.broadcast,
            window_timeout=float(config.get("apps.window_timeout_s", 45)),
            stop_timeout=float(config.get("apps.stop_timeout_s", 8)),
            crash_retries=int(config.get("apps.crash_retries", 2)),
            unload_after_s=self._autoclose_s(),
            keep_alive=self._keep_alive(),
            wake_on_play=bool(config.get("apps.wake_on_play", True)),
            max_apps=int(config.get("ui.max_apps", 0) or 0),
        )
        self.lifecycle.android_off_after_s = self._android_autoclose_s()
        self.lifecycle.freeze_after_s = self._freeze_after_s()
        # затемнение при переключении: настройка ui.window_fade, выключено вместе с анимациями
        self.lifecycle.fader = Fader(lambda: self.config.get("ui.window_fade", True) is not False
                                     and self.config.get("ui.animations", "full") != "off")
        self.weather = Weather(config, self.broadcast)
        self.pointer = Pointer()
        # HDMI-CEC: телевизор и приставка управляют друг другом (питание, громкость)
        self.cec = Cec(on_tv_standby=self._cec_tv_standby, on_tv_on=self._cec_tv_on)
        self._bt_scanning = False
        self._power_key_at = 0.0
        self._apk_busy = False
        self._ha_sensors: list = []
        self._ha_sensors_error = ""
        self._cities: list = []
        self._ha_busy = ""
        self._wake_tv_at = 0.0
        self.standby = False   # режим ожидания: ТВ выключен, приложения спят, система — нет
        self.cec.on_wake = self._cec_wake
        self.back_hold = BackHold(self._close_hint, self.close_foreground,
                                  on_cancel=lambda: self.broadcast("toast.hide", {}),
                                  on_tap=self._back_pressed, on_down=self._back_down)
        self._home_at_down = False
        self._display_pending: dict | None = None
        self._display_available: list[str] | None = None
        self._home_lock = asyncio.Lock()
        self.airplay = AirPlayWatcher(self._airplay_start, self._airplay_end)

    # ---------- разрешение экрана ----------
    DISPLAY_CONFIRM_S = 15

    def display_status(self) -> dict:
        pend = self._display_pending
        left = 0
        if pend:
            left = max(0, int(pend["deadline"] - asyncio.get_running_loop().time()))
        return {"resolution": display.normalize(self.config.get("ui.resolution")),
                "available": self._display_available, "pending_s": left,
                "previous": pend["previous"] if pend else None}

    async def _relaunch_ui(self) -> None:
        """После смены режима: лаунчер перезапускается под новый масштаб. Некоторые приложения
        (Plex HTPC) при смене режима экрана сами выходят на передний план — возвращаем лаунчер."""
        fg = self.lifecycle.foreground
        await self._restart_launcher()
        if fg is not None:
            return
        # Plex HTPC несколько раз забирает фокус, пока перестраивается под новый режим —
        # держим лаунчер впереди, пока идёт подтверждение (и не меньше 5 с), иначе OK уходит в Plex
        loop = asyncio.get_running_loop()
        end = loop.time() + 5
        while (loop.time() < end or self._display_pending) and self.lifecycle.foreground is None:
            await asyncio.sleep(0.3)
            found = windows.match(await windows.list_windows(), title=self.lifecycle.launcher_title)
            active = await windows.active_window_id()
            if found and active and int(active, 16) != int(found[-1].wid, 16):
                await windows.activate(found[-1].wid)

    async def _restart_launcher(self) -> None:
        # частая смена разрешения не должна упираться в StartLimitBurst юнита
        await run(["systemctl", "--user", "reset-failed", "home-tv-launcher.service"], timeout=10)
        await run(["systemctl", "--user", "restart", "home-tv-launcher.service"], timeout=20)

    async def display_set(self, res) -> dict:
        if res not in display.MODES:
            raise protocol.ProtocolError("bad_params", "resolution: 720p, 1080p, 1440p или 2160p")
        if self._display_available is None:
            self._display_available = await asyncio.to_thread(display.available)
            # перезапуск менеджера во время подтверждения: сохранённое значение — по факту на экране
            cur = await asyncio.to_thread(display.current)
            if cur and cur != display.normalize(self.config.get("ui.resolution")):
                log.info("разрешение в настройках приведено к текущему: %s", cur)
                self.config.set_ui("resolution", cur)
        if res not in self._display_available:
            raise protocol.ProtocolError("bad_params", "этот режим экран не поддерживает")
        prev = display.normalize(self.config.get("ui.resolution"))
        if res == prev and not self._display_pending:
            return {"status": "unchanged"}
        if self._display_pending:  # повторная смена до подтверждения — откатываться к исходному
            prev = self._display_pending["previous"]
            self._display_pending["task"].cancel()
            if res == prev:  # «Назад» в окне подтверждения — сразу вернуть прежний режим
                self._display_pending = None
                await asyncio.to_thread(display.apply, prev)
                self.config.set_ui("resolution", prev)
                asyncio.create_task(self._relaunch_ui())
                return {"status": "reverted"}
        if not await asyncio.to_thread(display.apply, res):
            raise protocol.ProtocolError("failed", "не удалось включить режим")
        self.config.set_ui("resolution", res)
        loop = asyncio.get_running_loop()
        self._display_pending = {"previous": prev, "deadline": loop.time() + self.DISPLAY_CONFIRM_S,
                                 "task": asyncio.create_task(self._display_revert_later())}
        log.info("разрешение: %s → %s (ждём подтверждения)", prev, res)
        asyncio.create_task(self._relaunch_ui())
        return {"status": "pending", "confirm_s": self.DISPLAY_CONFIRM_S}

    async def _display_revert_later(self) -> None:
        await asyncio.sleep(self.DISPLAY_CONFIRM_S)
        pend, self._display_pending = self._display_pending, None
        if not pend:
            return
        log.warning("разрешение не подтверждено — возвращаю %s", pend["previous"])
        await asyncio.to_thread(display.apply, pend["previous"])
        self.config.set_ui("resolution", pend["previous"])
        await self._relaunch_ui()

    def display_confirm(self) -> dict:
        pend, self._display_pending = self._display_pending, None
        if pend:
            pend["task"].cancel()
            log.info("разрешение %s подтверждено", self.config.get("ui.resolution"))
        return {"status": "confirmed" if pend else "nothing"}

    async def menu_pressed(self) -> dict:
        """«Меню»: в приложении — переключение на предыдущее открытое (повторное нажатие
        возвращает обратно); в лаунчере — его собственное меню (настройки)."""
        async with self._home_lock:
            cur = self.lifecycle.foreground
            if cur is None:
                await self.broadcast("launcher.menu", {})
                return {"action": "launcher_menu"}
            rt = self.lifecycle.runtimes.get(cur)
            if rt and rt.shared_window and ANDROID_TILE in self.registry.apps:
                # в Android «Меню» — его кнопка «Домой»: домашний экран Android (TV Launcher);
                # своей «Домой» у Android нет — она возвращает в лаунчер Home TV
                if cur == ANDROID_TILE and android_front(ANDROID_HOME):
                    return {"action": "none"}
                log.info("Меню в Android (%s): домашний экран Android", cur)
                return await self.lifecycle.launch(self.registry.apps[ANDROID_TILE])
            target = self.lifecycle.previous_app(cur)
            if not target or target == cur or target not in self.registry.apps:
                await self.broadcast("toast", {"message": "Других открытых приложений нет"})
                return {"action": "none"}
            log.info("Меню: %s → %s", cur, target)
            return await self.lifecycle.launch(self.registry.apps[target])

    async def _close_hint(self) -> None:
        """Удержание «Назад» 1 с: подсказка (только когда на экране приложение)."""
        if self.lifecycle.foreground in self.registry.apps:
            await self.broadcast("toast", {"message": "Удерживайте, чтобы закрыть приложение"})

    def _back_down(self) -> None:
        cur = self.lifecycle.foreground
        rt = self.lifecycle.runtimes.get(cur) if cur else None
        self._home_at_down = bool(rt and rt.shared_window and android_front(ANDROID_HOME))

    async def _back_pressed(self) -> None:
        """Короткое «Назад» на домашнем экране Android (TV Launcher) — в наш лаунчер: сам он
        «Назад» не обрабатывает, и из плитки «Android» иначе не выйти. Срабатывает при
        отпускании, если до подсказки удержания не дошло, — иначе удержание («выключить
        Android») не успевало: первое же нажатие уводило в лаунчер."""
        cur = self.lifecycle.foreground
        rt = self.lifecycle.runtimes.get(cur) if cur else None
        if not self._home_at_down or not rt or not rt.shared_window or not android_front(ANDROID_HOME):
            return
        log.info("«Назад» на домашнем экране Android — в лаунчер")
        await self.home_pressed()

    async def close_foreground(self) -> dict:
        """Долгое «Назад»: закрыть приложение на экране и вернуться в лаунчер."""
        async with self._home_lock:
            cur = self.lifecycle.foreground
            if cur is None or cur not in self.registry.apps:
                return {"action": "none"}
            rt = self.lifecycle.runtimes.get(cur)
            if rt and rt.shared_window:
                # любое Android-приложение: выключаем Android целиком, со всеми приложениями
                await self.broadcast("toast", {"message": "Android: выключен"})
                await self.lifecycle.stop_android()
                return {"action": "closed", "app": cur}
            log.info("долгое «Назад»: закрываю %s", cur)
            await self.broadcast("toast", {"message": f"{self.registry.apps[cur].name}: закрыто"})
            await self.lifecycle.stop(self.registry.apps[cur])
            await self.lifecycle.show_launcher()
            return {"action": "closed", "app": cur}

    async def home_pressed(self) -> dict:
        """«Домой»: пауза текущего приложения и лаунчер. Нажатия выполняются по очереди."""
        async with self._home_lock:
            return await self.lifecycle.home()

    def _keep_alive(self) -> list[str]:
        """[apps] keep_alive (YouTube для трансляций), если не выключено в настройках (ui.keep_alive)."""
        if self.config.get("ui.keep_alive", True) is False:
            return []
        return list(self.config.get("apps.keep_alive", []))

    def _autoclose_s(self) -> float:
        """Автозакрытие фоновых: из настроек лаунчера (ui.autoclose_min), иначе из [apps]."""
        ui = self.config.get("ui.autoclose_min")
        if isinstance(ui, int) and not isinstance(ui, bool):
            return 60.0 * ui
        if self.config.get("apps.background_policy", "keep") != "unload":
            return 0.0
        return 60.0 * float(self.config.get("apps.unload_after_min", 0))

    # ---------- аудиовыходы, Bluetooth ----------
    async def devices_state(self) -> dict:
        bt = await devices.bluetooth()
        bt["scanning"] = self._bt_scanning
        return {"outputs": await devices.outputs(), "bluetooth": bt, "wifi": await wifi.state(),
                "audio_auto": self.config.get("ui.audio_auto", True) is not False,
                "ha": self.ha_state(), "android_apps": self.android_state()}

    def ha_state(self) -> dict:
        """Home Assistant и город погоды для настроек (токен не отдаётся — только «задан»)."""
        w = self.weather
        return {
            "url": w.ha_url(),
            "has_token": bool(weathermod.load_secrets().get("home_assistant_token")),
            "status": w.ha_status,
            "outdoor": w.setting("ha_outdoor", "home_assistant.outdoor_entity", ""),
            "indoor": w.setting("ha_indoor", "home_assistant.indoor_entity", ""),
            "indoor_label": w.setting("ha_indoor_label", "home_assistant.indoor_label", "Дома"),
            "place": w.setting("weather_place", "weather.place", ""),
            "sensors": self._ha_sensors,
            "sensors_error": self._ha_sensors_error,
            "cities": self._cities,
            "busy": self._ha_busy,
        }

    async def _apk_install(self, path) -> None:
        async def progress(text: str) -> None:
            await self.broadcast("apk", {"state": "working", "message": text})
            await self.broadcast("toast", {"message": text})

        async def start_android() -> None:
            await run(["systemctl", "--user", "start", "home-tv-android.service"], timeout=60)
            await self.lifecycle._android_thaw()

        try:
            ok, msg = await apk.install(path, start_android, progress)
        except Exception:
            log.exception("APK: ошибка установки")
            ok, msg = False, "ошибка установки"
        finally:
            self._apk_busy = False
        await self.broadcast("apk", {"state": "done" if ok else "error", "message": msg})
        await self.broadcast("toast", {"message": msg})

    async def _weather_now(self) -> None:
        self.weather.reset()
        await self.broadcast("weather", await self.weather.refresh())
        await self.broadcast("devices", await self.devices_state())

    async def _ha_action(self, method: str, params: dict) -> None:
        try:
            if method == "ha.sensors":
                self._ha_busy = "sensors"
                await self.broadcast("devices", await self.devices_state())
                token = weathermod.load_secrets().get("home_assistant_token")
                if not token or not self.weather.ha_url():
                    self._ha_sensors, self._ha_sensors_error = [], "сначала адрес и токен"
                else:
                    try:
                        self._ha_sensors = await asyncio.to_thread(
                            weathermod.fetch_sensors, self.weather.ha_url(), str(token))
                        self._ha_sensors_error = "" if self._ha_sensors else "датчиков температуры нет"
                    except Exception as exc:
                        code = getattr(exc, "code", None)
                        self._ha_sensors = []
                        self._ha_sensors_error = "неверный токен" if code in (401, 403) else "нет связи с Home Assistant"
            elif method == "weather.city":
                self._ha_busy = "cities"
                await self.broadcast("devices", await self.devices_state())
                try:
                    self._cities = await asyncio.to_thread(weathermod.geocode, str(params.get("query", "")))
                    if not self._cities:
                        await self.broadcast("toast", {"message": "Город не найден"})
                except ValueError as exc:
                    await self.broadcast("toast", {"message": str(exc)})
                except Exception:
                    await self.broadcast("toast", {"message": "Поиск города недоступен — нет интернета?"})
        finally:
            self._ha_busy = ""
        await self.broadcast("devices", await self.devices_state())

    async def _audio_auto_apply(self) -> bool:
        outs = await devices.outputs()
        best = devices.pick_auto(outs)
        if best is None or best["default"]:
            return False
        log.info("аудиовыход (авто): %s", best["title"])
        await devices.set_output(best["id"])
        return True

    def _tv_is_off(self) -> bool:
        return self.cec.available and self.cec.tv_power in (POWER_STANDBY, POWER_TO_STANDBY)

    async def wake_tv(self, reason: str) -> None:
        """Включить телевизор (и выйти из ожидания) — кнопка пульта/геймпада при выключенном ТВ."""
        now = time.monotonic()
        # пока идёт попытка включения (до 30 с, телевизор мог ещё засыпать) — не сбивать её;
        # после неудачи следующая кнопка пробует снова сразу
        if (self.cec.turning_on or now - self._wake_tv_at < 1.0
                or self.config.get("ui.wake_tv_on_input", True) is False):
            return
        if not (self.standby or self._tv_is_off()):
            return
        if self.config.get("ui.cec_tv_power", True) is False:
            return
        self._wake_tv_at = now
        log.info("%s при выключенном телевизоре — включаю", reason)
        self.standby = True
        await self.exit_standby(tv_on=True)

    async def input_wake_loop(self, interval: float = 1.0) -> None:
        """Любая кнопка пульта (ввод X) после выключения телевизора — включить его."""
        off_since: float | None = None
        while True:
            await asyncio.sleep(interval)
            try:
                if not (self.standby or self._tv_is_off()):
                    off_since = None
                    continue
                now = time.monotonic()
                if off_since is None:
                    off_since = now
                    continue
                idle = windows.user_idle_s()
                # ввод был позже, чем телевизор погас (+3 с: само нажатие «выключить»,
                # пауза приложения клавишей при уходе в ожидание)
                if idle is not None and idle < (now - off_since) - 3.0:
                    off_since = None
                    await self.wake_tv("кнопка пульта")
            except Exception:
                log.exception("ошибка проверки ввода при выключенном телевизоре")

    # приложения, которые сами понимают геймпад: им клавиши не дублируем
    GAMEPAD_NATIVE = ("steamlink", "retroarch", "kodi", "youtube", "plex")

    async def gamepad_button(self, name: str) -> None:
        if self.standby or self._tv_is_off():
            await self.wake_tv("кнопка геймпада")
            return
        if self.config.get("ui.gamepad_nav", True) is False:
            return
        fg = self.lifecycle.foreground
        if name in ("home", "home_hold"):
            # «домой» — из любого приложения; в играх короткое нажатие — меню игры/Steam
            games = self.config.get("gamepad.home_hold_apps", ["steamlink", "retroarch"])
            if (name == "home") == (fg in games):
                return
            try:
                await self.home_pressed()
            except Exception:
                log.exception("геймпад: ошибка кнопки «домой»")
            return
        native = self.config.get("gamepad.native_apps", list(self.GAMEPAD_NATIVE))
        if fg in native:
            return
        try:
            if name == "home":
                await self.home_pressed()
            elif name == "menu":
                await self.menu_pressed()
            else:
                await inputs.key(name)
        except Exception:
            log.exception("геймпад: ошибка кнопки %s", name)

    async def audio_auto_loop(self, interval: float = 3.0) -> None:
        """Автовыбор выхода: подключили наушники — звук туда, отключили — обратно на телевизор."""
        while True:
            await asyncio.sleep(interval)
            if self.config.get("ui.audio_auto", True) is False:
                continue
            try:
                if await self._audio_auto_apply():
                    await self.broadcast("devices", await self.devices_state())
            except Exception:
                log.exception("ошибка автовыбора аудиовыхода")

    async def _devices_soon(self) -> None:
        """Пока помощник Wi-Fi работает — обновлять настройки (поиск ~5 с, подключение до 25 с)."""
        for _ in range(15):
            await asyncio.sleep(2)
            state = await self.devices_state()
            await self.broadcast("devices", state)
            if not state["wifi"].get("busy") and _ > 1:
                return

    async def wifi_watch(self, interval: float = 15.0) -> None:
        """Кабель выключен, а Wi-Fi пропал дольше 45 с — включить кабель (не остаться без сети)."""
        lost = 0.0
        while True:
            await asyncio.sleep(interval)
            try:
                eth = wifi.wired()
                if not eth or wifi.link_up(eth):
                    lost = 0.0
                    continue
                st = await wifi.state()
                lost = 0.0 if st.get("ip") else lost + interval
                if lost >= 45:
                    log.warning("Wi-Fi пропал при выключенном кабеле — включаю проводную сеть")
                    wifi.ethernet(True)
                    lost = 0.0
            except Exception:
                log.exception("ошибка проверки Wi-Fi")

    async def _bt_action(self, method: str, mac: str | None, on: bool) -> None:
        try:
            if method == "bt.scan":
                if self._bt_scanning:
                    return
                self._bt_scanning = True
                scan = asyncio.create_task(devices.bt_scan(25))
                while not scan.done():
                    await asyncio.sleep(2)
                    await self.broadcast("devices", await self.devices_state())
                self._bt_scanning = False
            elif method == "bt.connect":
                await self.broadcast("toast", {"message": "Bluetooth: подключаю…"})
                ok = await devices.bt_connect(mac)
                await self.broadcast("toast", {"message": "Bluetooth: подключено" if ok else
                                               "Bluetooth: не удалось подключить — устройство в режиме сопряжения?"})
            elif method == "bt.disconnect":
                await devices.bt_disconnect(mac)
            elif method == "bt.forget":
                await devices.bt_forget(mac)
            elif method == "bt.power":
                await devices.bt_power(on)
        except Exception:
            log.exception("Bluetooth: ошибка %s", method)
        finally:
            if method == "bt.scan":
                self._bt_scanning = False
        await self.broadcast("devices", await self.devices_state())

    # ---------- HDMI-CEC ----------
    def _tv_volume(self) -> bool:
        return self.config.get("ui.cec_volume", "box") == "tv" and self.cec.available

    async def _before_suspend(self) -> None:
        """Приставка засыпает сама (пульт, меню питания) — выключить и телевизор."""
        if self.config.get("ui.cec_tv_power", True) is not False and self.cec.available:
            await self.cec.tv_standby()

    async def _cec_wake(self) -> None:
        """Приставка проснулась/загрузилась — включить телевизор на её входе."""
        if self.config.get("ui.cec_tv_power", True) is not False:
            await self.cec.tv_on()

    def _deep_sleep(self) -> bool:
        return self.config.get("ui.sleep_mode", "standby") == "suspend"

    async def enter_standby(self, tv_off: bool) -> None:
        """Ожидание: пауза, все приложения засыпают (заморозка), телевизор гаснет. Система не
        спит — из S3 этот NUC просыпается только кнопкой или сменой входа HDMI, а из ожидания
        приставка готова сразу, как включили телевизор."""
        if self.standby:
            return
        self.standby = True
        log.info("режим ожидания")
        await self.lifecycle.pause_foreground()
        await self.lifecycle.show_launcher()
        await self.lifecycle.freeze_idle(force=True)
        if tv_off and self.config.get("ui.cec_tv_power", True) is not False and self.cec.available:
            await self.cec.tv_standby()

    async def exit_standby(self, tv_on: bool) -> None:
        if not self.standby:
            return
        self.standby = False
        log.info("выход из ожидания")
        if tv_on and self.config.get("ui.cec_tv_power", True) is not False and self.cec.available:
            asyncio.ensure_future(self.cec.tv_on())   # с повторами — не держать кнопку

    async def _sleep(self) -> None:
        """Сон по пульту/меню: ожидание или настоящий сон — по настройке."""
        if not self._deep_sleep():
            await self.enter_standby(tv_off=True)
            return
        await self.lifecycle.pause_foreground()
        await self._before_suspend()
        await asyncio.sleep(0.8)
        await power.perform("suspend", True)

    async def _cec_tv_on(self) -> None:
        """Телевизор включили — выйти из ожидания (он сам уже включён)."""
        await self.exit_standby(tv_on=False)

    async def _cec_tv_standby(self) -> None:
        """Телевизор выключили — приставка в ожидание (или в сон)."""
        if self.config.get("ui.cec_sleep_with_tv", True) is False:
            return
        if not self._deep_sleep():
            await self.enter_standby(tv_off=False)
            return
        log.info("телевизор выключен — сон приставки")
        await self.lifecycle.pause_foreground()
        await asyncio.sleep(1.0)
        try:
            await power.perform("suspend", True)
        except RuntimeError as exc:
            log.warning("сон по выключению телевизора не удался: %s", exc)

    def _auto_standby_s(self) -> float:
        v = self.config.get("ui.auto_standby_min", 0)
        return 60.0 * v if isinstance(v, int) and not isinstance(v, bool) else 0.0

    async def screensaver_loop(self, interval: float = 5.0) -> None:
        """Заставка лаунчера: на экране лаунчер, нет ввода N минут, ничего не играет."""
        shown = False
        while True:
            await asyncio.sleep(interval)
            try:
                v = self.config.get("ui.screensaver_min", 0)
                limit = 60.0 * v if isinstance(v, int) and not isinstance(v, bool) else 0.0
                idle = windows.user_idle_s()
                want = (limit > 0 and not self.standby and self.lifecycle.foreground is None
                        and idle is not None and idle >= limit and not await self.lifecycle.anything_playing())
                if want != shown and (want or (idle is not None and idle < interval * 2) or limit <= 0
                                      or self.lifecycle.foreground is not None):
                    shown = want
                    await self.broadcast("screensaver", {"on": shown})
            except Exception:
                log.exception("ошибка заставки")

    async def auto_standby_loop(self, interval: float = 60.0) -> None:
        """Ожидание по простою: давно не было ввода и ничего не играет."""
        while True:
            await asyncio.sleep(interval)
            try:
                limit = self._auto_standby_s()
                if limit <= 0 or self.standby:
                    continue
                idle = windows.user_idle_s()
                if idle is None or idle < limit:
                    continue
                if await self.lifecycle.anything_playing():
                    continue
                log.info("нет ввода %.0f мин — режим ожидания", idle / 60)
                await self.enter_standby(tv_off=True)
            except Exception:
                log.exception("ошибка автоперехода в ожидание")

    def _freeze_after_s(self) -> float:
        """Сон приложений в фоне (ui.freeze_after_s, секунды; 0 — выкл.)."""
        v = self.config.get("ui.freeze_after_s", 10)
        return float(v) if isinstance(v, int) and not isinstance(v, bool) else 0.0

    def _android_autoclose_s(self) -> float:
        """Выключать Android, если он не используется (ui.android_autoclose_min; 0 — нет)."""
        v = self.config.get("ui.android_autoclose_min", 10)
        return 60.0 * v if isinstance(v, int) and not isinstance(v, bool) else 0.0

    async def _airplay_start(self) -> None:
        await self.lifecycle.pause_foreground()
        tile = self.registry.apps.get("airplay")
        rt = self.lifecycle.runtimes.get("airplay")
        if tile is not None and rt is not None and rt.state.value != "stopped":
            await self.lifecycle.stop(tile)  # информационный экран не должен закрывать видео
        await self.broadcast("toast", {"message": "AirPlay: повтор экрана"})
        await self.broadcast("airplay", {"active": True})

    async def _airplay_end(self) -> None:
        await self.broadcast("airplay", {"active": False})
        if not self.lifecycle.foreground:
            await self.lifecycle.show_launcher()

    async def airplay_loop(self, interval: float = 2.0) -> None:
        if not self.config.get("airplay.enabled", False):
            return
        while True:
            await asyncio.sleep(interval)
            try:
                await self.airplay.poll()
            except Exception:
                log.exception("ошибка наблюдения за AirPlay")

    # ---------- события ----------
    async def broadcast(self, name: str, data: dict) -> None:
        frame = protocol.encode(protocol.event(name, data))
        for writer in list(self.clients):
            try:
                writer.write(frame)
                await asyncio.wait_for(writer.drain(), 2)
            except (ConnectionError, asyncio.TimeoutError, RuntimeError):
                self.clients.discard(writer)

    # ---------- методы ----------
    def _app(self, params: dict) -> Any:
        app_id = params.get("id")
        if not isinstance(app_id, str) or app_id not in self.registry.apps:
            raise protocol.ProtocolError("not_found", "приложение не найдено")
        return self.registry.apps[app_id]

    def _installed_set(self) -> frozenset[str]:
        return frozenset(m.id for m in self.registry.apps.values() if is_installed(m))

    async def _watch_installed(self, interval: float = 5.0) -> None:
        """Установили/удалили приложение (в т.ч. в Android — метки появляются позже) —
        лаунчер перечитывает список, иначе плитка так и остаётся «не установлено»."""
        seen = self._installed_set()
        self._android_marks = frozenset(a["pkg"] for a in android_apps.installed())
        while True:
            await asyncio.sleep(interval)
            try:
                marks = frozenset(a["pkg"] for a in android_apps.installed())
                if marks != self._android_marks:   # поставили/удалили Android-приложение
                    self._android_marks = marks
                    self.registry.scan()
                now = self._installed_set()
            except Exception:
                log.exception("проверка установленных приложений")
                continue
            if now != seen:
                seen = now
                await self.broadcast("apps.changed", {})

    def _android_visible(self, m) -> bool:
        """Плитки Android: ui.android_tiles — выбранные пакеты; без настройки — готовые модули."""
        pkg = android_apps.package_of(m)
        if not pkg:
            return True
        sel = self.config.get("ui.android_tiles")
        if isinstance(sel, list):
            return pkg in sel
        return not m.install.get("auto")

    def android_state(self) -> list[dict]:
        """Установленные Android-приложения и показаны ли их плитки (для настроек)."""
        shown = {android_apps.package_of(m) for m in self.registry.apps.values() if self._android_visible(m)}
        return [dict(a, shown=a["pkg"] in shown) for a in android_apps.installed()]

    def apps_list(self) -> list[dict]:
        order = self.config.get("ui.order", [])
        hidden = self.config.get("ui.hidden", [])
        items = []
        apps = [m for m in self.registry.ordered(order, hidden) if self._android_visible(m)]
        # плитка «Android» всегда последней — при любой перестановке плиток
        apps = [m for m in apps if m.id != ANDROID_TILE] + [m for m in apps if m.id == ANDROID_TILE]
        for m in apps:
            rt = self.lifecycle.runtimes.get(m.id)
            item = m.public()
            item["installed"] = is_installed(m)
            item["state"] = rt.state.value if rt else "stopped"
            item["audio"] = bool(rt and rt.audio_playing)
            item["error"] = rt.last_error if rt else ""
            items.append(item)
        return items

    async def network_status(self) -> dict:
        code, out = await run(["ip", "-j", "-4", "addr", "show", "scope", "global"])
        addrs = []
        if code == 0:
            try:
                for iface in json.loads(out):
                    for a in iface.get("addr_info", []):
                        addrs.append({"iface": iface.get("ifname"), "ip": a.get("local")})
            except json.JSONDecodeError:
                pass
        code, _ = await run(["ip", "route", "get", "1.1.1.1"])
        return {"online": bool(addrs), "gateway": code == 0, "addresses": addrs, "hostname": socket.gethostname()}

    async def dispatch(self, method: str, params: dict) -> Any:
        if method == "hello":
            return {"version": __version__, "protocol": protocol.PROTOCOL_VERSION}
        if method == "apps.list":
            return {"apps": self.apps_list(), "errors": self.registry.errors}
        if method == "registry.rescan":
            self.registry.scan()
            await self.broadcast("apps.changed", {})
            return {"count": len(self.registry.apps)}
        if method == "app.launch":
            return await self.lifecycle.launch(self._app(params))
        if method == "app.stop":
            return await self.lifecycle.stop(self._app(params))
        if method == "menu":
            return await self.menu_pressed()
        if method == "home":
            return await self.home_pressed()
        if method == "app.close_foreground":
            return await self.close_foreground()
        if method == "status":
            return {
                "foreground": self.lifecycle.foreground,
                "display": self.display_status(),
                "audio": await audio.get_volume(),
                "network": await self.network_status(),
            }
        if method == "devices.get":
            return await self.devices_state()
        if method == "audio.output":
            try:
                if params.get("id") == 0:   # «Авто»
                    self.config.set_ui("audio_auto", True)
                    await self._audio_auto_apply()
                else:
                    await devices.set_output(params.get("id"))
                    self.config.set_ui("audio_auto", False)   # выбрали руками — не перебивать
            except ValueError as exc:
                raise protocol.ProtocolError("bad_params", str(exc)) from None
            await self.broadcast("devices", await self.devices_state())
            return {"ok": True}
        if method in ("bt.scan", "bt.connect", "bt.disconnect", "bt.forget", "bt.power"):
            mac = params.get("mac")
            if method != "bt.scan" and method != "bt.power":
                try:
                    devices._mac(mac)
                except ValueError as exc:
                    raise protocol.ProtocolError("bad_params", str(exc)) from None
            asyncio.create_task(self._bt_action(method, mac, bool(params.get("on", True))))
            return {"ok": True}
        if method in ("wifi.scan", "wifi.connect", "wifi.forget", "wifi.ethernet"):
            try:
                if method == "wifi.scan":
                    wifi.scan()
                elif method == "wifi.forget":
                    wifi.forget()
                elif method == "wifi.ethernet":
                    on = params.get("on")
                    if not isinstance(on, bool):
                        raise ValueError("on: true/false")
                    wifi.ethernet(on)
                else:
                    wifi.connect(str(params.get("ssid", "")), str(params.get("psk") or ""))
            except ValueError as exc:
                raise protocol.ProtocolError("bad_params", str(exc)) from None
            except OSError as exc:
                raise protocol.ProtocolError("wifi_failed", str(exc)) from None
            asyncio.create_task(self._devices_soon())
            return {"ok": True}
        if method == "volume.change":
            delta = params.get("delta", self.config.get("audio.volume_step", 5))
            if not isinstance(delta, int) or abs(delta) > 50:
                raise protocol.ProtocolError("bad_params", "delta: целое от -50 до 50")
            if self._tv_volume():
                # громкость телевизора по HDMI-CEC: шаг пульта = одно нажатие на пульте ТВ
                for _ in range(max(1, abs(delta) // 5)):
                    await self.cec.tv_key(VOLUME_UP if delta > 0 else VOLUME_DOWN)
                return dict(await audio.get_volume(), target="tv")
            result = await audio.change_volume(delta)
            await self.broadcast("audio", result)
            return result
        if method == "volume.set":
            value = params.get("value")
            if not isinstance(value, int):
                raise protocol.ProtocolError("bad_params", "value: целое 0..100")
            result = await audio.set_volume(value)
            await self.broadcast("audio", result)
            return result
        if method == "volume.mute":
            if self._tv_volume():
                await self.cec.tv_key(MUTE)
                return dict(await audio.get_volume(), target="tv")
            result = await audio.toggle_mute()
            await self.broadcast("audio", result)
            return result
        if method == "power":
            try:
                if params.get("action") == "suspend":
                    await self._sleep()
                    return {"ok": True}
                await power.perform(str(params.get("action")), bool(params.get("confirm", False)))
            except PermissionError as exc:
                raise protocol.ProtocolError("confirm_required", str(exc)) from None
            except (ValueError, RuntimeError) as exc:
                raise protocol.ProtocolError("power_failed", str(exc)) from None
            return {"ok": True}
        if method in ("ha.set", "ha.token", "ha.sensors", "weather.city", "weather.set_city"):
            try:
                if method == "ha.set":
                    key = str(params.get("key"))
                    if key not in ("ha_url", "ha_outdoor", "ha_indoor", "ha_indoor_label"):
                        raise ValueError("недопустимая настройка")
                    value = params.get("value")
                    if key == "ha_url" and isinstance(value, str):
                        value = value.strip().rstrip("/")
                        if value and "://" not in value:
                            value = "http://" + value
                        if value and not re.search(r":\d+$", value.split("://", 1)[1].split("/")[0]):
                            value += ":8123"   # порт Home Assistant по умолчанию
                    self.config.set_ui(key, value)
                elif method == "ha.token":
                    weathermod.save_token(str(params.get("token", "")))
                    log.info("Home Assistant: токен %s", "сохранён" if params.get("token") else "удалён")
                elif method == "weather.set_city":
                    i = params.get("index")
                    if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(self._cities):
                        raise ValueError("нет такого города")
                    c = self._cities[i]
                    self.config.set_ui("weather_place", c["name"])
                    self.config.set_ui("weather_lat", c["lat"])
                    self.config.set_ui("weather_lon", c["lon"])
                    self._cities = []
                else:
                    asyncio.create_task(self._ha_action(method, params))
                    return {"ok": True}
            except ValueError as exc:
                raise protocol.ProtocolError("bad_params", str(exc)) from None
            except OSError as exc:
                raise protocol.ProtocolError("save_failed", str(exc)) from None
            if method != "ha.set" or params.get("key") != "ha_indoor_label":
                self._ha_sensors = self._ha_sensors if method == "ha.set" else []
            asyncio.create_task(self._weather_now())
            return {"ok": True}
        if method == "android.install":
            if self._apk_busy:
                raise protocol.ProtocolError("busy", "уже идёт установка — дождитесь её")
            try:
                path = apk.check_path(str(params.get("path", "")))
            except ValueError as exc:
                raise protocol.ProtocolError("bad_params", str(exc)) from None
            self._apk_busy = True
            asyncio.create_task(self._apk_install(path))
            return {"ok": True}
        if method == "weather.get":
            return self.weather.data
        if method == "power.key":
            # удержание кнопки повторяет нажатие (автоповтор X) — не мигать ожиданием
            now = time.monotonic()
            if now - self._power_key_at < 1.5:
                self._power_key_at = now
                return {"action": "ignored"}
            self._power_key_at = now
            # Кнопка Power пульта — одно нажатие: телевизор и приставка вместе.
            # Работает — ожидание (ТВ выключается по CEC, приложения засыпают);
            # в ожидании — включить ТВ на входе приставки. В режиме «глубокий сон» — сон S3.
            tv_off = self.cec.available and self.cec.tv_power in (POWER_STANDBY, POWER_TO_STANDBY)
            if self.standby or tv_off:
                # телевизор выключен (в т.ч. своим пультом) — включить его на входе приставки
                self.standby = True
                self._wake_tv_at = time.monotonic()
                await self.exit_standby(tv_on=True)
                return {"action": "wake"}
            try:
                await self._sleep()
            except RuntimeError as exc:
                raise protocol.ProtocolError("power_failed", str(exc)) from None
            return {"action": "suspend" if self._deep_sleep() else "standby"}
        if method == "input.key":
            name = params.get("key")
            if name == "playpause":
                return {"ok": await self.play_pause()}
            if name == "home":
                return await self.home_pressed()
            if name == "menu":
                return await self.menu_pressed()
            try:
                return {"ok": await inputs.key(str(name))}
            except ValueError as exc:
                raise protocol.ProtocolError("bad_params", str(exc)) from None
        if method in ("input.pointer", "input.click", "input.scroll"):
            try:
                if method == "input.pointer":
                    await self.pointer.move(params.get("dx"), params.get("dy"))
                elif method == "input.click":
                    await self.pointer.click(params.get("button", "left"))
                else:
                    await self.pointer.scroll(params.get("dy"))
            except ValueError as exc:
                raise protocol.ProtocolError("bad_params", str(exc)) from None
            return {"ok": True}
        if method == "input.text":
            try:
                return {"ok": await inputs.type_text(params.get("text"))}
            except ValueError as exc:
                raise protocol.ProtocolError("bad_params", str(exc)) from None
        if method == "pairing.show":
            # веб-пульт просит показать PIN/QR на ТВ (поверх любого приложения, без смены фокуса)
            pin, url, qr = params.get("pin", ""), params.get("url", ""), params.get("qr", [])
            ttl = params.get("ttl", 120)
            if not (isinstance(pin, str) and len(pin) <= 8 and pin.isdigit() or pin == ""):
                raise protocol.ProtocolError("bad_params", "pin")
            if not (isinstance(url, str) and len(url) <= 200 and isinstance(qr, list) and len(qr) <= 200
                    and all(isinstance(r, str) and len(r) <= 200 and set(r) <= {"0", "1"} for r in qr)
                    and isinstance(ttl, int) and 0 < ttl <= 600):
                raise protocol.ProtocolError("bad_params", "url/qr/ttl")
            await self.broadcast("pairing", {"pin": pin, "url": url, "qr": qr, "ttl": ttl})
            return {"ok": True}
        if method == "pairing.hide":
            await self.broadcast("pairing.hide", {})
            return {"ok": True}
        if method == "webremote.show":
            # пункт «Веб-пульт» в настройках лаунчера: процесс веб-пульта ответит pairing.show
            await self.broadcast("webremote.show", {})
            return {"ok": True}
        if method == "ui.get":
            return self.config.get("ui", {})
        if method == "display.set":
            return await self.display_set(params.get("resolution"))
        if method == "display.confirm":
            return self.display_confirm()
        if method == "ui.set":
            if params.get("key") == "resolution":
                raise protocol.ProtocolError("bad_params", "разрешение меняется через display.set")
            try:
                self.config.set_ui(str(params.get("key")), params.get("value"))
            except ValueError as exc:
                raise protocol.ProtocolError("bad_params", str(exc)) from None
            await self.broadcast("ui.changed", self.config.get("ui", {}))
            if params.get("key") in ("order", "hidden", "android_tiles"):
                await self.broadcast("apps.changed", {})
            if params.get("key") == "autoclose_min":
                self.lifecycle.unload_after_s = self._autoclose_s()
            if params.get("key") == "android_autoclose_min":
                self.lifecycle.android_off_after_s = self._android_autoclose_s()
            if params.get("key") == "freeze_after_s":
                self.lifecycle.freeze_after_s = self._freeze_after_s()
            if params.get("key") == "keep_alive":
                self.lifecycle.keep_alive = set(self._keep_alive())
            if params.get("key") == "max_apps":
                self.lifecycle.max_apps = int(params["value"])
            return self.config.get("ui", {})
        if method == "apps.stop_all":
            if self.lifecycle.open_apps():
                await self.broadcast("toast", {"message": "Закрываю приложения…"})
            stopped = await self.lifecycle.stop_all()
            await self.broadcast("toast", {"message": f"Закрыто приложений: {len(stopped)}" if stopped
                                           else "Открытых приложений нет"})
            return {"stopped": stopped}
        raise protocol.ProtocolError("unknown_method", f"неизвестный метод {method}")

    async def play_pause(self) -> bool:
        app_id = self.lifecycle.foreground
        rt = self.lifecycle.runtimes.get(app_id) if app_id else None
        if rt is None:
            return False
        try:
            if await get_adapter(rt.manifest.adapter).play_pause(rt):
                return True
        except Exception:
            log.exception("адаптер %s: ошибка play_pause", rt.manifest.adapter)
        return await inputs.raw_key("space")

    # ---------- соединения ----------
    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        sock = writer.get_extra_info("socket")
        try:
            creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            uid = int.from_bytes(creds[4:8], sys.byteorder)
        except OSError:
            uid = -1
        if uid != os.getuid():
            writer.close()
            return
        self.clients.add(writer)
        try:
            while True:
                try:
                    line = await reader.readuntil(b"\n")
                except asyncio.LimitOverrunError:
                    writer.write(protocol.encode(protocol.error(None, "frame_too_large", "слишком большой кадр")))
                    break
                except asyncio.IncompleteReadError:
                    break
                req_id = None
                try:
                    msg = protocol.decode(line)
                    req_id, method, params = protocol.parse_request(msg)
                    result = await self.dispatch(method, params)
                    reply = protocol.response(req_id, result)
                except protocol.ProtocolError as exc:
                    reply = protocol.error(req_id, exc.code, exc.message)
                except Exception:
                    log.exception("ошибка обработки запроса")
                    reply = protocol.error(req_id, "internal", "внутренняя ошибка")
                writer.write(protocol.encode(reply))
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            self.clients.discard(writer)
            writer.close()

    async def serve(self) -> None:
        path = protocol.socket_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        if path.exists() or path.is_symlink():
            if not stat.S_ISSOCK(path.lstat().st_mode):
                raise SystemExit(f"{path} существует и не является сокетом")
            path.unlink()
        old = os.umask(0o177)
        try:
            server = await asyncio.start_unix_server(self.handle, path=str(path), limit=protocol.MAX_FRAME_BYTES)
        finally:
            os.umask(old)
        os.chmod(path, 0o600)
        log.info("TV Manager %s слушает %s, модулей: %d, отклонено: %d",
                 __version__, path, len(self.registry.apps), len(self.registry.errors))
        try:
            self._display_available = await asyncio.to_thread(display.available)
        except Exception:
            log.exception("не удалось прочитать режимы экрана")
        try:
            await self.lifecycle.fader.restore()
        except Exception:
            log.exception("не удалось восстановить яркость")
        try:
            # сон в фоне: прошлый запуск менеджера мог оставить приложения/Android замороженными
            n = freeze.thaw_all_apps(os.getuid())
            if n:
                log.info("разбужено приложений после перезапуска: %d", n)
            cg = freeze.android_cgroup()
            if cg and freeze.is_frozen(cg):
                self.lifecycle.android_frozen = True
                await self.lifecycle._android_thaw()
        except Exception:
            log.exception("не удалось разбудить приложения")
        try:
            await self.lifecycle.adopt_running(list(self.registry.apps.values()))
        except Exception:
            log.exception("ошибка подхвата запущенных приложений")
        asyncio.create_task(self.lifecycle.monitor())
        asyncio.create_task(self._watch_installed())
        self.back_hold.start()
        asyncio.create_task(self.weather.loop())
        asyncio.create_task(self.airplay_loop())
        asyncio.create_task(self.cec.loop())
        asyncio.create_task(self.auto_standby_loop())
        asyncio.create_task(self.screensaver_loop())
        asyncio.create_task(self.wifi_watch())
        asyncio.create_task(self.audio_auto_loop())
        asyncio.create_task(self.input_wake_loop())
        self.gamepads = Gamepads(self.gamepad_button)
        asyncio.create_task(self.gamepads.loop())
        async with server:
            await server.serve_forever()


def main() -> None:
    logging.basicConfig(level=os.environ.get("HOME_TV_LOG", "INFO"),
                        format="%(levelname)s %(name)s: %(message)s")
    manager = Manager(Config.load())
    try:
        asyncio.run(manager.serve())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
