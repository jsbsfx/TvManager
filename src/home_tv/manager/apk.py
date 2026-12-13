"""Установка APK в Android (Waydroid) с веб-пульта.

Веб-пульт принимает файл от сопряжённого телефона и кладёт его в ~/.cache/home-tv/apk
(0600), менеджер ставит: поднимает Android, будит его, проверяет файл (aapt — это APK и
какой пакет), `waydroid app install` от пользователя tv (root не нужен), ждёт отметку
установленного пакета (её ставит root-служба home-tv-waydroid-grant, она же выдаёт
разрешения и достаёт значок). Файл удаляется в любом случае.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from pathlib import Path

from .proc import run

log = logging.getLogger(__name__)

MARKS = Path("/var/lib/home-tv/android")


def upload_dir() -> Path:
    return Path.home() / ".cache" / "home-tv" / "apk"


def check_path(path: str) -> Path:
    """Только файл .apk прямо в каталоге загрузок, не ссылка."""
    p = Path(path)
    if p.suffix != ".apk" or p.parent != upload_dir() or p.is_symlink() or not p.is_file():
        raise ValueError("файл APK не найден")
    return p


def parse_badging(text: str) -> tuple[str, str]:
    """`aapt dump badging` → (пакет, название)."""
    m = re.search(r"^package: name='([A-Za-z0-9_.]+)'", text, re.M)
    if not m:
        return "", ""
    label = (re.search(r"^application-label-ru:'([^']*)'", text, re.M)       # русское название — первым
             or re.search(r"^application-label:'([^']*)'", text, re.M)
             or re.search(r"^application: label='([^']*)'", text, re.M))
    return m.group(1), (label.group(1) if label else m.group(1))


async def wait_android(timeout_s: float = 150) -> bool:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout_s
    while loop.time() < end:
        code, out = await run(["waydroid", "prop", "get", "sys.boot_completed"], timeout=10)
        if code == 0 and out.strip().endswith("1"):
            return True
        await asyncio.sleep(2)
    return False


async def install(path: Path, start_android, progress) -> tuple[bool, str]:
    """→ (успех, сообщение). start_android() — поднять и разбудить Android; progress(текст)."""
    try:
        code, out = await run(["aapt", "dump", "badging", str(path)], timeout=60)
        pkg, label = parse_badging(out) if code == 0 else ("", "")
        if not pkg:
            return False, "это не APK (или файл повреждён)"
        await progress(f"Запускаю Android для «{label}»…")
        await start_android()
        if not await wait_android():
            return False, "Android не запустился"
        await progress(f"Устанавливаю «{label}»…")
        mark = MARKS / pkg
        before = mark.stat().st_mtime if mark.exists() else None
        code, out = await run(["waydroid", "app", "install", str(path)], timeout=600)
        if code != 0:
            log.warning("APK %s: waydroid app install завершился с кодом %s", pkg, code)
            return False, f"«{label}»: установка не удалась"
        for _ in range(45):   # отметку ставит root-служба после изменения списка пакетов
            if mark.exists() and (before is None or mark.stat().st_mtime >= before):
                break
            await asyncio.sleep(2)
        log.info("APK: установлено %s (%s)", label, pkg)
        return True, f"Установлено: «{label}». Открыть — плитка «Android»"
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
