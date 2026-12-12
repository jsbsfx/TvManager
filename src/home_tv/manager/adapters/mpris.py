"""Адаптер MPRIS (D-Bus): явные Pause/Play, без PlayPause-toggle.

Плеер приложения находится по PID владельца имени org.mpris.MediaPlayer2.*,
сопоставленному с процессом приложения и его потомками. Подходит для Chromium,
Electron (VacuumTube), mpv с mpv-mpris, Plex HTPC при наличии MPRIS.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .. import freeze
from ..proc import descendants, run
from .base import BaseAdapter

if TYPE_CHECKING:
    from ..lifecycle import AppRuntime

DBUS = ["org.freedesktop.DBus", "/org/freedesktop/DBus"]
MPRIS_PATH = "/org/mpris/MediaPlayer2"


async def _gdbus(dest: str, path: str, method: str, *args: str) -> tuple[int, str]:
    return await run(["gdbus", "call", "--session", "--dest", dest, "--object-path", path,
                      "--method", method, *args], timeout=3)


async def players() -> list[str]:
    code, out = await _gdbus(*DBUS, "org.freedesktop.DBus.ListNames")
    if code != 0:
        return []
    return re.findall(r"'(org\.mpris\.MediaPlayer2\.[^']+)'", out)


async def owner_pid(name: str) -> int | None:
    code, out = await _gdbus(*DBUS, "org.freedesktop.DBus.GetConnectionUnixProcessID", name)
    m = re.search(r"uint32 (\d+)", out)
    return int(m.group(1)) if code == 0 and m else None


async def prop(name: str, iface: str, key: str) -> str:
    code, out = await _gdbus(name, MPRIS_PATH, "org.freedesktop.DBus.Properties.Get", iface, key)
    m = re.search(r"'([^']*)'", out)
    return m.group(1) if code == 0 and m else ""


async def playback_status(name: str) -> str | None:
    code, out = await _gdbus(name, MPRIS_PATH, "org.freedesktop.DBus.Properties.Get",
                             "org.mpris.MediaPlayer2.Player", "PlaybackStatus")
    m = re.search(r"'(Playing|Paused|Stopped)'", out)
    return m.group(1) if code == 0 and m else None


class MprisAdapter(BaseAdapter):
    name = "mpris"

    async def _find(self, rt: "AppRuntime") -> list[str]:
        """Плееры приложения: по PID владельца (нативные) или по media.match.

        Во Flatpak/snap PID на шине — из PID-namespace песочницы и не совпадает с
        хостовым, поэтому для них сопоставление идёт по Identity/DesktopEntry/имени шины.
        """
        pids = rt.all_pids()
        rx = re.compile(rt.manifest.media_match, re.I) if rt.manifest.media_match else None
        found = []
        for name in await players():
            pid = await owner_pid(name)   # отвечает шина, а не сам плеер
            if pid is not None and freeze.pid_frozen(pid):
                continue  # плеер спящего приложения: не ответит, ждали бы таймаут
            if pid is not None and pid in pids:
                found.append(name)
                continue
            if rx is not None:
                ident = await prop(name, "org.mpris.MediaPlayer2", "Identity")
                desk = await prop(name, "org.mpris.MediaPlayer2", "DesktopEntry")
                if rx.search(name) or (ident and rx.search(ident)) or (desk and rx.search(desk)):
                    found.append(name)
        return found

    async def pause(self, rt: "AppRuntime") -> bool:
        names = await self._find(rt)
        if not names:
            return False
        ok = True
        for name in names:
            if await playback_status(name) == "Playing":
                code, _ = await _gdbus(name, MPRIS_PATH, "org.mpris.MediaPlayer2.Player.Pause")
                ok = ok and code == 0 and await playback_status(name) != "Playing"
        return ok

    async def resume(self, rt: "AppRuntime") -> bool:
        # Автоматическое возобновление выключено политикой; метод для явной команды.
        names = await self._find(rt)
        for name in names:
            if await playback_status(name) == "Paused":
                await _gdbus(name, MPRIS_PATH, "org.mpris.MediaPlayer2.Player.Play")
        return bool(names)

    async def play_pause(self, rt: "AppRuntime") -> bool:
        names = await self._find(rt)
        for name in names[:1]:
            code, _ = await _gdbus(name, MPRIS_PATH, "org.mpris.MediaPlayer2.Player.PlayPause")
            return code == 0
        return False

    async def status(self, rt: "AppRuntime") -> dict:
        names = await self._find(rt)
        if not names:
            return {"playback": "unknown"}
        return {"playback": (await playback_status(names[0])) or "unknown"}


__all__ = ["MprisAdapter", "descendants"]
