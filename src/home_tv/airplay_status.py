"""Экран плитки «AirPlay»: имя приёмника, PIN и подсказка, как подключиться.

Сам приёмник работает постоянно (home-tv-airplay.service); этот экран только
информационный. Закрывается кнопками «Назад», «OK» и «Домой» пульта.
"""

from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import QByteArray, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

from .airplay import load_or_create_pin
from .config import Config

QML = r"""
import QtQuick
import QtQuick.Window

Window {
    id: win
    visible: true
    visibility: Window.FullScreen
    color: "#0b1b3a"
    title: "Home TV AirPlay"

    Item {
        anchors.fill: parent
        focus: true
        Keys.onPressed: (e) => {
            if ([Qt.Key_Escape, Qt.Key_Back, Qt.Key_Backspace, Qt.Key_Return, Qt.Key_Enter,
                 Qt.Key_Select, Qt.Key_HomePage].indexOf(e.key) >= 0) { e.accepted = true; Qt.quit() }
        }

        Column {
            anchors.centerIn: parent
            spacing: 36
            width: parent.width * 0.7

            Text { text: "AirPlay"; color: "white"; font.pixelSize: 84; font.weight: Font.DemiBold
                   anchors.horizontalCenter: parent.horizontalCenter }
            Text { text: info.active ? "Приёмник включён" : "Приёмник не запущен"
                   color: info.active ? "#7ee0a1" : "#ff8a8a"; font.pixelSize: 36
                   anchors.horizontalCenter: parent.horizontalCenter }
            Text {
                width: parent.width; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignHCenter
                color: "#dbe4ff"; font.pixelSize: 38; lineHeight: 1.3
                text: "На iPhone или iPad откройте Пункт управления → «Повтор экрана»\nи выберите «" + info.name + "».\nНа Mac — значок AirPlay в строке меню."
            }
            Text { visible: info.pin !== ""; text: "PIN для первого подключения"
                   color: "#9fb3e6"; font.pixelSize: 32; anchors.horizontalCenter: parent.horizontalCenter }
            Text { visible: info.pin !== ""; text: info.pin; color: "white"; font.pixelSize: 140
                   font.letterSpacing: 24; font.weight: Font.Bold; anchors.horizontalCenter: parent.horizontalCenter }
            Text { text: "Назад или OK — закрыть"; color: "#6f83b8"; font.pixelSize: 28
                   anchors.horizontalCenter: parent.horizontalCenter }
        }
    }
}
"""


def service_active() -> bool:
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", "--quiet", "home-tv-airplay.service"],
                           timeout=5, check=False)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def main() -> int:
    cfg = Config.load().get("airplay", {}) or {}
    info = {
        "name": str(cfg.get("name", "Home TV")),
        "pin": load_or_create_pin() if cfg.get("require_pin", True) else "",
        "active": service_active(),
    }
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    sys.argv[0] = "home-tv-airplay"  # WM_CLASS instance — по нему менеджер находит окно
    app = QGuiApplication(sys.argv)
    app.setApplicationName("home-tv-airplay")
    app.setDesktopFileName("home-tv-airplay")
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("info", info)
    engine.loadData(QByteArray(QML.encode("utf-8")), QUrl("airplay_status.qml"))
    if not engine.rootObjects():
        return 1
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
