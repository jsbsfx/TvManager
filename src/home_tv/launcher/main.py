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
    # интерфейс нарисован под 1920×1080: на 1440p/4K масштабируем, чтобы он был того же размера
    try:
        from ..config import Config
        from .. import display
        factor = display.scale(Config.load().get("ui.resolution", display.DEFAULT))
        if factor != 1.0:
            os.environ.setdefault("QT_SCALE_FACTOR", f"{factor:.4f}")
    except Exception:  # noqa: BLE001 — без масштаба лаунчер всё равно должен запуститься
        pass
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
