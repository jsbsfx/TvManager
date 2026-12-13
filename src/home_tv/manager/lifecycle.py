"""Жизненный цикл приложений: запуск, фокус, фон, остановка, сбои.

Состояния: stopped → starting → foreground ⇄ background → stopped | failed.
(running — процесс жив, но окно ещё не определено/не на переднем плане.)
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Awaitable, Callable

from ..manifest import Manifest
from . import audio, freeze, windows
from .adapters import get_adapter
from .proc import run
from .proc import descendants, flatpak_app_id, flatpak_pids, pid_alive, pid_owned, pids_by_cmdline

ANDROID_SERVICE = "home-tv-android.service"  # общий Android (окно cage) всех Android-плиток

log = logging.getLogger(__name__)


class State(str, Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    FOREGROUND = "foreground"
    BACKGROUND = "background"
    FAILED = "failed"


@dataclass
class AppRuntime:
    manifest: Manifest
    state: State = State.STOPPED
    proc: asyncio.subprocess.Process | None = None
    pid: int | None = None
    window_id: str | None = None
    user_stopped: bool = False
    crashes: int = 0
    last_error: str = ""
    started_at: float = 0.0
    muted_by_manager: bool = False
    audio_playing: bool = False  # из приложения сейчас идёт звук (значок на плитке)
    background_since: float | None = None  # monotonic: когда ушло в фон
    last_playback: str = ""  # статус MPRIS при прошлом опросе в фоне
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    known_pids: set[int] = field(default_factory=set)
    frozen: bool = False  # «сон в фоне»: cgroup приложения заморожена
    no_sleep: bool = False  # морозить нечего (нет отдельной cgroup) — до перезапуска приложения

    @property
    def shared_window(self) -> bool:
        """Окно общее для нескольких плиток (Android/Waydroid): его существование не значит,
        что открыто именно это приложение; его нельзя закрывать при остановке плитки."""
        return self.manifest.window.get("shared") is True

    @property
    def flatpak_id(self) -> str | None:
        return flatpak_app_id(self.manifest.launch)

    def all_pids(self) -> set[int]:
        pids = set(self.known_pids)
        if self.pid and pid_alive(self.pid):
            pids |= descendants(self.pid)
        if self.flatpak_id:
            pids |= flatpak_pids(self.flatpak_id)
        if self.manifest.process_match:
            pids |= pids_by_cmdline(self.manifest.process_match)
        self.known_pids = {p for p in pids if pid_owned(p)}
        return self.known_pids

    def public(self) -> dict:
        return {"id": self.manifest.id, "state": self.state.value, "error": self.last_error,
                "audio": self.audio_playing}


def expand_arg(arg: str) -> str:
    """~ в начале аргумента или после '=' (--command=~/x) → домашний каталог."""
    if arg.startswith("-") and "=~" in arg:
        opt, val = arg.split("=", 1)
        return f"{opt}={os.path.expanduser(val)}"
    return os.path.expanduser(arg)


Emit = Callable[[str, dict], Awaitable[None]]


def _raise_nofile() -> None:
    """Приложениям — лимит открытых файлов до системного максимума (а не 1024): Kodi 21
    теряет дескрипторы «заборов» видеокарты (sync_file) и за минуты упирался в 1024 —
    ошибки рендера, отказ JSON-RPC."""
    import resource
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft < hard:
        resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))


class Lifecycle:
    def __init__(self, emit: Emit, window_timeout: float = 45.0, stop_timeout: float = 8.0,
                 crash_retries: int = 2, launcher_title: str = "^Home TV$",
                 unload_after_s: float = 0.0, keep_alive: list[str] | None = None,
                 wake_on_play: bool = True, max_apps: int = 0):
        self.emit = emit
        self.window_timeout = window_timeout
        self.stop_timeout = stop_timeout
        self.crash_retries = crash_retries
        self.launcher_title = launcher_title
        self.unload_after_s = unload_after_s  # 0 — не выгружать
        self.android_off_after_s = 0.0  # Android не используется дольше — выключить целиком (0 — нет)
        self.freeze_after_s = 0.0  # «сон»: заморозить приложение через столько секунд в фоне (0 — нет)
        self.android_frozen = False
        # очередь заявок root-службе home-tv-waydroid-stop (тот же каталог, что у плиток Android)
        self._orphan_since: float | None = None
        self._orphan_checked = 0.0
        self.android_queue = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "home-tv" / "android-stop"
        self.keep_alive = set(keep_alive or [])
        self.wake_on_play_enabled = wake_on_play
        self.max_apps = max_apps  # сколько приложений держать открытыми (0 — без ограничения)
        self.runtimes: dict[str, AppRuntime] = {}
        self.foreground: str | None = None  # None = лаунчер
        self.recent: list[str] = []  # недавно бывшие на экране приложения, первое — последнее
        self.fader = None  # fade.Fader: затемнение при переключении окон (задаёт сервис)

    def runtime(self, manifest: Manifest) -> AppRuntime:
        rt = self.runtimes.get(manifest.id)
        if rt is None:
            rt = self.runtimes[manifest.id] = AppRuntime(manifest)
        else:
            rt.manifest = manifest
        return rt

    async def _set(self, rt: AppRuntime, state: State, error: str = "") -> None:
        rt.state = state
        rt.last_error = error
        await self.emit("app.state", rt.public())
        if rt.shared_window and state in (State.STOPPED, State.FAILED):
            asyncio.ensure_future(self._android_off_if_idle())

    async def _android_off_if_idle(self, grace_s: float = 3.0) -> None:
        """Закрыли последнее Android-приложение (удержанием «Назад» или вышли «Назад») —
        выключаем Android целиком: в фоне не висит, в окне не остаётся застывший кадр.
        Пауза — на случай переключения на другую Android-плитку."""
        await asyncio.sleep(grace_s)
        if self._shared_open():
            return
        log.info("Android-приложений не осталось — выключаю Android")
        await self._android_thaw()
        await run(["systemctl", "--user", "stop", ANDROID_SERVICE], timeout=30)

    # ---------- запуск ----------
    async def launch(self, manifest: Manifest) -> dict:
        rt = self.runtime(manifest)
        if rt.lock.locked():
            return {"status": "already_starting"}
        async with rt.lock:
            await self.thaw(rt)  # спящее приложение (или Android для новой Android-плитки)
            if rt.state in (State.RUNNING, State.BACKGROUND, State.FOREGROUND) and rt.all_pids():
                await self.bring_to_front(rt)
                return {"status": "focused"}
            # окно могло пережить процесс-обёртку (Flatpak/Electron); общее окно — не признак
            existing = None if rt.shared_window else await self._find_window(rt)
            if existing:
                rt.window_id = existing.wid
                # PID окна из Flatpak — из namespace песочницы, на хосте он чужой
                if not rt.flatpak_id and pid_owned(existing.pid):
                    rt.known_pids.add(existing.pid)
                await self.bring_to_front(rt)
                return {"status": "focused"}
            await self.pause_foreground()
            if self.max_apps > 0:
                asyncio.create_task(self.enforce_limit(manifest.id))
            rt.user_stopped = False
            await self._spawn(rt)
        return {"status": "started" if rt.state != State.FAILED else "failed", "error": rt.last_error}

    async def _spawn(self, rt: AppRuntime) -> None:
        await self._set(rt, State.STARTING)
        env = os.environ.copy()
        env.update({k: str(v) for k, v in rt.manifest.window.get("env", {}).items()})
        try:
            proc = await asyncio.create_subprocess_exec(
                *[expand_arg(a) for a in rt.manifest.launch],
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
                env=env,
                preexec_fn=_raise_nofile,
            )
        except (FileNotFoundError, PermissionError) as exc:
            await self._set(rt, State.FAILED, f"не удалось запустить: {exc.strerror or exc}")
            return
        rt.proc = proc
        rt.pid = proc.pid
        rt.known_pids = {proc.pid}
        rt.frozen = rt.no_sleep = False
        rt.started_at = time.monotonic()
        asyncio.create_task(self._watch(rt, proc))
        win = await self._wait_window(rt)
        if win is None:
            if rt.all_pids():
                await self._set(rt, State.RUNNING, "окно не найдено за отведённое время")
            # иначе _watch уже обработал завершение
            return
        rt.window_id = win.wid
        # новое окно оконный менеджер уже показал сам — затемнять поздно
        await self.bring_to_front(rt, fade=False)

    async def _find_window(self, rt: AppRuntime) -> windows.Window | None:
        wcfg = rt.manifest.window
        if not wcfg.get("wm_class") and not wcfg.get("title") and not rt.known_pids:
            return None
        found = windows.match(await windows.list_windows(), wcfg.get("wm_class"), wcfg.get("title"),
                              rt.all_pids() if not wcfg.get("wm_class") else None)
        return found[-1] if found else None

    async def _wait_window(self, rt: AppRuntime) -> windows.Window | None:
        deadline = time.monotonic() + float(rt.manifest.window.get("timeout_s", self.window_timeout))
        while time.monotonic() < deadline:
            if rt.state == State.FAILED or rt.user_stopped:
                return None
            win = await self._find_window(rt)
            if win:
                return win
            await asyncio.sleep(0.4)
        return None

    async def _watch(self, rt: AppRuntime, proc: asyncio.subprocess.Process) -> None:
        code = await proc.wait()
        if rt.proc is not proc:
            return
        await asyncio.sleep(1.0)
        if rt.all_pids() or (not rt.shared_window and await self._find_window(rt)):
            return  # дочерние процессы/окно живы (обёртка завершилась) — следит монитор
        await self._handle_exit(rt, code)

    async def _handle_exit(self, rt: AppRuntime, code: int | None) -> None:
        was_foreground = self.foreground == rt.manifest.id
        rt.proc = None
        rt.pid = None
        rt.window_id = None
        if was_foreground:
            self.foreground = None
            await self.show_launcher()
        if rt.user_stopped or code == 0:
            await self._set(rt, State.STOPPED)
            return
        rt.crashes += 1
        quick = time.monotonic() - rt.started_at < 20
        if quick and rt.crashes <= self.crash_retries:
            delay = 2 ** rt.crashes
            log.warning("%s завершился с кодом %s при запуске, повтор через %s с", rt.manifest.id, code, delay)
            await self._set(rt, State.FAILED, f"сбой при запуске (код {code}), повтор…")
            await asyncio.sleep(delay)
            if not rt.user_stopped:
                await self._spawn(rt)
            return
        await self._set(rt, State.FAILED, f"приложение завершилось с ошибкой (код {code})")

    # ---------- фокус ----------
    async def bring_to_front(self, rt: AppRuntime, fade: bool = True) -> None:
        fading = fade and self.fader is not None and self.foreground != rt.manifest.id
        await self.thaw(rt)
        t0 = t1 = time.monotonic()
        try:
            # пауза (может занять секунду) — пока старое окно ещё видно; темно только на смену окна
            if self.foreground and self.foreground != rt.manifest.id:
                await self.pause_foreground()
            if not rt.window_id or not any(w.wid == rt.window_id for w in await windows.list_windows()):
                win = await self._find_window(rt)
                rt.window_id = win.wid if win else None
            if rt.shared_window and rt.pid and pid_alive(rt.pid):
                # общее окно Android: плитка выводит своё приложение вперёд внутри Android
                try:
                    os.kill(rt.pid, signal.SIGUSR1)
                except (ProcessLookupError, PermissionError):
                    pass
            t1 = time.monotonic()
            if fading:
                await self.fader.out()
            if rt.window_id:
                if rt.manifest.window.get("fullscreen", True):
                    await windows.fullscreen(rt.window_id)
                await windows.activate(rt.window_id)
        finally:
            if fading:
                await self.fader.into()
                log.info("переключение на %s: пауза %.2f с, смена окна %.2f с",
                         rt.manifest.id, t1 - t0, time.monotonic() - t1)
        if rt.muted_by_manager or rt.shared_window:
            # у общего окна (Android) звук общий: его мог заглушить уход в фон другой плитки
            await audio.mute_streams(rt.all_pids(), False, rt.manifest.media_match)
            rt.muted_by_manager = False
        self.foreground = rt.manifest.id
        self.recent = [rt.manifest.id] + [x for x in self.recent if x != rt.manifest.id][:19]
        rt.background_since = None
        rt.crashes = 0
        await self._set(rt, State.FOREGROUND)

    async def pause_foreground(self) -> dict:
        """Уводит текущее приложение в фон: подтверждённая пауза, иначе глушение звука."""
        app_id = self.foreground
        if not app_id:
            return {"paused": None}
        rt = self.runtimes.get(app_id)
        self.foreground = None
        if rt is None or rt.state != State.FOREGROUND:
            return {"paused": None}
        adapter = get_adapter(rt.manifest.adapter)
        paused = False
        if "pause" in rt.manifest.capabilities:
            try:
                paused = await adapter.pause(rt)
            except Exception:  # адаптер не должен ронять менеджер
                log.exception("адаптер %s: ошибка pause", rt.manifest.adapter)
        if not paused and rt.manifest.pause_key and "pause" in rt.manifest.capabilities:
            # приложение без MPRIS (Plex HTPC): клавиша явной паузы — повтор не запустит видео
            if not rt.window_id:
                win = await self._find_window(rt)
                rt.window_id = win.wid if win else None
            if rt.window_id:
                paused = await windows.send_key(rt.window_id, rt.manifest.pause_key)
        if not paused and not (self.freeze_after_s > 0 and self._freezable(rt)):
            # уснёт через freeze_after_s и замолчит сам; глушим только тех, кто не засыпает
            n = await audio.mute_streams(rt.all_pids(), True, rt.manifest.media_match)
            rt.muted_by_manager = n > 0
        rt.background_since = time.monotonic()
        rt.last_playback = "Paused" if paused else ""
        await self._set(rt, State.BACKGROUND)
        if 0 < self.freeze_after_s <= 1:   # «сразу» — не ждать монитора
            asyncio.get_running_loop().call_later(1.2, lambda: asyncio.ensure_future(self.freeze_idle()))
        return {"paused": paused, "muted": rt.muted_by_manager}

    async def show_launcher(self) -> None:
        found = windows.match(await windows.list_windows(), title=self.launcher_title)
        if found:
            await windows.activate(found[0].wid)
        await self.emit("launcher.show", {})

    def previous_app(self, current: str | None) -> str | None:
        """Приложение, бывшее на экране до `current` (и ещё открытое), иначе само `current`."""
        open_states = (State.BACKGROUND, State.FOREGROUND, State.RUNNING)
        alive = [x for x in self.recent if x in self.runtimes and self.runtimes[x].state in open_states]
        # После перезапуска менеджера история пуста — добавляем подхваченные окна,
        # самые недавно ушедшие в фон первыми
        rest = sorted((rt for x, rt in self.runtimes.items() if x not in alive and rt.state in open_states),
                      key=lambda rt: -(rt.background_since or 0))
        alive += [rt.manifest.id for rt in rest]
        for x in alive:
            if x != current:
                return x
        return current if current in alive else None

    async def home(self) -> dict:
        fading = self.fader is not None and self.foreground is not None
        try:
            result = await self.pause_foreground()
            if fading:
                await self.fader.out()
            await self.show_launcher()
        finally:
            if fading:
                await self.fader.into()
        return result

    # ---------- остановка ----------
    async def stop(self, manifest: Manifest) -> dict:
        rt = self.runtime(manifest)
        rt.user_stopped = True
        await self.thaw(rt)  # спящее приложение не обработает закрытие окна
        pids = rt.all_pids()
        if rt.shared_window:
            # общее окно не закрываем: SIGUSR2 плитке — она просит root-службу закрыть
            # приложение в Android (am force-stop) и уводит Android на рабочий стол
            for p in pids:
                try:
                    os.kill(p, signal.SIGUSR2)
                except (ProcessLookupError, PermissionError):
                    pass
        else:
            if not rt.window_id:
                win = await self._find_window(rt)
                rt.window_id = win.wid if win else None
            if rt.window_id:
                await windows.close(rt.window_id)
        deadline = time.monotonic() + self.stop_timeout
        while time.monotonic() < deadline and any(pid_alive(p) for p in pids):
            await asyncio.sleep(0.3)
        if rt.flatpak_id and any(pid_alive(p) for p in pids):
            await run(["flatpak", "kill", rt.flatpak_id], timeout=10)
            await asyncio.sleep(1.0)
        for sig in (signal.SIGTERM, signal.SIGKILL):
            alive = [p for p in pids if pid_alive(p) and pid_owned(p)]
            if not alive:
                break
            for p in alive:
                try:
                    os.kill(p, sig)
                except (ProcessLookupError, PermissionError):
                    pass
            await asyncio.sleep(2.0)
        if self.foreground == manifest.id:
            self.foreground = None
            await self.show_launcher()
        rt.proc = rt.pid = rt.window_id = None
        rt.known_pids = set()
        await self._set(rt, State.STOPPED)
        return {"status": "stopped"}

    async def stop_android(self, show_launcher: bool = True) -> list[str]:
        """Выключить Android целиком (долгое «Назад» на плитке «Android»): все Android-плитки
        закрываются, служба общего Android останавливается. show_launcher=False — когда
        Android выключается сам (автозакрытие), а на экране может быть другое приложение."""
        closed = []
        await self._android_thaw()  # замороженный контейнер не остановится
        for rt in self.runtimes.values():
            if not rt.shared_window or rt.state == State.STOPPED:
                continue
            rt.user_stopped = True
            for p in rt.all_pids():
                try:
                    os.kill(p, signal.SIGTERM)   # плитка тихо завершается, Android не трогает
                except (ProcessLookupError, PermissionError):
                    pass
            if self.foreground == rt.manifest.id:
                self.foreground = None
            rt.proc = rt.pid = rt.window_id = None
            rt.known_pids = set()
            await self._set(rt, State.STOPPED)
            closed.append(rt.manifest.id)
        log.info("выключаю Android целиком (закрыты: %s)", ", ".join(closed) or "—")
        await run(["systemctl", "--user", "stop", ANDROID_SERVICE], timeout=30)
        if show_launcher:
            await self.show_launcher()
        return closed

    def _shared_open(self) -> bool:
        return any(r.shared_window and r.state not in (State.STOPPED, State.FAILED)
                   and (r.all_pids() or r.lock.locked())
                   for r in self.runtimes.values())

    def open_apps(self) -> list[str]:
        return [rt.manifest.id for rt in self.runtimes.values()
                if rt.manifest.kind != "service" and rt.state not in (State.STOPPED, State.FAILED)]

    async def stop_all(self) -> list[str]:
        """«Закрыть все приложения» из настроек: все, кроме служб (включая keep_alive)."""
        stopped = []
        for rt in list(self.runtimes.values()):
            if rt.manifest.kind == "service" or rt.state == State.STOPPED:
                continue
            if rt.state == State.FAILED and not rt.all_pids():
                continue
            await self.stop(rt.manifest)
            stopped.append(rt.manifest.id)
        await self.show_launcher()
        return stopped

    # ---------- ограничение числа открытых ----------
    def _counted(self, rt: AppRuntime) -> bool:
        return (rt.manifest.kind != "service" and rt.manifest.id not in self.keep_alive
                and rt.state in (State.STARTING, State.RUNNING, State.FOREGROUND, State.BACKGROUND))

    async def enforce_limit(self, opening: str) -> list[str]:
        """Открывается приложение `opening`: если открытых больше max_apps, закрывает те,
        что дольше всех в фоне. Играющие в фоне и keep_alive (YouTube для трансляций) не трогает."""
        if self.max_apps <= 0:
            return []
        # сначала дождаться, пока новое приложение выйдет на экран (или не запустится),
        # и только потом закрывать старое — запуск нового не ждёт закрытия
        deadline = time.monotonic() + self.window_timeout
        while time.monotonic() < deadline:
            new = self.runtimes.get(opening)
            if new is None or new.state in (State.FOREGROUND, State.FAILED, State.STOPPED):
                break
            await asyncio.sleep(0.5)
        others = [rt for rt in self.runtimes.values() if rt.manifest.id != opening and self._counted(rt)]
        excess = len(others) + 1 - self.max_apps
        closed: list[str] = []
        if excess <= 0:
            return closed
        candidates = sorted((rt for rt in others if rt.state == State.BACKGROUND),
                            key=lambda rt: rt.background_since or 0.0)
        for rt in candidates:
            if excess <= 0:
                break
            if await self._is_playing(rt):
                continue
            log.info("%s: открыто больше %d приложений — закрываю самое давнее", rt.manifest.id, self.max_apps)
            await self.stop(rt.manifest)
            closed.append(rt.manifest.id)
            excess -= 1
        return closed

    # ---------- выгрузка простаивающих ----------
    async def _is_playing(self, rt: AppRuntime) -> bool:
        """Играет ли приложение в фоне (тогда не выгружаем). Без MPRIS — считаем, что нет:
        звук такого приложения менеджер и так заглушил при уходе в фон. Спящее — не играет
        (и не опрашиваем: замороженный процесс не ответит по D-Bus)."""
        if rt.frozen:
            return False
        try:
            status = await get_adapter(rt.manifest.adapter).status(rt)
        except Exception:
            log.exception("адаптер %s: ошибка status", rt.manifest.adapter)
            return True  # при сомнении не закрываем
        return status.get("playback") == "Playing"

    async def anything_playing(self) -> bool:
        """Играет ли что-нибудь (на экране или в фоне) — тогда не уходить в ожидание.
        Любой звучащий поток — тоже «играет» (Plex HTPC и Android без MPRIS)."""
        if await audio.playing_streams():
            return True
        for rt in list(self.runtimes.values()):
            if rt.state in (State.FOREGROUND, State.BACKGROUND) and not rt.manifest.kind == "service":
                if await self._is_playing(rt):
                    return True
        return False

    async def unload_idle(self, now: float | None = None) -> list[str]:
        """Закрывает приложения, простаивающие в фоне дольше unload_after_s; Android
        (общий для Android-плиток) — по своей настройке android_off_after_s."""
        now = time.monotonic() if now is None else now
        unloaded = await self._android_idle_off(now)
        if self.unload_after_s <= 0:
            return unloaded
        for rt in list(self.runtimes.values()):
            m = rt.manifest
            if (rt.state != State.BACKGROUND or rt.background_since is None or m.kind == "service"
                    or rt.shared_window
                    or m.id in self.keep_alive or now - rt.background_since < self.unload_after_s):
                continue
            if await self._is_playing(rt):
                rt.background_since = now  # играет в фоне — отсчёт заново
                continue
            log.info("%s: в фоне без воспроизведения %.0f мин — закрываю", m.id,
                     (now - rt.background_since) / 60)
            await self.stop(m)
            unloaded.append(m.id)
        return unloaded

    async def _android_orphan_off(self, now: float) -> list[str]:
        """Android работает, а открытых Android-плиток нет (менеджер перезапустили — процессы
        плиток завершились, служба Android осталась): на экране лаунчер или другое приложение
        дольше android_off_after_s — выключить Android, иначе он висел бы в фоне вечно."""
        if self._shared_open():
            self._orphan_since = None
            return []
        if now - self._orphan_checked < 30:
            return []
        self._orphan_checked = now
        code, out = await run(["systemctl", "--user", "is-active", ANDROID_SERVICE], timeout=10)
        if out.strip() != "active":
            self._orphan_since = None
            return []
        active = await windows.active_window_id()
        fg = self.runtimes.get(self.foreground) if self.foreground else None
        launcher = windows.match(await windows.list_windows(), title=self.launcher_title)
        on_launcher = active is not None and any(int(w.wid, 16) == int(active, 16) for w in launcher)
        if not (on_launcher or (fg is not None and not fg.shared_window)):
            self._orphan_since = None   # на экране, похоже, сам Android — не трогаем
            return []
        if self._orphan_since is None:
            self._orphan_since = now
            log.info("Android работает без открытых плиток — выключу через %.0f мин", self.android_off_after_s / 60)
            return []
        if now - self._orphan_since < self.android_off_after_s:
            return []
        self._orphan_since = None
        return await self.stop_android(show_launcher=False)

    async def _android_idle_off(self, now: float) -> list[str]:
        """Все открытые Android-плитки в фоне дольше android_off_after_s (считая от ухода
        в фон последней) — выключить Android целиком, в фоне его не держим."""
        if self.android_off_after_s <= 0:
            return []
        if not any(rt.shared_window and rt.state not in (State.STOPPED, State.FAILED)
                   for rt in self.runtimes.values()):
            return await self._android_orphan_off(now)
        shared = [rt for rt in self.runtimes.values()
                  if rt.shared_window and rt.state not in (State.STOPPED, State.FAILED)]
        if not shared or any(rt.state != State.BACKGROUND or rt.background_since is None
                             for rt in shared):
            return []
        idle = now - max(rt.background_since for rt in shared)
        if idle < self.android_off_after_s:
            return []
        log.info("Android не используется %.0f мин — выключаю", idle / 60)
        return await self.stop_android(show_launcher=False)

    # ---------- полноэкранное окно приложения на экране ----------
    async def keep_fullscreen(self) -> None:
        """Приложение на экране само вышло из полноэкранного режима или открыло новое окно
        (Steam Link при старте трансляции — окно в углу, видео не поверх): вернуть окно
        на весь экран и вперёд. Окна других программ (лаунчер) не трогаем."""
        rt = self.runtimes.get(self.foreground or "")
        if (rt is None or rt.state != State.FOREGROUND or rt.shared_window or rt.lock.locked()
                or not rt.manifest.window.get("fullscreen", True) or not rt.manifest.window.get("wm_class")):
            return
        active = await windows.active_window_id()
        mine = windows.match(await windows.list_windows(), rt.manifest.window["wm_class"],
                             rt.manifest.window.get("title"))
        ids = {int(w.wid, 16) for w in mine}
        if not ids:
            return
        if active is not None and int(active, 16) in ids and int(active, 16) != int(rt.window_id or "0", 16):
            rt.window_id = active    # приложение открыло новое окно — следим за ним
        if not rt.window_id or int(rt.window_id, 16) not in ids:
            rt.window_id = mine[-1].wid
        if await windows.is_fullscreen(rt.window_id) is False:
            log.info("%s: окно вышло из полноэкранного режима — возвращаю", rt.manifest.id)
            await windows.fullscreen(rt.window_id)
            await windows.activate(rt.window_id)
        elif active is None:
            await windows.activate(rt.window_id)   # фокус потерян — вернуть приложению

    # ---------- сон в фоне (заморозка) ----------
    def _freezable(self, rt: AppRuntime) -> bool:
        m = rt.manifest
        return m.kind != "service" and m.id not in self.keep_alive

    async def freeze_idle(self, now: float | None = None, force: bool = False) -> list[str]:
        """Приложения в фоне дольше freeze_after_s — в сон (заморозка cgroup). keep_alive
        (YouTube для трансляций) и службы не засыпают. Android засыпает целиком, когда все
        его плитки в фоне. force — сразу все фоновые (режим ожидания приставки)."""
        if self.freeze_after_s <= 0 and not force:
            return []
        now = time.monotonic() if now is None else now
        if force:
            now += 10 ** 6
        slept = []
        for rt in list(self.runtimes.values()):
            if (rt.shared_window or rt.frozen or rt.no_sleep or rt.user_stopped or rt.lock.locked()
                    or rt.state != State.BACKGROUND
                    or rt.background_since is None or not self._freezable(rt)
                    or now - rt.background_since < self.freeze_after_s):
                continue
            others = set().union(*(o.all_pids() for o in self.runtimes.values()
                                   if o is not rt and o.state != State.STOPPED))
            cgs = freeze.app_cgroups(rt.all_pids(), others=others)
            if not cgs:
                # нет отдельной cgroup (не Flatpak) — не морозим; звук глушим, как раньше
                rt.no_sleep = True
                log.info("%s: отдельной cgroup нет — без сна, звук заглушён", rt.manifest.id)
                if not rt.muted_by_manager:
                    rt.muted_by_manager = await audio.mute_streams(rt.all_pids(), True, rt.manifest.media_match) > 0
                continue
            if freeze.set_frozen(cgs, True):
                rt.frozen = True
                if rt.muted_by_manager:
                    await audio.mute_streams(rt.all_pids(), False, rt.manifest.media_match)
                    rt.muted_by_manager = False
                log.info("%s: в фоне %.0f с — сон", rt.manifest.id, now - rt.background_since)
                slept.append(rt.manifest.id)
        shared = [rt for rt in self.runtimes.values()
                  if rt.shared_window and rt.state not in (State.STOPPED, State.FAILED)]
        if (shared and not self.android_frozen
                and not any(rt.user_stopped or rt.lock.locked() for rt in shared)
                and all(rt.state == State.BACKGROUND and rt.background_since is not None for rt in shared)
                and now - max(rt.background_since for rt in shared) >= self.freeze_after_s):
            self._android_request("_freeze")
            self.android_frozen = True
            log.info("Android в фоне — сон")
            slept.append("android")
        return slept

    async def thaw(self, rt: AppRuntime) -> None:
        """Разбудить приложение (перед выводом на экран, закрытием)."""
        if rt.shared_window:
            await self._android_thaw()
            return
        if not rt.frozen:
            return
        others = set().union(*(o.all_pids() for o in self.runtimes.values()
                               if o is not rt and o.state != State.STOPPED))
        freeze.set_frozen(freeze.app_cgroups(rt.all_pids(), others=others), False)
        rt.frozen = False
        log.info("%s: проснулось", rt.manifest.id)

    def _android_request(self, name: str) -> None:
        try:
            self.android_queue.mkdir(parents=True, exist_ok=True)
            (self.android_queue / name).touch()
        except OSError as exc:
            log.warning("заявка %s для Android не записана: %s", name, exc)

    async def _android_thaw(self, wait_s: float = 8.0) -> None:
        cg = freeze.android_cgroup()
        if not self.android_frozen and not (cg and freeze.is_frozen(cg)):
            return
        try:
            (self.android_queue / "_freeze").unlink()  # ещё не выполненная заявка на сон
        except OSError:
            pass
        self._android_request("_0thaw")
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            cg = freeze.android_cgroup()
            if cg is None or not freeze.is_frozen(cg):
                break
            await asyncio.sleep(0.1)
        else:
            log.warning("Android не проснулся за %.0f с", wait_s)
        self.android_frozen = False
        log.info("Android проснулся")

    # ---------- подхват уже запущенных ----------
    async def adopt_running(self, manifests: list[Manifest]) -> list[str]:
        """После перезапуска менеджера находит окна уже открытых приложений, чтобы
        выгрузка, пауза по Home и пробуждение по воспроизведению работали и для них."""
        active = await windows.active_window_id()
        all_wins = await windows.list_windows()
        adopted = []
        for m in manifests:
            if m.kind == "service" or not m.window.get("wm_class") or m.window.get("shared") is True:
                continue
            found = windows.match(all_wins, m.window["wm_class"], m.window.get("title"))
            if not found:
                continue
            rt = self.runtime(m)
            if rt.state not in (State.STOPPED, State.FAILED):
                continue
            rt.window_id = found[-1].wid
            rt.all_pids()
            is_active = active is not None and int(active, 16) == int(rt.window_id, 16)
            if is_active:
                self.foreground = m.id
                await self._set(rt, State.FOREGROUND)
            else:
                rt.background_since = time.monotonic()
                try:
                    rt.last_playback = (await get_adapter(m.adapter).status(rt)).get("playback", "")
                except Exception:
                    rt.last_playback = ""
                await self._set(rt, State.BACKGROUND)
            adopted.append(m.id)
        if adopted:
            log.info("подхвачены уже запущенные приложения: %s", ", ".join(adopted))
        return adopted

    # ---------- значок звука на плитке ----------
    async def update_audio(self) -> None:
        """Отмечает открытые приложения, из которых сейчас идёт звук (и не заглушённые нами)."""
        open_ids = {rt.manifest.id for rt in self.runtimes.values()
                    if rt.state in (State.FOREGROUND, State.BACKGROUND, State.RUNNING)}
        streams = await audio.playing_streams() if open_ids else []
        for rt in self.runtimes.values():
            playing = (rt.manifest.id in open_ids and not rt.muted_by_manager and not rt.frozen
                       and any(audio.stream_matches(s, rt.all_pids(), rt.manifest.media_match) for s in streams))
            if playing and rt.manifest.adapter in ("mpris", "kodi"):
                # Chromium/Electron держат звуковой выход открытым и без воспроизведения (Lampa —
                # всегда). У таких приложений звук считаем только при плеере в состоянии Playing.
                try:
                    st = (await get_adapter(rt.manifest.adapter).status(rt)).get("playback", "")
                except Exception:  # noqa: BLE001
                    st = ""
                playing = st == "Playing"
            if playing != rt.audio_playing:
                rt.audio_playing = playing
                await self.emit("app.state", rt.public())

    # ---------- пробуждение по воспроизведению ----------
    async def wake_on_play(self) -> str | None:
        """Фоновое приложение, поставленное на паузу менеджером, само начало играть
        (трансляция с телефона на YouTube и т.п.) — выводим его на экран.

        Срабатывает только на переход Paused → Playing у приложений с MPRIS и явной
        паузой; заглушённые (без подтверждённой паузы) не учитываются, т.к. играют всегда.
        """
        if not self.wake_on_play_enabled:
            return None
        for rt in list(self.runtimes.values()):
            m = rt.manifest
            if (rt.state != State.BACKGROUND or rt.muted_by_manager or rt.frozen
                    or m.adapter not in ("mpris", "kodi")
                    or "pause" not in m.capabilities):
                continue
            try:
                status = (await get_adapter(m.adapter).status(rt)).get("playback", "")
            except Exception:
                log.exception("адаптер %s: ошибка status", m.adapter)
                continue
            prev, rt.last_playback = rt.last_playback, status
            if status == "Playing" and prev in ("Paused", "Stopped"):
                log.info("%s: воспроизведение началось в фоне — вывожу на экран", m.id)
                async with rt.lock:
                    await self.bring_to_front(rt)
                await self.emit("toast", {"message": f"{m.name}: воспроизведение"})
                return m.id
        return None

    # ---------- монитор ----------
    async def monitor(self, interval: float = 2.0) -> None:
        """Сверяет состояния с реальными окнами/процессами (окна, закрытые пользователем)."""
        while True:
            await asyncio.sleep(interval)
            try:
                await self.unload_idle()
            except Exception:
                log.exception("ошибка выгрузки простаивающих приложений")
            try:
                await self.freeze_idle()
            except Exception:
                log.exception("ошибка перевода приложений в сон")
            try:
                await self.keep_fullscreen()
            except Exception:
                log.exception("ошибка проверки полноэкранного окна")
            try:
                await self.update_audio()
            except Exception:
                log.exception("ошибка проверки звука приложений")
            try:
                await self.wake_on_play()
            except Exception:
                log.exception("ошибка проверки фонового воспроизведения")
            for rt in list(self.runtimes.values()):
                if rt.state in (State.FOREGROUND, State.BACKGROUND, State.RUNNING) and rt.proc is None:
                    if not rt.all_pids() and (rt.shared_window or not await self._find_window(rt)):
                        rt.user_stopped = True  # окно закрыто изнутри приложения
                        await self._handle_exit(rt, 0)
