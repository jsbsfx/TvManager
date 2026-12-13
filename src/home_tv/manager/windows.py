"""Управление окнами X11 через EWMH (wmctrl/xdotool).

Окна сопоставляются по WM_CLASS (регулярное выражение из манифеста) и/или
по PID процесса и его потомков — это покрывает Flatpak/Electron, где главный
процесс-обёртка может завершиться раньше окна.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .proc import run


@dataclass(frozen=True)
class Window:
    wid: str
    pid: int
    wm_class: str
    title: str


async def list_windows() -> list[Window]:
    code, out = await run(["wmctrl", "-l", "-x", "-p"])
    if code != 0:
        return []
    result = []
    for line in out.splitlines():
        # 0x01200003  0 1234 instance.Class   host Title...
        parts = line.split(None, 5)
        if len(parts) < 5:
            continue
        wid, _desk, pid, wm_class = parts[0], parts[1], parts[2], parts[3]
        title = parts[5] if len(parts) > 5 else ""
        try:
            pid_i = int(pid)
        except ValueError:
            pid_i = 0
        result.append(Window(wid, pid_i, wm_class, title))
    return result


def match(windows: list[Window], wm_class: str | None = None, title: str | None = None,
          pids: set[int] | None = None) -> list[Window]:
    found = []
    cls_re = re.compile(wm_class, re.I) if wm_class else None
    title_re = re.compile(title, re.I) if title else None
    for w in windows:
        ok = False
        if cls_re and cls_re.search(w.wm_class):
            ok = True
        if title_re and title_re.search(w.title):
            ok = True
        if pids and w.pid in pids:
            ok = True
        if ok:
            found.append(w)
    return found


async def activate(wid: str) -> bool:
    code, _ = await run(["wmctrl", "-i", "-a", wid])
    return code == 0


async def send_key(wid: str, key: str) -> bool:
    """Активирует окно и нажимает клавишу (XTEST — Qt игнорирует синтетический XSendEvent)."""
    code, _ = await run(["xdotool", "windowactivate", "--sync", str(int(wid, 16)),
                         "key", "--clearmodifiers", key], timeout=5)
    return code == 0


async def fullscreen(wid: str) -> bool:
    code, _ = await run(["wmctrl", "-i", "-r", wid, "-b", "add,fullscreen"])
    return code == 0


async def close(wid: str) -> bool:
    code, _ = await run(["wmctrl", "-i", "-c", wid])
    return code == 0


async def active_window_id() -> str | None:
    code, out = await run(["xdotool", "getactivewindow"])
    if code != 0 or not out.strip():
        return None
    return f"0x{int(out.strip()):08x}"


async def is_fullscreen(wid: str) -> bool | None:
    """Окно в полноэкранном режиме (EWMH)? None — окна нет/не удалось узнать."""
    code, out = await run(["xprop", "-id", wid, "_NET_WM_STATE"])
    if code != 0:
        return None
    return "_NET_WM_STATE_FULLSCREEN" in out


# ---------- простой пользователя (для автоперехода в ожидание) ----------
_xss: tuple | None = None


def user_idle_s() -> float | None:
    """Сколько секунд не было ввода (пульт, клавиатура, геймпад, мышь) — расширение X
    MIT-SCREEN-SAVER через libXss. None — узнать нельзя."""
    global _xss
    import ctypes
    import ctypes.util
    try:
        if _xss is None:
            x11 = ctypes.cdll.LoadLibrary("libX11.so.6")
            xss = ctypes.cdll.LoadLibrary("libXss.so.1")
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XDefaultRootWindow.restype = ctypes.c_ulong
            x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            xss.XScreenSaverAllocInfo.restype = ctypes.c_void_p
            xss.XScreenSaverQueryInfo.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
            dpy = x11.XOpenDisplay(None)
            if not dpy:
                return None
            _xss = (xss, dpy, x11.XDefaultRootWindow(dpy), xss.XScreenSaverAllocInfo())

        class _Info(ctypes.Structure):
            _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int), ("kind", ctypes.c_int),
                        ("til_or_since", ctypes.c_ulong), ("idle", ctypes.c_ulong),
                        ("eventMask", ctypes.c_ulong)]
        xss, dpy, root, info = _xss
        if not xss.XScreenSaverQueryInfo(dpy, root, info):
            return None
        return _Info.from_address(info).idle / 1000.0
    except (OSError, AttributeError):
        return None
