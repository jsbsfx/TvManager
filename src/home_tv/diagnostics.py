"""home-tv-doctor: диагностика системы Home TV (только чтение)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .config import Config
from .registry import Registry, is_installed

OK, WARN, FAIL = "\033[32mOK\033[0m", "\033[33m!!\033[0m", "\033[31mFAIL\033[0m"


def sh(argv: list[str], timeout: float = 8.0, env: dict | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env)
        return p.returncode, (p.stdout + p.stderr)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)


def line(status: str, title: str, detail: str = "") -> None:
    print(f" [{status}] {title}" + (f": {detail}" if detail else ""))


def main() -> int:
    cfg = Config.load()
    tv_env = dict(os.environ, DISPLAY=os.environ.get("DISPLAY", ":0"))
    print("Home TV — диагностика\n")

    code, out = sh(["cat", "/etc/os-release"])
    m = re.search(r'PRETTY_NAME="([^"]+)"', out)
    line(OK, "ОС", m.group(1) if m else "?")

    code, out = sh(["xrandr", "--current"], env=tv_env)
    if code == 0:
        cur = re.search(r"^(\S+) connected.*?(\d+x\d+)\+", out, re.M)
        rate = re.search(r"(\d+\.\d+)\*", out)
        detail = f"{cur.group(1)} {cur.group(2)} @ {rate.group(1) if rate else '?'} Гц" if cur else "нет подключённого вывода"
        ok = bool(cur) and cur.group(2) == cfg.get("display.mode", "1920x1080")
        line(OK if ok else WARN, "Режим экрана", detail)
    else:
        line(WARN, "Режим экрана", "X-сессия недоступна (DISPLAY)")

    code, out = sh(["vainfo", "--display", "drm", "--device", "/dev/dri/renderD128"])
    profiles = sorted(set(re.findall(r"VAProfile(H264High|HEVCMain10|HEVCMain|VP9Profile0|VP9Profile2|AV1Profile0)\s*:\s*VAEntrypointVLD", out)))
    line(OK if code == 0 else FAIL, "VA-API (декодирование)", ", ".join(profiles) or out.strip()[:80])

    code, out = sh(["wpctl", "status"])
    sink = re.search(r"\*\s+\d+\.\s+(.+?)\s+\[vol", out)
    line(OK if sink and cfg.get("audio.sink_match", "HDMI") in sink.group(1) else WARN, "Звук по умолчанию",
         sink.group(1) if sink else "PipeWire недоступен (запускайте от пользователя tv)")

    for unit in ("home-tv-manager.service", "home-tv-launcher.service"):
        code, out = sh(["systemctl", "--user", "is-active", unit])
        line(OK if out.strip() == "active" else FAIL, unit, out.strip())

    reg = Registry([Path(p).expanduser() for p in cfg.get("apps.dirs", [])])
    reg.scan()
    line(OK if not reg.errors else WARN, "Модули приложений", f"{len(reg.apps)} загружено, {len(reg.errors)} отклонено")
    for path, err in reg.errors.items():
        line(FAIL, f"  {path}", err)
    for app in reg.ordered(cfg.get("ui.order", [])):
        line(OK if is_installed(app) else WARN, f"  {app.name}", "установлено" if is_installed(app) else "не установлено")

    for name, url in (("Plex", cfg.get("plex.server_url")), ("TorrServer", cfg.get("lampa.torrserver_url"))):
        if not url:
            continue
        code, out = sh(["curl", "-s", "-o", "/dev/null", "-m", "4", "-w", "%{http_code}", url.rstrip("/") + ("/identity" if name == "Plex" else "/echo")])
        line(OK if out.strip() == "200" else WARN, f"{name} ({url})", f"HTTP {out.strip()}")

    for tool in ("wmctrl", "xdotool", "gdbus", "flatpak"):
        line(OK if shutil.which(tool) else FAIL, f"утилита {tool}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
