"""Питание через logind (systemctl от пользователя активной локальной сессии)."""

from __future__ import annotations

from .proc import run

ACTIONS = {"suspend": "suspend", "reboot": "reboot", "poweroff": "poweroff"}
DANGEROUS = {"reboot", "poweroff"}


async def perform(action: str, confirmed: bool) -> None:
    if action not in ACTIONS:
        raise ValueError("неизвестное действие питания")
    if action in DANGEROUS and not confirmed:
        raise PermissionError("требуется подтверждение")
    code, _ = await run(["systemctl", ACTIONS[action]], timeout=10)
    if code != 0:
        raise RuntimeError(f"systemctl {action} завершился с кодом {code}")
