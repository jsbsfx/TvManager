"""Веб-приложение в отдельном профиле Chromium (Flatpak) в режиме киоска.

Запуск: home-tv-chromium-app <id>. URL берётся из секции [<id>] конфигурации
(например, [lampa] url); там же необязательные user_agent и spatial_navigation. Каждое приложение получает свой профиль и свой WM_CLASS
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


def build_argv(app_id: str, url: str, home: str, user_agent: str | None = None,
               spatial_navigation: bool = False) -> list[str]:
    if not ID_RE.match(app_id):
        raise ValueError(f"недопустимый id: {app_id!r}")
    validate_url(url)
    base = os.path.join(home, ".var/app", FLATPAK_ID)
    profile = os.path.join(base, "home-tv-profiles", app_id)
    # Расширение «Выход» (deploy/chromium/exit-ext) ставит install.sh в каталог, видимый песочнице
    exit_ext = os.path.join(base, "home-tv-extensions", "exit")
    extra = [f"--load-extension={exit_ext}"] if os.path.isfile(os.path.join(exit_ext, "manifest.json")) else []
    if user_agent:
        # представиться другим устройством (например, Smart TV) — сайт отдаёт свою разметку
        if any(c in user_agent for c in "\r\n\0") or len(user_agent) > 300:
            raise ValueError("недопустимый user_agent")
        extra.append(f"--user-agent={user_agent}")
    if spatial_navigation:
        # стрелки пульта двигают фокус по ссылкам и кнопкам страницы (сайт сделан под мышь)
        extra.append("--enable-spatial-navigation")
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
    ua = Config.load().get(f"{app_id}.user_agent")
    spatial = Config.load().get(f"{app_id}.spatial_navigation") is True
    cmd = build_argv(app_id, str(url), os.path.expanduser("~"), str(ua) if ua else None, spatial)
    os.execvp(cmd[0], cmd)
    return 1  # недостижимо


if __name__ == "__main__":
    sys.exit(main())
