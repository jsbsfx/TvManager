"""Безопасность веб-пульта: сопряжение по одноразовому PIN, доверенные устройства,
ограничение частоты, проверка локальной сети и Origin.

Токен устройства (32 байта) отдаётся только в HttpOnly-cookie; на диске хранится
лишь его SHA-256. Файл устройств — 0600 в ~/.local/state/home-tv/webremote/.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

LOCAL_NETS = [ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16",
    "100.64.0.0/10", "::1/128", "fc00::/7", "fe80::/10")]


def is_local_ip(host: str | None) -> bool:
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in net for net in LOCAL_NETS)


def origin_ok(origin: str | None, host: str | None) -> bool:
    """Origin должен совпадать с Host (тот же адрес и порт), схема http/https."""
    if not origin or not host:
        return False
    parts = urlsplit(origin)
    return parts.scheme in ("http", "https") and parts.netloc.lower() == host.lower()


class Pairing:
    """Одноразовый PIN: короткий срок жизни и ограничение попыток."""

    def __init__(self, ttl: float = 120.0, max_attempts: int = 5, digits: int = 6,
                 clock: Callable[[], float] = time.monotonic):
        self.ttl, self.max_attempts, self.digits, self.clock = ttl, max_attempts, digits, clock
        self._pin: str | None = None
        self._expires = 0.0
        self._attempts = 0

    def start(self) -> str:
        self._pin = f"{secrets.randbelow(10 ** self.digits):0{self.digits}d}"
        self._expires = self.clock() + self.ttl
        self._attempts = 0
        return self._pin

    @property
    def active(self) -> bool:
        return self._pin is not None and self.clock() < self._expires

    def remaining(self) -> int:
        return max(0, int(self._expires - self.clock())) if self.active else 0

    def cancel(self) -> None:
        self._pin = None

    def verify(self, pin: str) -> bool:
        if not self.active:
            self._pin = None
            return False
        self._attempts += 1
        ok = isinstance(pin, str) and hmac.compare_digest(pin.encode(), self._pin.encode())
        if ok or self._attempts >= self.max_attempts:
            self._pin = None  # одноразовый; после исчерпания попыток — новый PIN
        return ok


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Devices:
    """Доверенные устройства: id, имя, хэш токена, даты."""

    def __init__(self, path: Path):
        self.path = path
        self.items: list[dict] = []
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text("utf-8"))
            self.items = [d for d in data.get("devices", []) if isinstance(d, dict) and "token_sha256" in d]
        except (OSError, ValueError):
            self.items = []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump({"devices": self.items}, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def add(self, name: str) -> tuple[str, str]:
        name = " ".join(str(name or "iPhone").split())[:40] or "iPhone"
        dev_id, token = secrets.token_hex(6), secrets.token_urlsafe(32)
        now = int(time.time())
        self.items.append({"id": dev_id, "name": name, "token_sha256": _hash(token),
                           "created": now, "last_seen": now})
        self._save()
        return dev_id, token

    def check(self, token: str | None) -> dict | None:
        if not token or len(token) > 100:
            return None
        h = _hash(token)
        for d in self.items:
            if hmac.compare_digest(d["token_sha256"], h):
                now = int(time.time())
                if now - d.get("last_seen", 0) > 3600:
                    d["last_seen"] = now
                    self._save()
                return d
        return None

    def public(self) -> list[dict]:
        return [{k: d[k] for k in ("id", "name", "created", "last_seen") if k in d} for d in self.items]

    def revoke(self, dev_id: str) -> bool:
        before = len(self.items)
        self.items = [d for d in self.items if d.get("id") != dev_id]
        if len(self.items) != before:
            self._save()
            return True
        return False


class RateLimiter:
    """Токен-бакет по ключу (IP или соединение)."""

    def __init__(self, rate: float, burst: float, clock: Callable[[], float] = time.monotonic):
        self.rate, self.burst, self.clock = rate, burst, clock
        self._b: dict[str, tuple[float, float]] = {}

    def allow(self, key: str, cost: float = 1.0) -> bool:
        now = self.clock()
        tokens, last = self._b.get(key, (self.burst, now))
        tokens = min(self.burst, tokens + (now - last) * self.rate)
        if tokens < cost:
            self._b[key] = (tokens, now)
            return False
        self._b[key] = (tokens - cost, now)
        if len(self._b) > 1000:  # не копим ключи бесконечно
            self._b = {k: v for k, v in self._b.items() if now - v[1] < 600}
        return True
