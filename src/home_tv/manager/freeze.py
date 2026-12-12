"""Сон приложений в фоне: заморозка cgroup (cgroup v2, cgroup.freeze).

Замороженное приложение не получает процессорного времени вообще (Plex в фоне ел до
75 % ядра), но остаётся в памяти — при возврате на плитку размораживается за доли секунды
и продолжает с того же места. Звук заглушать не нужно: замороженное приложение не играет.

Морозим только отдельную cgroup приложения — scope, который Flatpak создаёт на каждый
запуск (app-flatpak-<id>-<n>.scope в app.slice пользователя tv), и только если все процессы
в ней принадлежат этому приложению. Свою cgroup менеджер не тронет: она другая.

Android (общий Waydroid) — контейнер LXC root-службы; его морозит root-служба
home-tv-waydroid-stop по заявке «_freeze»/«_0thaw» (waydroid container freeze/unfreeze),
а состояние менеджер читает сам из cgroup.events контейнера.
"""

from __future__ import annotations

import glob
import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)

CGROOT = Path("/sys/fs/cgroup")
APP_SCOPE = re.compile(r"/app-flatpak-[A-Za-z0-9._-]+\.scope$")


def pid_cgroup(pid: int, proc: Path = Path("/proc")) -> str | None:
    """Путь cgroup v2 процесса («/user.slice/…»), None — процесса нет."""
    try:
        for line in (proc / str(pid) / "cgroup").read_text().splitlines():
            if line.startswith("0::"):
                return line[3:]
    except OSError:
        return None
    return None


def app_cgroups(pids: set[int], root: Path = CGROOT, proc: Path = Path("/proc"),
                others: set[int] | None = None) -> list[Path]:
    """Отдельные cgroup приложения (Flatpak-scope). Scope морозится, если в нём нет процессов
    других открытых приложений (others); без others — только если все процессы в нём его
    (дочерние процессы Chromium менеджер не всегда видит своими — тогда нужен others)."""
    out = []
    for rel in sorted({c for c in (pid_cgroup(p, proc) for p in pids) if c}):
        if not APP_SCOPE.search(rel):
            continue
        cg = root / rel.lstrip("/")
        try:
            members = {int(x) for x in (cg / "cgroup.procs").read_text().split()}
        except (OSError, ValueError):
            continue
        if not members:
            continue
        if members <= pids or (others is not None and members & pids and not members & others):
            out.append(cg)
    return out


def set_frozen(cgroups: list[Path], frozen: bool) -> int:
    n = 0
    for cg in cgroups:
        try:
            (cg / "cgroup.freeze").write_text("1" if frozen else "0")
            n += 1
        except OSError as exc:
            log.warning("cgroup %s: не удалось %s: %s", cg.name, "заморозить" if frozen else "разморозить", exc)
    return n


def is_frozen(cg: Path) -> bool:
    try:
        return "frozen 1" in (cg / "cgroup.events").read_text().splitlines()
    except OSError:
        return False


def pid_frozen(pid: int, root: Path = CGROOT, proc: Path = Path("/proc")) -> bool:
    """Процесс спит (его cgroup заморожена) — по D-Bus он не ответит до пробуждения."""
    rel = pid_cgroup(pid, proc)
    return bool(rel) and is_frozen(root / rel.lstrip("/"))


def thaw_all_apps(uid: int, root: Path = CGROOT) -> int:
    """При старте менеджера: разморозить всё, что осталось замороженным прошлым запуском."""
    base = root / f"user.slice/user-{uid}.slice/user@{uid}.service/app.slice"
    frozen = [Path(p).parent for p in glob.glob(str(base / "app-flatpak-*.scope" / "cgroup.freeze"))
              if Path(p).read_text().strip() == "1"]
    return set_frozen(frozen, False)


def android_cgroup(root: Path = CGROOT) -> Path | None:
    """cgroup контейнера Waydroid (lxc.payload.waydroid), если Android запущен."""
    for pattern in ("lxc.payload.waydroid*", "*/lxc.payload.waydroid*", "*/*/lxc.payload.waydroid*"):
        found = sorted(glob.glob(str(root / pattern / "cgroup.events")))
        if found:
            return Path(found[0]).parent
    return None
