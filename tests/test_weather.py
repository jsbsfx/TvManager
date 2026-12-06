import os

from home_tv.config import Config
from home_tv.manager.weather import Weather, describe, load_secrets


async def _noop(*_):
    pass


def make(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "s"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "c"))
    return Weather(Config.load(), _noop)


def test_describe_fog_and_rain():
    assert describe(45, True)[0] == "Туман"
    assert describe(63, False)[0] == "Дождь"
    assert describe(999, True) == ("", "🌡️")


def test_ha_outdoor_has_priority_over_meteo(tmp_path, monkeypatch):
    w = make(tmp_path, monkeypatch)
    w._meteo = {"temp": -14.9, "code": 45, "is_day": True}
    w._ha = {"outdoor": -12.6, "indoor": 23.3}
    d = w.compose()
    assert d["outdoor"] == -12.6 and d["outdoor_source"] == "ha"
    assert d["indoor"] == 23.3 and d["condition"] == "Туман"


def test_meteo_fallback_when_ha_missing(tmp_path, monkeypatch):
    w = make(tmp_path, monkeypatch)
    w._meteo = {"temp": -14.9, "code": 0, "is_day": True}
    d = w.compose()
    assert d["outdoor"] == -14.9 and d["outdoor_source"] == "meteo" and d["indoor"] is None


def test_secrets_require_0600(tmp_path, monkeypatch):
    p = tmp_path / "secrets.toml"
    p.write_text('home_assistant_token = "x"\n')
    monkeypatch.setenv("HOME_TV_SECRETS", str(p))
    os.chmod(p, 0o644)
    assert load_secrets() == {}
    os.chmod(p, 0o600)
    assert load_secrets()["home_assistant_token"] == "x"


def test_first_refresh_fetches_even_right_after_boot(tmp_path, monkeypatch):
    import asyncio
    import time as _t
    w = make(tmp_path, monkeypatch)
    monkeypatch.setattr(_t, "monotonic", lambda: 5.0)  # 5 секунд после загрузки
    monkeypatch.setattr(w, "_fetch_meteo", lambda: {"temp": 1.0, "code": 0, "is_day": True})
    assert asyncio.run(w.refresh())["outdoor"] == 1.0
