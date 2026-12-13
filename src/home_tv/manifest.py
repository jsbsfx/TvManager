"""Декларативные манифесты приложений (apps/<id>/manifest.json).

Валидатор написан без внешних зависимостей; формальная схема для документации —
schema/manifest.schema.json. Проверяются типы, допустимые значения, уникальность id
и безопасность путей (иконка и адаптер — только внутри каталога модуля).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
CATEGORIES = {"video", "music", "games", "streaming", "system", "android"}
CAPABILITIES = {"pause", "resume", "status", "focus", "back", "home", "text_input", "quality_limit_1080p", "mpris"}
ADAPTERS = {"generic", "mpris", "mpv", "kodi", "chromium", "waydroid", "steamlink", "retroarch", "airplay"}
INPUT_PROFILES = {"remote", "remote+gamepad", "gamepad-passthrough", "android"}
KINDS = {"app", "service"}


class ManifestError(ValueError):
    pass


@dataclass
class Manifest:
    id: str
    name: str
    version: str
    category: str
    kind: str
    launch: list[str]
    adapter: str
    capabilities: list[str]
    input_profile: str
    icon: Path | None
    colors: list[str]
    tagline: str
    window: dict[str, Any]
    healthcheck: dict[str, Any]
    settings_schema: dict[str, Any]
    install: dict[str, Any]
    directory: Path
    media_match: str = ""  # regex: MPRIS Identity/DesktopEntry/имя шины и PipeWire app_id/application.name
    process_match: str = ""  # regex по /proc/<pid>/cmdline своих процессов (обёртки, Flatpak)
    pause_key: str = ""  # клавиша явной паузы (не toggle) в синтаксисе xdotool, напр. "ctrl+p"
    unknown_capabilities: list[str] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "category": self.category,
            "kind": self.kind,
            "adapter": self.adapter,
            "capabilities": self.capabilities,
            "input_profile": self.input_profile,
            "icon": str(self.icon) if self.icon else "",
            "logo": logo_path(self.launch),
            "letters": letters(self.name),
            "colors": self.colors,
            "tagline": self.tagline,
            "install_hint": self.install.get("hint", ""),
        }


# ---------- родные значки приложений (режим «логотипы») ----------
FLATPAK_ICONS = [Path("/var/lib/flatpak/exports/share/icons/hicolor"),
                 Path.home() / ".local/share/flatpak/exports/share/icons/hicolor"]
ANDROID_ICONS = Path("/var/lib/home-tv/icons")
_FLATPAK_ID = re.compile(r"^[A-Za-z][\w-]*(\.[\w-]+){2,}$")


def launch_target(argv: list[str]) -> tuple[str, str]:
    """("flatpak", id) | ("android", пакет) | ("", "") по командной строке запуска."""
    if argv and argv[0].endswith("home-tv-waydroid") and len(argv) > 1:
        return "android", argv[1]
    if argv and argv[0] == "flatpak" and "run" in argv:
        ids = [a for a in argv[argv.index("run") + 1:] if not a.startswith("-") and _FLATPAK_ID.match(a)]
        if ids:
            return "flatpak", ids[0]
    return "", ""


def logo_path(argv: list[str]) -> str:
    kind, ident = launch_target(argv)
    if kind == "flatpak":
        for base in FLATPAK_ICONS:
            for sub, ext in (("scalable", "svg"), ("512x512", "png"), ("256x256", "png"), ("128x128", "png")):
                p = base / sub / "apps" / f"{ident}.{ext}"
                if p.is_file():
                    return str(p)
    elif kind == "android":
        for ext in ("png", "webp"):
            p = ANDROID_ICONS / f"{ident}.{ext}"
            if p.is_file():
                return str(p)
    return ""


def letters(name: str) -> str:
    """Буквы для плитки без значка: «VK Видео» → «VK», «Kodi» → «K»."""
    words = name.split()
    if not words:
        return "?"
    first = words[0]
    if 1 < len(first) <= 3 and first.isupper():
        return first
    return first[0].upper()


def _req(data: dict[str, Any], key: str, typ: type | tuple[type, ...]) -> Any:
    if key not in data:
        raise ManifestError(f"нет обязательного поля '{key}'")
    value = data[key]
    if not isinstance(value, typ):
        raise ManifestError(f"поле '{key}' имеет неверный тип")
    return value


def _safe_child(base: Path, rel: str) -> Path:
    if not rel or rel.startswith("/") or "\\" in rel:
        raise ManifestError(f"небезопасный путь '{rel}'")
    resolved = (base / rel).resolve()
    if base.resolve() not in resolved.parents and resolved != base.resolve():
        raise ManifestError(f"путь '{rel}' выходит за пределы модуля")
    return resolved


PAUSE_KEY_RE = re.compile(r"^[A-Za-z0-9_]+(\+[A-Za-z0-9_]+){0,3}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def parse_manifest(data: Any, directory: Path) -> Manifest:
    if not isinstance(data, dict):
        raise ManifestError("манифест должен быть объектом")
    if _req(data, "schema_version", int) != SCHEMA_VERSION:
        raise ManifestError(f"поддерживается только schema_version={SCHEMA_VERSION}")
    app_id = _req(data, "id", str)
    if not ID_RE.match(app_id):
        raise ManifestError("id: только a-z, 0-9 и '-', до 48 символов")
    if directory.name != app_id:
        raise ManifestError(f"каталог модуля должен называться '{app_id}'")
    name = _req(data, "name", str).strip()
    if not 0 < len(name) <= 40:
        raise ManifestError("name: от 1 до 40 символов")
    category = _req(data, "category", str)
    if category not in CATEGORIES:
        raise ManifestError(f"category: допустимо {sorted(CATEGORIES)}")
    kind = data.get("kind", "app")
    if kind not in KINDS:
        raise ManifestError("kind: app или service")
    launch = _req(data, "launch", dict)
    argv = launch.get("argv")
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a and "\0" not in a for a in argv):
        raise ManifestError("launch.argv: непустой список строк")
    if launch.get("shell", False):
        raise ManifestError("launch.shell запрещён")
    adapter = data.get("adapter", "generic")
    if adapter not in ADAPTERS:
        raise ManifestError(f"adapter: допустимо {sorted(ADAPTERS)}")
    caps = data.get("capabilities", [])
    if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
        raise ManifestError("capabilities: список строк")
    known = [c for c in caps if c in CAPABILITIES]
    unknown = [c for c in caps if c not in CAPABILITIES]
    input_profile = data.get("input_profile", "remote")
    if input_profile not in INPUT_PROFILES:
        raise ManifestError(f"input_profile: допустимо {sorted(INPUT_PROFILES)}")
    icon_rel = data.get("icon")
    icon = None
    if icon_rel is not None:
        if not isinstance(icon_rel, str):
            raise ManifestError("icon: строка")
        icon = _safe_child(directory, icon_rel)
    colors = data.get("colors", ["#2b2d42", "#14151f"])
    if not (isinstance(colors, list) and len(colors) == 2 and all(isinstance(c, str) and COLOR_RE.match(c) for c in colors)):
        raise ManifestError("colors: два цвета вида #rrggbb")
    window = data.get("window", {})
    if not isinstance(window, dict):
        raise ManifestError("window: объект")
    if "wm_class" in window:
        try:
            re.compile(window["wm_class"])
        except (re.error, TypeError):
            raise ManifestError("window.wm_class: некорректное регулярное выражение") from None
    healthcheck = data.get("healthcheck", {})
    settings_schema = data.get("settings_schema", {})
    install = data.get("install", {})
    for key, value in (("healthcheck", healthcheck), ("settings_schema", settings_schema), ("install", install)):
        if not isinstance(value, dict):
            raise ManifestError(f"{key}: объект")
    media = data.get("media", {})
    if not isinstance(media, dict):
        raise ManifestError("media: объект")
    media_match = media.get("match", "")
    if not isinstance(media_match, str) or len(media_match) > 200:
        raise ManifestError("media.match: строка до 200 символов")
    if media_match:
        try:
            re.compile(media_match)
        except re.error:
            raise ManifestError("media.match: некорректное регулярное выражение") from None
    process_match = window.get("process_match", "")
    if not isinstance(process_match, str) or len(process_match) > 200:
        raise ManifestError("window.process_match: строка до 200 символов")
    if process_match:
        try:
            re.compile(process_match)
        except re.error:
            raise ManifestError("window.process_match: некорректное регулярное выражение") from None
    pause_key = media.get("pause_key", "")
    if not isinstance(pause_key, str) or (pause_key and not PAUSE_KEY_RE.match(pause_key)):
        raise ManifestError("media.pause_key: клавиша вида ctrl+p")
    version = str(data.get("version", "0"))
    tagline = str(data.get("tagline", ""))[:120]
    return Manifest(
        id=app_id, name=name, version=version, category=category, kind=kind, launch=list(argv),
        adapter=adapter, capabilities=known, input_profile=input_profile, icon=icon, colors=colors,
        tagline=tagline, window=window, healthcheck=healthcheck, settings_schema=settings_schema,
        install=install, directory=directory, unknown_capabilities=unknown, media_match=media_match,
        pause_key=pause_key, process_match=process_match,
    )


def load_manifest(path: Path) -> Manifest:
    if path.stat().st_size > 64 * 1024:
        raise ManifestError("манифест больше 64 КБ")
    try:
        data = json.loads(path.read_text("utf-8"))
    except json.JSONDecodeError as exc:
        raise ManifestError(f"некорректный JSON: {exc}") from None
    return parse_manifest(data, path.parent)
