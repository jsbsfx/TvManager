from .base import BaseAdapter
from .mpris import MprisAdapter


def get_adapter(name: str) -> BaseAdapter:
    """Адаптер по имени из манифеста. Неизвестные/ещё не реализованные — generic
    (пауза не поддерживается, используется заглушение звука потоков)."""
    if name in ("mpris", "chromium"):
        return MprisAdapter()
    return BaseAdapter()
