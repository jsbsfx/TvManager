"""Плитки Android на выбор: любое установленное в Waydroid приложение.

Установленные пакеты отмечает root-служба home-tv-waydroid-grant: файл
/var/lib/home-tv/android/<пакет>, внутри — название из APK. Для пакетов без своего модуля
(apps/*-atv со значком и цветами) плитка собирается здесь: буквы названия, цвет по пакету.
Какие Android-плитки показывать — ui.android_tiles (список пакетов; нет ключа — только
готовые модули, как раньше).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from .manifest import Manifest, parse_manifest

MARKS = Path("/var/lib/home-tv/android")
LAUNCHER = "/opt/home-tv/bin/home-tv-waydroid"
PKG_RE = re.compile(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+$")
# пары цветов градиента плитки (тёмные, под белые буквы)
PALETTE = [("#2563eb", "#0b1f4d"), ("#7c3aed", "#24104d"), ("#db2777", "#4a0d27"), ("#ea580c", "#4a1c05"),
           ("#16a34a", "#06301a"), ("#0891b2", "#06303b"), ("#4f46e5", "#1a1650"), ("#be123c", "#3f0716"),
           ("#0d9488", "#053330"), ("#9333ea", "#2e0d4d"), ("#475569", "#141a22"), ("#ca8a04", "#3d2a02")]


def installed(marks: Path = MARKS) -> list[dict]:
    """[{pkg, label}] установленных сторонних приложений Android."""
    out = []
    try:
        entries = sorted(marks.iterdir())
    except OSError:
        return []
    for f in entries:
        if not PKG_RE.match(f.name) or not f.is_file():
            continue
        try:
            label = f.read_text("utf-8", "replace").strip()[:60]
        except OSError:
            label = ""
        out.append({"pkg": f.name, "label": label if label and label.isprintable() else f.name})
    return out


def package_of(m: Manifest) -> str:
    return m.launch[1] if len(m.launch) > 1 and m.launch[0].endswith("home-tv-waydroid") else ""


def tile_id(pkg: str) -> str:
    base = "a-" + re.sub(r"[^a-z0-9]+", "-", pkg.lower()).strip("-")
    if len(base) > 48:
        base = base[:39] + "-" + hashlib.sha1(pkg.encode()).hexdigest()[:8]
    return base


def synth(pkg: str, label: str, directory: Path) -> Manifest:
    c1, c2 = PALETTE[int(hashlib.sha1(pkg.encode()).hexdigest(), 16) % len(PALETTE)]
    data: dict[str, Any] = {
        "schema_version": 1, "id": tile_id(pkg), "name": label, "version": "0.0.0",
        "category": "android", "kind": "app",
        "launch": {"argv": [LAUNCHER, pkg]},
        "adapter": "waydroid", "capabilities": ["focus", "back"], "input_profile": "android",
        "colors": [c1, c2], "tagline": "Android-приложение",
        "window": {"wm_class": "^N/A$", "shared": True, "fullscreen": True, "timeout_s": 30},
        "healthcheck": {"binary": str(MARKS / pkg)}, "settings_schema": {},
        "install": {"hint": "установлено в Android (Waydroid)", "status": "installed", "auto": True},
        "media": {"match": "(?i)waydroid|android"},
    }
    return parse_manifest(data, directory / data["id"])   # каталог модуля = id (виртуальный)
