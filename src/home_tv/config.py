"""Конфигурация: системный TOML + пользовательские переопределения.

Порядок слияния (поздний перекрывает ранний):
  1. config/default.toml из пакета/репозитория
  2. /etc/home-tv/config.toml           (системный, правит администратор)
  3. ~/.config/home-tv/config.toml       (пользовательский)
  4. ~/.local/state/home-tv/ui.json      (настройки, изменённые с пульта)

Секреты хранятся отдельно в ~/.config/home-tv/secrets.toml (0600) и сюда не попадают.
"""

from __future__ import annotations

import copy
import json
import re
import os
import tomllib
from pathlib import Path
from typing import Any

REPO_DEFAULT = Path(__file__).resolve().parents[2] / "config" / "default.toml"
INSTALLED_DEFAULT = Path("/opt/home-tv/config/default.toml")
SYSTEM_CONFIG = Path("/etc/home-tv/config.toml")


def user_config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "home-tv"


def user_state_dir() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "home-tv"


def deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _load_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open("rb") as fh:
        return tomllib.load(fh)


def default_path() -> Path:
    env = os.environ.get("HOME_TV_DEFAULT_CONFIG")
    if env:
        return Path(env)
    return REPO_DEFAULT if REPO_DEFAULT.is_file() else INSTALLED_DEFAULT


AUTOCLOSE_MIN = (0, 5, 10, 15, 30, 60, 120)  # 0 — не закрывать
FREEZE_AFTER_S = (0, 1, 5, 10, 30, 60)  # сон приложений в фоне, секунды; 0 — выкл., 1 — сразу
THEMES = ("dark", "oled", "graphite", "midnight", "nord", "forest", "sunset", "light", "sand", "lavender")
AUTO_STANDBY_MIN = (0, 60, 180, 1440, 2880, 4320)  # ожидание при простое; 0 — нет


class Config:
    """Слитая конфигурация с сохранением UI-настроек отдельно."""

    UI_KEYS = {"ui"}  # разделы, которые можно менять с пульта

    def __init__(self, data: dict[str, Any], ui_state_path: Path):
        self.data = data
        self.ui_state_path = ui_state_path

    @classmethod
    def load(cls, extra: list[Path] | None = None) -> "Config":
        data = _load_toml(default_path())
        for path in [SYSTEM_CONFIG, user_config_dir() / "config.toml", *(extra or [])]:
            data = deep_merge(data, _load_toml(path))
        ui_path = user_state_dir() / "ui.json"
        if ui_path.is_file():
            try:
                ui = json.loads(ui_path.read_text("utf-8"))
                if isinstance(ui, dict):
                    data = deep_merge(data, {"ui": ui})
            except (OSError, json.JSONDecodeError):
                pass
        return cls(data, ui_path)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set_ui(self, key: str, value: Any) -> None:
        allowed = {
            "theme": lambda v: v in THEMES,
            "tile_shape": lambda v: v in ("rounded", "square", "soft"),
            "screensaver_min": lambda v: v in (0, 5, 10, 30) and not isinstance(v, bool),
            "animations": lambda v: v in ("full", "reduced", "off"),
            "show_clock": lambda v: isinstance(v, bool),
            "parallax": lambda v: isinstance(v, bool),
            "tile_labels": lambda v: isinstance(v, bool) or v == "below",  # true — на плитке, "below" — под ней
            "keep_alive": lambda v: isinstance(v, bool),
            "window_fade": lambda v: isinstance(v, bool),
            "resolution": lambda v: v in ("720p", "1080p", "1440p", "2160p"),
            "background": lambda v: isinstance(v, str) and len(v) < 32,
            "columns": lambda v: v in (4, 5) and not isinstance(v, bool),
            "autoclose_min": lambda v: v in AUTOCLOSE_MIN and not isinstance(v, bool),
            "android_autoclose_min": lambda v: v in AUTOCLOSE_MIN and not isinstance(v, bool),
            "freeze_after_s": lambda v: v in FREEZE_AFTER_S and not isinstance(v, bool),
            "auto_standby_min": lambda v: v in AUTO_STANDBY_MIN and not isinstance(v, bool),
            "cec_sleep_with_tv": lambda v: isinstance(v, bool),
            "cec_tv_power": lambda v: isinstance(v, bool),
            "cec_volume": lambda v: v in ("tv", "box"),
            "audio_auto": lambda v: isinstance(v, bool),
            "gamepad_nav": lambda v: isinstance(v, bool),
            "wake_tv_on_input": lambda v: isinstance(v, bool),
            "sleep_mode": lambda v: v in ("standby", "suspend"),
            # Home Assistant и погода — из настроек лаунчера (перекрывают config.toml)
            "ha_url": lambda v: v == "" or (isinstance(v, str) and len(v) <= 200
                                            and re.fullmatch(r"https?://[A-Za-z0-9.\-\[\]:]+(/[^\s]*)?", v) is not None),
            "ha_outdoor": lambda v: v == "" or (isinstance(v, str) and re.fullmatch(r"[a-z_]+\.[a-z0-9_]{1,100}", v) is not None),
            "ha_indoor": lambda v: v == "" or (isinstance(v, str) and re.fullmatch(r"[a-z_]+\.[a-z0-9_]{1,100}", v) is not None),
            "ha_indoor_label": lambda v: isinstance(v, str) and 0 < len(v) <= 40 and v.isprintable(),
            "weather_place": lambda v: isinstance(v, str) and 0 < len(v) <= 80 and v.isprintable(),
            "weather_lat": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and -90 <= v <= 90,
            "weather_lon": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and -180 <= v <= 180,
            "max_apps": lambda v: isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10,  # 0 — без ограничений
            "order": lambda v: isinstance(v, list) and all(isinstance(x, str) and len(x) < 64 for x in v) and len(v) < 200,
            "android_tiles": lambda v: isinstance(v, list) and len(v) <= 200 and all(
                isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+", x) for x in v),
            "hidden": lambda v: isinstance(v, list) and all(isinstance(x, str) and len(x) < 64 for x in v) and len(v) < 200,
        }
        check = allowed.get(key)
        if check is None or not check(value):
            raise ValueError(f"недопустимая настройка {key}")
        self.data.setdefault("ui", {})[key] = value
        self.ui_state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.ui_state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data["ui"], ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, self.ui_state_path)
