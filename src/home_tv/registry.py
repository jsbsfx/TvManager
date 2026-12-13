"""Реестр модулей: автообнаружение, валидация, порядок, скрытие.

Ошибка одного модуля не ломает остальные — она попадает в registry.errors.
Пользовательский модуль с тем же id перекрывает системный.
"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import android_apps
from .manifest import Manifest, ManifestError, load_manifest

log = logging.getLogger(__name__)


@dataclass
class Registry:
    dirs: list[Path]
    apps: dict[str, Manifest] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    android_marks: Path | None = None   # каталог отметок Android-приложений (менеджер: android_apps.MARKS)

    def scan(self) -> None:
        apps: dict[str, Manifest] = {}
        errors: dict[str, str] = {}
        for base in self.dirs:
            base = base.expanduser()
            if not base.is_dir():
                continue
            for mdir in sorted(p for p in base.iterdir() if p.is_dir()):
                mpath = mdir / "manifest.json"
                if not mpath.is_file():
                    continue
                try:
                    manifest = load_manifest(mpath)
                except (ManifestError, OSError) as exc:
                    errors[str(mpath)] = str(exc)
                    log.warning("модуль %s отклонён: %s", mpath, exc)
                    continue
                if manifest.unknown_capabilities:
                    log.info("модуль %s: неизвестные возможности %s помечены неподдерживаемыми",
                             manifest.id, manifest.unknown_capabilities)
                apps[manifest.id] = manifest  # поздний каталог перекрывает ранний
        # плитки для установленных Android-приложений без своего модуля (показ — по выбору)
        claimed = {android_apps.package_of(m) for m in apps.values()} - {""}
        for item in (android_apps.installed(self.android_marks) if self.android_marks else []):
            if item["pkg"] in claimed:
                continue
            try:
                m = android_apps.synth(item["pkg"], item["label"], self.dirs[0].expanduser())
            except ManifestError as exc:
                errors[item["pkg"]] = str(exc)
                continue
            apps.setdefault(m.id, m)
        self.apps = apps
        self.errors = errors

    def ordered(self, order: list[str], hidden: list[str] | None = None) -> list[Manifest]:
        hidden_set = set(hidden or [])
        seen: set[str] = set()
        result: list[Manifest] = []
        for app_id in order:
            if app_id in self.apps and app_id not in seen:
                seen.add(app_id)
                if app_id not in hidden_set:
                    result.append(self.apps[app_id])
        for app_id in sorted(self.apps):
            if app_id not in seen and app_id not in hidden_set:
                result.append(self.apps[app_id])
        return result


def is_installed(manifest: Manifest) -> bool:
    """Проверка установленности по healthcheck.binary либо по launch.argv[0]."""
    probe = manifest.healthcheck.get("binary") or manifest.launch[0]
    if "/" in probe:
        return Path(probe).expanduser().exists()
    return shutil.which(probe) is not None
