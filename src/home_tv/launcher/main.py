"""TV Launcher: полноэкранная QML-оболочка в стиле tvOS."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

from .bridge import Bridge

QML_DIR = Path(__file__).resolve().parent / "qml"


def main() -> int:
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    # обновлённые .qml не должны подменяться старыми скомпилированными копиями (~/.cache/…/qmlcache)
    os.environ["QML_DISABLE_DISK_CACHE"] = "1"
    # Интерфейс нарисован под 1920×1080. На 1440p/4K масштаб даёт сам Qt по Xft.dpi
    # (его выставляет home_tv.display) — свой QT_SCALE_FACTOR не добавляем, иначе масштаб удвоится.
    app = QGuiApplication(sys.argv)
    app.setApplicationName("home-tv-launcher")
    app.setApplicationDisplayName("Home TV")
    app.setDesktopFileName("home-tv-launcher")
    font = QFont("Noto Sans")
    font.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)
    app.setFont(font)
    bridge = Bridge()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("tv", bridge)
    engine.rootContext().setContextProperty("screenshotMode", os.environ.get("HOME_TV_SCREENSHOT", ""))
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    if not engine.rootObjects():
        return 1
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
