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

    # ---------- Open-Meteo ----------
    def _fetch_meteo(self) -> dict[str, Any]:
        lat = self.config.get("weather.latitude")
        lon = self.config.get("weather.longitude")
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
        base = str(self.config.get("home_assistant.url", "")).rstrip("/")
        out: dict[str, Any] = {}
        for key, cfg_key in (("outdoor", "outdoor_entity"), ("indoor", "indoor_entity")):
            entity = self.config.get(f"home_assistant.{cfg_key}", "")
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
            "place": self.config.get("weather.place", ""),
            "outdoor": outdoor,
            "outdoor_source": "ha" if ha.get("outdoor") is not None else ("meteo" if m else ""),
            "indoor": ha.get("indoor"),
            "indoor_label": self.config.get("home_assistant.indoor_label", "Дома"),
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
        if self.config.get("weather.latitude") is not None and (self._meteo_at is None or time.monotonic() - self._meteo_at > meteo_every):
            try:
                self._meteo = await asyncio.to_thread(self._fetch_meteo)
                self._meteo_at = time.monotonic()
            except Exception as exc:  # сеть недоступна — оставляем прошлые данные
                log.info("Open-Meteo недоступен: %s", type(exc).__name__)
                # пока данных нет (сеть ещё поднимается после загрузки) — повтор на следующем цикле,
                # иначе через 2 минуты
                self._meteo_at = None if not self._meteo else time.monotonic() - meteo_every + 120
        token = load_secrets().get("home_assistant_token")
        if token and self.config.get("home_assistant.url"):
            try:
                self._ha = await asyncio.to_thread(self._fetch_ha, str(token))
            except Exception as exc:
                log.info("Home Assistant недоступен: %s", type(exc).__name__)
                self._ha = {}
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
