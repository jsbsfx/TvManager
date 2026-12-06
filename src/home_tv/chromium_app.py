"""Веб-приложение в отдельном профиле Chromium (Flatpak) в режиме киоска.

Запуск: home-tv-chromium-app <id>. URL берётся из секции [<id>] конфигурации
(например, [lampa] url). Каждое приложение получает свой профиль и свой WM_CLASS
home-tv-<id>, по которому менеджер находит окно. Sandbox Chromium не отключается.
"""

from __future__ import annotations

import os
import re
import sys
from urllib.parse import urlsplit

from .config import Config

FLATPAK_ID = "org.chromium.Chromium"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")

# Аппаратное декодирование видео в Chromium на X11 (Intel, VA-API). Действие флагов
# проверяется на воспроизведении (intel_gpu_top, chrome://media-internals), а не по их наличию.
FEATURES = "AcceleratedVideoDecodeLinuxGL,AcceleratedVideoDecodeLinuxZeroCopyGL"


def validate_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"недопустимый URL веб-приложения: {url!r}")
    if any(c.isspace() for c in url):
        raise ValueError("URL не должен содержать пробелов")
    return url


def build_argv(app_id: str, url: str, home: str) -> list[str]:
    if not ID_RE.match(app_id):
        raise ValueError(f"недопустимый id: {app_id!r}")
    validate_url(url)
    base = os.path.join(home, ".var/app", FLATPAK_ID)
    profile = os.path.join(base, "home-tv-profiles", app_id)
    # Расширение «Выход» (deploy/chromium/exit-ext) ставит install.sh в каталог, видимый песочнице
    exit_ext = os.path.join(base, "home-tv-extensions", "exit")
    extra = [f"--load-extension={exit_ext}"] if os.path.isfile(os.path.join(exit_ext, "manifest.json")) else []
    return [
        "flatpak", "run", FLATPAK_ID,
        f"--user-data-dir={profile}",
        f"--class=home-tv-{app_id}",
        f"--app={url}",
        "--kiosk",
        "--start-fullscreen",
        "--no-first-run",
        "--no-default-browser-check",
        "--noerrdialogs",
        "--disable-session-crashed-bubble",
        "--disable-features=Translate,MediaRouter",
        f"--enable-features={FEATURES}",
        "--autoplay-policy=no-user-gesture-required",
        "--password-store=basic",
        "--lang=ru",
        # тёмная тема: окно до первой отрисовки страницы не белое (фон страницы до загрузки
        # красит расширение — dark.css)
        "--force-dark-mode",
        *extra,
    ]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("использование: home-tv-chromium-app <id>", file=sys.stderr)
        return 2
    app_id = args[0]
    url = Config.load().get(f"{app_id}.url")
    if not url:
        print(f"в конфигурации нет [{app_id}] url", file=sys.stderr)
        return 2
    cmd = build_argv(app_id, str(url), os.path.expanduser("~"))
    os.execvp(cmd[0], cmd)
    return 1  # недостижимо


if __name__ == "__main__":
    sys.exit(main())
