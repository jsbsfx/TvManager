from .base import BaseAdapter
from .kodi import KodiAdapter
from .mpris import MprisAdapter


def get_adapter(name: str) -> BaseAdapter:
    """Адаптер по имени из манифеста. Неизвестные/ещё не реализованные — generic
    (пауза не поддерживается, используется заглушение звука потоков)."""
    if name in ("mpris", "chromium"):
        return MprisAdapter()
    if name == "kodi":
        return KodiAdapter()
    return BaseAdapter()
