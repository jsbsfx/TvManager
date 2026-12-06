"""Разрешение экрана: 720p / 1080p / 1440p / 4K.

Интерфейс лаунчера нарисован в координатах 1920×1080, поэтому на большем разрешении
он масштабируется: Xft.dpi подхватывают и Qt (лаунчер), и Chromium/GTK/Electron —
всё остаётся того же размера на экране, но чётче.

  home-tv-display apply   — применить сохранённое ui.resolution (autostart Openbox);
                            при ошибке — 1080p.
"""
from __future__ import annotations

import re
import subprocess
import sys

MODES = {"720p": (1280, 720), "1080p": (1920, 1080), "1440p": (2560, 1440), "2160p": (3840, 2160)}
DEFAULT = "1080p"
LABELS = {"720p": "720p (HD)", "1080p": "1080p (Full HD)", "1440p": "1440p (2K)", "2160p": "4K (2160p)"}


def normalize(res) -> str:
    return res if res in MODES else DEFAULT


def scale(res: str) -> float:
    return MODES[normalize(res)][1] / 1080


def _xrandr(*args: str, timeout: float = 15) -> tuple[int, str]:
    p = subprocess.run(["xrandr", *args], capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout


def output_and_modes() -> tuple[str | None, set[str]]:
    """Подключённый (основной) выход и его режимы."""
    code, out = _xrandr()
    if code != 0:
        return None, set()
    name, modes, best = None, set(), None
    for line in out.splitlines():
        m = re.match(r"^(\S+) connected( primary)?", line)
        if m:
            if best is None or m.group(2):
                best = m.group(1)
            name = m.group(1)
            continue
        if re.match(r"^\S", line):
            name = None
            continue
        if name == best and (mm := re.match(r"^\s+(\d+x\d+)\s", line)):
            modes.add(mm.group(1))
    return best, modes


def current() -> str | None:
    """Режим, включённый сейчас (из MODES), иначе None."""
    code, out = _xrandr()
    m = re.search(r"^\s+(\d+)x(\d+)\s+[\d.]+\*", out, re.M) if code == 0 else None
    if not m:
        return None
    wh = (int(m.group(1)), int(m.group(2)))
    return next((r for r, v in MODES.items() if v == wh), None)


def available() -> list[str]:
    _out, modes = output_and_modes()
    return [r for r, (w, h) in MODES.items() if f"{w}x{h}" in modes]


def apply(res: str) -> bool:
    res = normalize(res)
    out, modes = output_and_modes()
    w, h = MODES[res]
    mode = f"{w}x{h}"
    if not out or mode not in modes:
        return False
    ok = False
    for rate in ("60", "59.94", "50", None):
        args = ["--output", out, "--mode", mode] + (["--rate", rate] if rate else [])
        if _xrandr(*args)[0] == 0:
            ok = True
            break
    if ok:
        dpi = round(96 * scale(res))
        subprocess.run(["xrdb", "-merge"], input=f"Xft.dpi: {dpi}\n", text=True, timeout=5)
    return ok


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] != ["apply"]:
        print(__doc__)
        return 2
    from .config import Config
    res = normalize(Config.load().get("ui.resolution", DEFAULT))
    if apply(res):
        return 0
    return 0 if apply(DEFAULT) else 1


if __name__ == "__main__":
    sys.exit(main())
