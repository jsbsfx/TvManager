"""Погода для лаунчера.

- Осадки/явления (туман, дождь, снег…), ветер и прогноз на сегодня — Open-Meteo (без ключа).
- Температура на улице и в доме — Home Assistant REST API, если настроен токен.
  Если HA недоступен, уличная температура берётся из Open-Meteo.

Токен HA хранится только в ~/.config/home-tv/secrets.toml (0600) и не пишется в логи.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..config import Config, user_config_dir

log = logging.getLogger(__name__)

# WMO weather codes → (описание, эмодзи день, эмодзи ночь)
WMO: dict[int, tuple[str, str, str]] = {
    0: ("Ясно", "☀️", "🌙"),
    1: ("Преимущественно ясно", "🌤️", "🌙"),
    2: ("Переменная облачность", "⛅", "☁️"),
    3: ("Пасмурно", "☁️", "☁️"),
    45: ("Туман", "🌫️", "🌫️"),
    48: ("Изморозь, туман", "🌫️", "🌫️"),
    51: ("Слабая морось", "🌦️", "🌧️"),
    53: ("Морось", "🌦️", "🌧️"),
    55: ("Сильная морось", "🌧️", "🌧️"),
    56: ("Ледяная морось", "🌧️", "🌧️"),
    57: ("Сильная ледяная морось", "🌧️", "🌧️"),
    61: ("Небольшой дождь", "🌦️", "🌧️"),
    63: ("Дождь", "🌧️", "🌧️"),
    65: ("Сильный дождь", "🌧️", "🌧️"),
    66: ("Ледяной дождь", "🌧️", "🌧️"),
    67: ("Сильный ледяной дождь", "🌧️", "🌧️"),
    71: ("Небольшой снег", "🌨️", "🌨️"),
    73: ("Снег", "🌨️", "🌨️"),
    75: ("Сильный снег", "❄️", "❄️"),
    77: ("Снежные зёрна", "🌨️", "🌨️"),
    80: ("Ливень", "🌦️", "🌧️"),
    81: ("Ливень", "🌧️", "🌧️"),
    82: ("Сильный ливень", "⛈️", "⛈️"),
    85: ("Снегопад", "🌨️", "🌨️"),
    86: ("Сильный снегопад", "❄️", "❄️"),
    95: ("Гроза", "⛈️", "⛈️"),
    96: ("Гроза с градом", "⛈️", "⛈️"),
    99: ("Сильная гроза с градом", "⛈️", "⛈️"),
}


def describe(code: int | None, is_day: bool) -> tuple[str, str]:
    text, day, night = WMO.get(int(code) if code is not None else -1, ("", "🌡️", "🌡️"))
    return text, (day if is_day else night)


def load_secrets() -> dict[str, Any]:
    path = Path(os.environ.get("HOME_TV_SECRETS", user_config_dir() / "secrets.toml"))
    if not path.is_file():
        return {}
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        log.warning("secrets.toml доступен группе/другим — права должны быть 0600; файл проигнорирован")
        return {}
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        log.warning("secrets.toml не читается")
        return {}


def _get_json(url: str, headers: dict[str, str] | None = None, timeout: float = 8.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "home-tv", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 — URL из конфига
        return json.load(resp)


def _num(value: Any) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v == v else None  # NaN


class Weather:
    def __init__(self, config: Config, emit: Callable[[str, dict], Awaitable[None]]):
        self.config = config
        self.emit = emit
        self.data: dict[str, Any] = {"available": False}
        self._meteo: dict[str, Any] = {}
        self._meteo_at: float | None = None  # monotonic() после загрузки может быть мал
        self._ha: dict[str, Any] = {}
        self.ha_status = ""

    def setting(self, ui_key: str, cfg_key: str, default: Any = None) -> Any:
        """Значение из настроек лаунчера (ui.json), иначе из config.toml."""
        v = self.config.get(f"ui.{ui_key}")
        return v if v not in (None, "") else self.config.get(cfg_key, default)

    def ha_url(self) -> str:
        return str(self.setting("ha_url", "home_assistant.url", "") or "").rstrip("/")

    def reset(self) -> None:
        """Настройки изменились — обновить сразу."""
        self._meteo_at = None
        self._ha = {}

    # ---------- Open-Meteo ----------
    def _fetch_meteo(self) -> dict[str, Any]:
        lat = self.setting("weather_lat", "weather.latitude")
        lon = self.setting("weather_lon", "weather.longitude")
        q = urllib.parse.urlencode({
            "latitude": lat, "longitude": lon,
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m,is_day",
            "daily": "temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max",
            "forecast_days": 1, "wind_speed_unit": "ms", "timezone": "auto",
        })
        raw = _get_json(f"https://api.open-meteo.com/v1/forecast?{q}")
        cur = raw.get("current", {})
        daily = raw.get("daily", {})
        first = lambda key: (daily.get(key) or [None])[0]  # noqa: E731
        return {
            "temp": _num(cur.get("temperature_2m")),
            "feels": _num(cur.get("apparent_temperature")),
            "code": cur.get("weather_code"),
            "is_day": bool(cur.get("is_day", 1)),
            "wind": _num(cur.get("wind_speed_10m")),
            "humidity": _num(cur.get("relative_humidity_2m")),
            "max": _num(first("temperature_2m_max")),
            "min": _num(first("temperature_2m_min")),
            "precip_prob": _num(first("precipitation_probability_max")),
        }

    # ---------- Home Assistant ----------
    def _fetch_ha(self, token: str) -> dict[str, Any]:
        base = self.ha_url()
        out: dict[str, Any] = {}
        for key, ui_key, cfg_key in (("outdoor", "ha_outdoor", "outdoor_entity"), ("indoor", "ha_indoor", "indoor_entity")):
            entity = self.setting(ui_key, f"home_assistant.{cfg_key}", "")
            if not entity:
                continue
            state = _get_json(f"{base}/api/states/{urllib.parse.quote(entity)}",
                              {"Authorization": f"Bearer {token}"}, timeout=5)
            out[key] = _num(state.get("state"))
        return out

    def compose(self) -> dict[str, Any]:
        m, ha = self._meteo, self._ha
        outdoor = ha.get("outdoor") if ha.get("outdoor") is not None else m.get("temp")
        text, icon = describe(m.get("code"), m.get("is_day", True))
        return {
            "available": bool(m) or bool(ha),
            "place": self.setting("weather_place", "weather.place", ""),
            "outdoor": outdoor,
            "outdoor_source": "ha" if ha.get("outdoor") is not None else ("meteo" if m else ""),
            "indoor": ha.get("indoor"),
            "indoor_label": self.setting("ha_indoor_label", "home_assistant.indoor_label", "Дома"),
            "condition": text,
            "icon": icon,
            "wind": m.get("wind"),
            "humidity": m.get("humidity"),
            "min": m.get("min"),
            "max": m.get("max"),
            "precip_prob": m.get("precip_prob"),
            "updated": int(time.time()),
        }

    async def refresh(self) -> dict[str, Any]:
        meteo_every = float(self.config.get("weather.refresh_min", 15)) * 60
        if self.setting("weather_lat", "weather.latitude") is not None and (self._meteo_at is None or time.monotonic() - self._meteo_at > meteo_every):
            try:
                self._meteo = await asyncio.to_thread(self._fetch_meteo)
                self._meteo_at = time.monotonic()
            except Exception as exc:  # сеть недоступна — оставляем прошлые данные
                log.info("Open-Meteo недоступен: %s", type(exc).__name__)
                # пока данных нет (сеть ещё поднимается после загрузки) — повтор на следующем цикле,
                # иначе через 2 минуты
                self._meteo_at = None if not self._meteo else time.monotonic() - meteo_every + 120
        token = load_secrets().get("home_assistant_token")
        if token and self.ha_url():
            try:
                self._ha = await asyncio.to_thread(self._fetch_ha, str(token))
                self.ha_status = "подключено"
            except urllib.error.HTTPError as exc:
                self.ha_status = "неверный токен" if exc.code in (401, 403) else (
                    "датчик не найден" if exc.code == 404 else f"ошибка HTTP {exc.code}")
                log.info("Home Assistant: %s", self.ha_status)
                self._ha = {}
            except Exception as exc:
                self.ha_status = "нет связи"
                log.info("Home Assistant недоступен: %s", type(exc).__name__)
                self._ha = {}
        else:
            self.ha_status = "не настроен" if not self.ha_url() else "нет токена"
        self.data = self.compose()
        return self.data

    async def loop(self) -> None:
        while True:
            if self.config.get("weather.enabled", True):
                before = {k: v for k, v in self.data.items() if k != "updated"}
                data = await self.refresh()
                if {k: v for k, v in data.items() if k != "updated"} != before:
                    await self.emit("weather", data)
            incomplete = not self._meteo or (bool(load_secrets().get("home_assistant_token")) and not self._ha)
            await asyncio.sleep(15.0 if incomplete else float(self.config.get("home_assistant.refresh_s", 60)))


# ---------- настройка из лаунчера ----------
def secrets_path() -> Path:
    return Path(os.environ.get("HOME_TV_SECRETS", user_config_dir() / "secrets.toml"))


def _toml_str(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)   # базовая строка TOML = строка JSON


def save_token(token: str) -> None:
    """Токен HA → secrets.toml (0600), остальные ключи (plex_token…) сохраняются. Не логируется."""
    token = token.strip()
    if token and (len(token) > 4096 or any(c.isspace() or not c.isprintable() for c in token)):
        raise ValueError("токен — одна строка без пробелов")
    data = {k: v for k, v in load_secrets().items() if isinstance(v, (str, int, float, bool))}
    if token:
        data["home_assistant_token"] = token
    else:
        data.pop("home_assistant_token", None)
    path = secrets_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Home TV: секреты (0600). Не коммитить."]
    for k, v in data.items():
        if isinstance(v, str):
            lines.append(f"{k} = {_toml_str(v)}")
        elif isinstance(v, bool):
            lines.append(f"{k} = {'true' if v else 'false'}")
        else:
            lines.append(f"{k} = {v}")
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def parse_sensors(states: list) -> list[dict]:
    """/api/states → датчики температуры (°C/°F или device_class temperature), с понятным именем."""
    out = []
    for st in states if isinstance(states, list) else []:
        eid = str(st.get("entity_id", ""))
        attrs = st.get("attributes") or {}
        unit = str(attrs.get("unit_of_measurement", ""))
        if not eid.startswith("sensor.") or not (attrs.get("device_class") == "temperature" or unit in ("°C", "°F")):
            continue
        out.append({"id": eid, "name": str(attrs.get("friendly_name") or eid)[:80],
                    "state": _num(st.get("state")), "unit": unit})
    out.sort(key=lambda x: x["name"].lower())
    return out[:150]


def fetch_sensors(base: str, token: str) -> list[dict]:
    return parse_sensors(_get_json(f"{base}/api/states", {"Authorization": f"Bearer {token}"}, timeout=8))


def parse_cities(raw: dict) -> list[dict]:
    out = []
    for r in (raw or {}).get("results") or []:
        lat, lon = _num(r.get("latitude")), _num(r.get("longitude"))
        if lat is None or lon is None or not r.get("name"):
            continue
        where = ", ".join(str(x) for x in (r.get("admin1"), r.get("country")) if x)
        out.append({"name": str(r["name"])[:80], "where": where[:120], "lat": round(lat, 4), "lon": round(lon, 4)})
    return out[:10]


def geocode(query: str) -> list[dict]:
    """Город → координаты (геокодер Open-Meteo, без ключа)."""
    query = query.strip()
    if not 2 <= len(query) <= 80:
        raise ValueError("название — от 2 до 80 символов")
    q = urllib.parse.urlencode({"name": query, "count": 10, "language": "ru", "format": "json"})
    return parse_cities(_get_json(f"https://geocoding-api.open-meteo.com/v1/search?{q}", timeout=8))
