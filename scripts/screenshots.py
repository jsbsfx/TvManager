#!/usr/bin/env python3
"""Скриншоты интерфейса для README — без телевизора и без личных данных.

Запускает настоящий лаунчер (Main.qml) в фоне (offscreen) с подставным мостом: плитки — из
модулей apps/, погода и устройства — демо-данные. Нажимает клавиши и сохраняет кадры.

    QT_QPA_PLATFORM=offscreen PYTHONPATH=src python3 scripts/screenshots.py docs/screenshots
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl
from PySide6.QtGui import QFont, QGuiApplication, QKeyEvent
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow  # noqa: F401 — корневое окно приходит как QQuickWindow (grabWindow)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from home_tv.launcher.bridge import Bridge  # noqa: E402
from home_tv.manifest import parse_manifest  # noqa: E402

QML = ROOT / "src/home_tv/launcher/qml/Main.qml"
ORDER = ["plex", "youtube", "lampa", "hdrezka-atv", "steamlink", "kodi", "retroarch", "airplay",
         "kinopoisk-atv", "rutube-atv", "vkvideo", "android"]


class DemoBridge(Bridge):
    """Мост без менеджера: данные задаются здесь, действия ничего не делают."""

    def _connect(self):   # noqa: D401 — не подключаться к сокету менеджера
        pass

    def _send(self, method, params=None):
        pass

    def set(self, **kw):
        for key, value in kw.items():
            setattr(self, "_" + key, value)
            {"apps": self.appsChanged, "ui": self.uiChanged, "status": self.statusChanged,
             "weather": self.weatherChanged, "devices": self.devicesChanged}[key].emit()


def demo_apps() -> list[dict]:
    apps = []
    for app_id in ORDER:
        path = ROOT / "apps" / app_id / "manifest.json"
        if not path.is_file():
            continue
        p = parse_manifest(json.loads(path.read_text("utf-8")), path.parent).public()
        p.update(installed=True, state="background" if app_id in ("plex", "youtube") else "stopped",
                 audio=app_id == "youtube", error="")
        apps.append(p)
    return apps


UI = {"theme": "dark", "animations": "off", "show_clock": True, "parallax": False, "background": "aurora",
      "columns": 5, "tile_labels": True, "tile_shape": "rounded", "freeze_after_s": 10,
      "auto_standby_min": 0, "screensaver_min": 10, "sleep_mode": "standby", "cec_volume": "tv"}
STATUS = {"network": {"addresses": [{"iface": "eno1", "ip": "192.168.1.50"}], "hostname": "home-tv", "online": True},
          "audio": {"available": True, "volume": 40, "muted": False},
          "display": {"resolution": "1080p", "available": ["720p", "1080p", "2160p"]}}
WEATHER = {"available": True, "place": "Москва", "outdoor": -3.4, "outdoor_source": "ha", "indoor": 22.5,
           "indoor_label": "Гостиная", "condition": "Небольшой снег", "icon": "🌨️", "wind": 3.0,
           "humidity": 80, "min": -6.0, "max": -2.0, "precip_prob": 60}
DEVICES = {
    "audio_auto": True,
    "outputs": [{"id": 51, "name": "hdmi", "kind": "hdmi", "title": "Телевизор (HDMI)", "default": True},
                {"id": 80, "name": "bluez_output.demo", "kind": "bluetooth", "title": "Наушники", "default": False}],
    "bluetooth": {"adapter": {"present": True, "powered": True, "discovering": False}, "scanning": False,
                  "devices": [{"mac": "00:00:00:00:00:01", "name": "Наушники", "icon": "audio-headphones",
                               "paired": True, "connected": True},
                              {"mac": "00:00:00:00:00:02", "name": "Wireless Controller", "icon": "input-gaming",
                               "paired": True, "connected": False}]},
    "wifi": {"available": True, "iface": "wlan0", "connected": "Home 5G", "signal": -48, "ip": "192.168.1.51",
             "saved": "Home 5G", "busy": "", "target": "", "error": "", "eth": "eno1", "eth_on": True,
             "networks": [{"ssid": "Home 5G", "signal": -48, "secure": True, "bars": 4},
                          {"ssid": "Home", "signal": -60, "secure": True, "bars": 3},
                          {"ssid": "Guest", "signal": -72, "secure": False, "bars": 2}]},
    "ha": {"url": "http://192.168.1.10:8123", "has_token": True, "status": "подключено",
           "outdoor": "sensor.outdoor_temperature", "indoor": "sensor.living_room_temperature",
           "indoor_label": "Гостиная", "place": "Москва", "sensors": [], "sensors_error": "", "cities": [], "busy": ""},
    "android_apps": [{"pkg": "ru.rutube.app", "label": "RUTUBE", "shown": True},
                     {"pkg": "ru.kinopoisk.tv", "label": "Кинопоиск", "shown": True},
                     {"pkg": "org.example.player", "label": "Плеер", "shown": False}],
}


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/screenshots")
    out.mkdir(parents=True, exist_ok=True)
    os.environ["QML_DISABLE_DISK_CACHE"] = "1"
    app = QGuiApplication(sys.argv)
    app.setFont(QFont("Noto Sans"))
    tv = DemoBridge()
    tv.set(apps=demo_apps(), ui=dict(UI), status=STATUS, weather=WEATHER, devices=DEVICES)
    tv._connected = True
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("tv", tv)
    engine.rootContext().setContextProperty("screenshotMode", "1")
    engine.load(QUrl.fromLocalFile(str(QML)))
    if not engine.rootObjects():
        return 1
    win = engine.rootObjects()[0]
    win.setProperty("inputReady", True)

    def key(k: int) -> None:
        for t in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QGuiApplication.sendEvent(win, QKeyEvent(t, k, Qt.KeyboardModifier.NoModifier))

    def shot(name: str) -> None:
        win.grabWindow().save(str(out / name))
        print("сохранён", out / name)

    def theme(name: str) -> None:
        tv.set(ui=dict(UI, theme=name))

    steps = [
        (1500, lambda: (key(Qt.Key.Key_Right), key(Qt.Key.Key_Right))),
        (1200, lambda: shot("home.png")),
        (100, lambda: key(Qt.Key.Key_Menu)),
        (1200, lambda: shot("settings.png")),
        (100, lambda: (key(Qt.Key.Key_Down), key(Qt.Key.Key_Down), key(Qt.Key.Key_Return))),
        (1200, lambda: shot("settings-sound.png")),
        (100, lambda: (key(Qt.Key.Key_Escape), key(Qt.Key.Key_Escape))),
        (300, lambda: theme("midnight")),
        (1200, lambda: shot("theme-midnight.png")),
        (300, lambda: theme("sand")),
        (1200, lambda: shot("theme-sand.png")),
        (300, lambda: theme("dark")),
        (100, lambda: tv.screensaver.emit(True)),
        (1200, lambda: shot("screensaver.png")),
        (100, app.quit),
    ]
    t = 0
    for delay, fn in steps:
        t += delay
        QTimer.singleShot(t, fn)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
