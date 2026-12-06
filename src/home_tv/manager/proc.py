"""Безопасный запуск внешних утилит: только argv, без shell, с таймаутом."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)


async def run(argv: list[str], timeout: float = 5.0) -> tuple[int, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return 127, ""
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        log.warning("таймаут команды %s", argv[0])
        return 124, ""
    return proc.returncode or 0, out.decode("utf-8", "replace")


def descendants(pid: int) -> set[int]:
    """PID процесса и всех потомков (по /proc), чтобы не полагаться на главный PID."""
    children: dict[int, list[int]] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            continue
        children.setdefault(ppid, []).append(int(entry.name))
    out = {pid}
    stack = [pid]
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in out:
                out.add(child)
                stack.append(child)
    return out


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def pid_owned(pid: int) -> bool:
    """Процесс существует и принадлежит текущему пользователю (чужие PID не трогаем)."""
    try:
        return os.stat(f"/proc/{pid}").st_uid == os.getuid()
    except OSError:
        return False


FLATPAK_VALUE_OPTS = {"--command", "--branch", "--arch", "--runtime", "--runtime-version", "--cwd"}


def flatpak_app_id(argv: list[str]) -> str | None:
    """ID приложения для argv вида ["flatpak", "run", "--opt", "org.App", ...]."""
    if not argv or os.path.basename(argv[0]) != "flatpak" or "run" not in argv:
        return None
    args = iter(argv[argv.index("run") + 1:])
    for arg in args:
        if arg in FLATPAK_VALUE_OPTS:
            next(args, None)  # значение опции, а не ID приложения
        elif not arg.startswith("-"):
            return arg
    return None


def flatpak_pids(app_id: str) -> set[int]:
    """Хостовые PID процессов Flatpak-приложения — по cgroup app-flatpak-<id>-<n>.scope.

    PID из _NET_WM_PID/MPRIS у Flatpak — из PID-namespace песочницы и на хосте
    указывают на посторонние процессы, поэтому использовать их нельзя.
    """
    marker = f"/app-flatpak-{app_id}-"
    found = set()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if marker in (entry / "cgroup").read_text() and pid_owned(int(entry.name)):
                found.add(int(entry.name))
        except OSError:
            continue
    return found


def pids_by_cmdline(pattern: str) -> set[int]:
    """PID своих процессов, у которых командная строка совпадает с regex."""
    import re
    rx = re.compile(pattern)
    found = set()
    me = os.getpid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        if cmd and rx.search(cmd) and pid_owned(int(entry.name)):
            found.add(int(entry.name))
    return found
