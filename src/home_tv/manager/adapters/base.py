"""Единый контракт адаптера приложения.

Адаптер не управляет процессом напрямую (это делает lifecycle), а реализует
специфичные для клиента операции. Каждая операция возвращает подтверждение:
True — действие гарантированно выполнено, False — не поддерживается/не подтверждено.
Никаких «слепых» toggle: pause() не должен возобновлять остановленное видео.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from ..lifecycle import AppRuntime


class Adapter(Protocol):
    name: str

    async def pause(self, rt: "AppRuntime") -> bool: ...
    async def resume(self, rt: "AppRuntime") -> bool: ...
    async def status(self, rt: "AppRuntime") -> dict: ...
    async def healthcheck(self, rt: "AppRuntime") -> dict: ...


class BaseAdapter:
    name = "generic"

    async def pause(self, rt: "AppRuntime") -> bool:
        return False

    async def resume(self, rt: "AppRuntime") -> bool:
        return False

    async def status(self, rt: "AppRuntime") -> dict:
        return {}

    async def play_pause(self, rt: "AppRuntime") -> bool:
        """Переключение по явной команде пользователя (кнопка Play/Pause веб-пульта)."""
        return False

    async def healthcheck(self, rt: "AppRuntime") -> dict:
        return {"ok": True}
