"""Ввод от веб-пульта: только фиксированный набор клавиш и печать текста.

Клавиши уходят активному окну через XTEST (xdotool), так же как от физического
пульта (USB HID): лаунчер и приложения обрабатывают их одинаково. Произвольные
keysym и команды не принимаются. Вводимый текст не логируется.
"""

from __future__ import annotations

import unicodedata

from .proc import run

KEYS = {
    "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "ok": "Return", "back": "Escape", "menu": "Menu",
    # перемотка — стрелки: во всех плеерах (Kodi, Plex, YouTube, Lampa) влево/вправо при
    # просмотре — шаг назад/вперёд; в меню они двигают фокус
    "rewind": "Left", "forward": "Right",
    "backspace": "BackSpace",
}
MAX_TEXT = 256


def clean_text(text: str) -> str:
    if not isinstance(text, str) or not text or len(text) > MAX_TEXT:
        raise ValueError(f"text: строка от 1 до {MAX_TEXT} символов")
    # управляющие символы (кроме пробела) не пропускаем: перевод строки — отдельная кнопка OK
    if any(unicodedata.category(c).startswith("C") for c in text):
        raise ValueError("text: управляющие символы запрещены")
    return text


async def key(name: str) -> bool:
    keysym = KEYS.get(name)
    if keysym is None:
        raise ValueError(f"неизвестная клавиша {name!r}")
    code, _ = await run(["xdotool", "key", "--clearmodifiers", keysym], timeout=5)
    return code == 0


async def raw_key(keysym: str) -> bool:
    """Только для внутренних вызовов менеджера (fallback Play/Pause)."""
    code, _ = await run(["xdotool", "key", "--clearmodifiers", keysym], timeout=5)
    return code == 0


async def type_text(text: str) -> bool:
    text = clean_text(text)
    code, _ = await run(["xdotool", "type", "--clearmodifiers", "--delay", "25", "--", text], timeout=30)
    return code == 0
