"""AirPlay-приёмник на UxPlay (служба home-tv-airplay.service).

  home-tv-airplay serve   — exec uxplay с параметрами из секции [airplay]
  home-tv-airplay pin     — напечатать PIN (создаётся при первом запуске)

PIN хранится в ~/.config/home-tv/airplay.pin (0600) и показывается на экране
плитки «AirPlay». С -reg UxPlay запоминает устройства, уже вводившие PIN.
Когда клиент подключён, UxPlay ведёт файл ~/.uxplay.dacp (-dacp); по нему
TV Manager узнаёт о начале повтора экрана и ставит текущее приложение на паузу.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import sys
from pathlib import Path

from .config import Config, user_config_dir

NAME_RE = re.compile(r"^[\w .'-]{1,40}$")
PIN_RE = re.compile(r"^[0-9]{4}$")


def pin_path() -> Path:
    return user_config_dir() / "airplay.pin"


def dacp_path(home: str | None = None) -> Path:
    return Path(home or Path.home()) / ".uxplay.dacp"


def load_or_create_pin(path: Path | None = None) -> str:
    path = path or pin_path()
    try:
        pin = path.read_text("ascii").strip()
        if PIN_RE.match(pin):
            return pin
    except (OSError, UnicodeDecodeError):
        pass
    pin = f"{secrets.randbelow(10000):04d}"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(pin + "\n")
    return pin


def build_argv(cfg: dict, pin: str | None, home: str) -> list[str]:
    name = str(cfg.get("name", "Home TV"))
    if not NAME_RE.match(name):
        raise ValueError(f"недопустимое имя AirPlay: {name!r}")
    argv = ["uxplay", "-n", name, "-nh", "-fs", "-reset", "15",
            "-dacp", str(dacp_path(home))]
    if cfg.get("h265", False):
        argv.append("-h265")
    if cfg.get("hls", True):
        # видео из приложения YouTube на iPhone приходит ссылкой на поток (HLS), а не повтором экрана
        argv.append("-hls")
    if pin is not None:
        if not PIN_RE.match(pin):
            raise ValueError("PIN: 4 цифры")
        argv += ["-pin", pin, "-reg"]
    return argv


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else "serve"
    cfg = Config.load().get("airplay", {}) or {}
    if cmd == "pin":
        print(load_or_create_pin() if cfg.get("require_pin", True) else "")
        return 0
    if cmd != "serve":
        print(__doc__)
        return 2
    if not cfg.get("enabled", False):
        print("AirPlay отключён в конфигурации ([airplay] enabled = false)")
        return 0
    if not shutil.which("uxplay"):
        print("uxplay не установлен", file=sys.stderr)
        return 1
    try:
        dacp_path().unlink()  # след прошлого сеанса, иначе менеджер решит, что клиент подключён
    except FileNotFoundError:
        pass
    pin = load_or_create_pin() if cfg.get("require_pin", True) else None
    full = build_argv(cfg, pin, str(Path.home()))
    if shutil.which("stdbuf"):
        # без построчной буферизации вывод uxplay не доходит до журнала systemd
        full = ["stdbuf", "-oL", "-eL", *full]
    os.execvp(full[0], full)
    return 1  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
