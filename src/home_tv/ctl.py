"""home-tv-ctl — CLI-клиент TV Manager (используется горячими клавишами Openbox).

Примеры:
  home-tv-ctl home
  home-tv-ctl menu
  home-tv-ctl volume +5 | -5 | mute
  home-tv-ctl launch plex
  home-tv-ctl apps
  home-tv-ctl status
"""

from __future__ import annotations

import json
import socket
import sys
import uuid

from . import protocol


def call(method: str, params: dict | None = None, timeout: float = 30.0) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(str(protocol.socket_path()))
        req_id = uuid.uuid4().hex[:12]
        s.sendall(protocol.encode(protocol.request(req_id, method, params)))
        buf = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                raise ConnectionError("соединение закрыто")
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                msg = protocol.decode(line)
                if msg.get("type") == "response" and msg.get("id") == req_id:
                    return msg


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(__doc__)
        return 2
    cmd, rest = args[0], args[1:]
    if cmd == "home":
        msg = call("home")
    elif cmd == "menu":
        msg = call("menu")
    elif cmd == "volume" and rest:
        if rest[0] == "mute":
            msg = call("volume.mute")
        else:
            msg = call("volume.change", {"delta": int(rest[0])})
    elif cmd == "launch" and rest:
        msg = call("app.launch", {"id": rest[0]}, timeout=120)
    elif cmd == "stop" and rest:
        msg = call("app.stop", {"id": rest[0]}, timeout=60)
    elif cmd == "apps":
        msg = call("apps.list")
    elif cmd == "status":
        msg = call("status")
    elif cmd == "power-key":
        msg = call("power.key")
    elif cmd == "weather":
        msg = call("weather.get")
    elif cmd == "rescan":
        msg = call("registry.rescan")
    else:
        print(__doc__)
        return 2
    print(json.dumps(msg.get("result") if msg.get("ok") else msg.get("error"), ensure_ascii=False, indent=1))
    return 0 if msg.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
