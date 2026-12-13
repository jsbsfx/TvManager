import asyncio

import pytest

from home_tv.webremote import auth

fastapi = pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from home_tv.webremote import app as webapp  # noqa: E402

BASE = "http://testserver"
H = {"Origin": BASE, "X-Home-TV": "1"}
WS_ORIGIN = "http://testserver"  # TestClient ставит Host: testserver для WebSocket


class FakeIPC:
    connected = True

    def __init__(self):
        self.calls = []

    async def call(self, method, params=None, timeout=15.0):
        self.calls.append((method, params))
        if method == "apps.list":
            return {"apps": [{"id": "kodi", "name": "Kodi", "state": "stopped", "installed": True,
                              "kind": "app", "colors": ["#000000", "#ffffff"], "icon": ""}]}
        if method == "status":
            return {"foreground": None, "audio": {"available": True, "volume": 20, "muted": False}}
        return {"ok": True}


@pytest.fixture()
def setup(tmp_path):
    remote = webapp.Remote({}, tmp_path, lambda: ("http://127.0.0.1:8088/", ["101", "010"]),
                           lambda: {"127.0.0.1", "testserver"})
    remote.ipc = FakeIPC()
    client = TestClient(webapp.create_app(remote, None, tmp_path), base_url=BASE, client=("127.0.0.1", 50000))
    return remote, client


def pair(remote, client):
    assert client.post("/api/pair/start", headers=H, json={}).status_code == 200
    pin = remote.pairing._pin
    r = client.post("/api/pair/confirm", headers=H, json={"pin": pin, "name": "iPhone"})
    assert r.status_code == 200
    return r


def test_local_ip_and_origin():
    assert auth.is_local_ip("192.168.1.20") and auth.is_local_ip("::ffff:10.0.0.1")
    assert not auth.is_local_ip("8.8.8.8") and not auth.is_local_ip("testclient")
    assert auth.origin_ok("http://192.168.1.50:8088", "192.168.1.50:8088")
    assert not auth.origin_ok("http://evil.example", "192.168.1.50:8088")
    assert not auth.origin_ok(None, "192.168.1.50:8088")


def test_pairing_one_time_and_attempts():
    t = [0.0]
    p = auth.Pairing(ttl=10, max_attempts=3, clock=lambda: t[0])
    pin = p.start()
    assert len(pin) == 6 and p.active
    assert not p.verify("x") and not p.verify("y") and not p.verify("z")
    assert not p.verify(pin)  # попытки исчерпаны — PIN сгорел
    pin = p.start()
    assert p.verify(pin) and not p.verify(pin)  # одноразовый
    pin = p.start()
    t[0] = 11
    assert not p.verify(pin)  # истёк


def test_devices_store_hash_only(tmp_path):
    d = auth.Devices(tmp_path / "devices.json")
    dev_id, token = d.add("iPhone\n  Pro")
    text = (tmp_path / "devices.json").read_text()
    assert token not in text and (tmp_path / "devices.json").stat().st_mode & 0o777 == 0o600
    assert d.check(token)["name"] == "iPhone Pro"
    assert auth.Devices(tmp_path / "devices.json").check(token)
    assert d.revoke(dev_id) and d.check(token) is None


def test_rate_limiter():
    t = [0.0]
    rl = auth.RateLimiter(rate=1, burst=2, clock=lambda: t[0])
    assert rl.allow("a") and rl.allow("a") and not rl.allow("a")
    t[0] = 1.0
    assert rl.allow("a")


def test_csrf_and_host_checks(setup):
    remote, client = setup
    assert client.post("/api/pair/start", json={}).status_code == 403                       # без заголовков
    assert client.post("/api/pair/start", headers={"Origin": "http://evil.example", "X-Home-TV": "1"},
                       json={}).status_code == 403
    assert client.get("/api/session", headers={"Host": "evil.example"}).status_code == 421  # DNS rebinding
    remote_client = TestClient(client.app, base_url=BASE, client=("8.8.8.8", 1))
    assert remote_client.get("/").status_code == 403


def test_pair_flow_and_devices(setup):
    remote, client = setup
    assert client.get("/api/session").json()["paired"] is False
    assert client.get("/api/devices").status_code == 401
    bad = client.post("/api/pair/start", headers=H, json={})
    assert bad.status_code in (200, 429)
    remote.pair_limit = auth.RateLimiter(rate=100, burst=100)
    r = pair(remote, client)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert ("pairing.show" in [m for m, _ in remote.ipc.calls])
    assert client.get("/api/session").json()["paired"] is True
    devs = client.get("/api/devices").json()
    assert len(devs["devices"]) == 1 and "token_sha256" not in devs["devices"][0]
    # неверный PIN
    remote.pairing.start()
    assert client.post("/api/pair/confirm", headers=H, json={"pin": "000000x"}).status_code == 403


def test_websocket_commands(setup):
    remote, client = setup
    pair(remote, client)
    with client.websocket_connect("/ws", headers={"Origin": WS_ORIGIN}) as ws:
        assert ws.receive_json()["type"] == "state"
        ws.send_json({"cmd": "key", "key": "ok"})
        ws.send_json({"cmd": "key", "key": "rm -rf"})
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"cmd": "sleep"})
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"cmd": "text", "text": "привет"})
        assert ws.receive_json() == {"type": "ack", "cmd": "text"}
    calls = remote.ipc.calls
    assert ("input.key", {"key": "ok"}) in calls and ("input.text", {"text": "привет"}) in calls
    assert not any(m == "power" for m, _ in calls)


def test_websocket_requires_session(setup):
    _remote, client = setup
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/ws", headers={"Origin": WS_ORIGIN}) as ws:
            ws.receive_json()
    assert e.value.code == 4401


def test_handle_command_validation():
    remote = webapp.Remote.__new__(webapp.Remote)
    remote.ipc = FakeIPC()
    remote.state = {"apps": [{"id": "kodi"}]}
    run = asyncio.run
    with pytest.raises(ValueError):
        run(webapp.handle_command(remote, {"cmd": "launch", "id": "other"}))
    with pytest.raises(ValueError):
        run(webapp.handle_command(remote, {"cmd": "volume", "delta": 50}))
    with pytest.raises(ValueError):
        run(webapp.handle_command(remote, {"cmd": "text", "text": "x" * 300}))
    run(webapp.handle_command(remote, {"cmd": "launch", "id": "kodi"}))
    assert remote.ipc.calls[-1][0] == "app.launch"
    # тачпад
    for bad in ({"cmd": "move", "dx": 1000, "dy": 0}, {"cmd": "move", "dx": "1", "dy": 0},
                {"cmd": "click", "button": "middle"}, {"cmd": "scroll", "dy": 0}):
        with pytest.raises(ValueError):
            run(webapp.handle_command(remote, bad))
    run(webapp.handle_command(remote, {"cmd": "move", "dx": 5, "dy": -3}))
    run(webapp.handle_command(remote, {"cmd": "click", "button": "right"}))
    run(webapp.handle_command(remote, {"cmd": "scroll", "dy": -2}))
    assert remote.ipc.calls[-3:] == [("input.pointer", {"dx": 5, "dy": -3}), ("input.click", {"button": "right"}),
                                     ("input.scroll", {"dy": -2})]


def test_icon_png_and_qr():
    from home_tv.webremote import server
    png = server.render_icon(32)
    assert png.startswith(b"\x89PNG") and b"IEND" in png
    pytest.importorskip("qrcode")
    rows = server.qr_rows("http://192.168.1.50:8088/")
    assert len(rows) == len(rows[0]) >= 21 and set("".join(rows)) <= {"0", "1"}


def test_tls_certificates(tmp_path):
    pytest.importorskip("cryptography")
    from cryptography import x509
    from home_tv.webremote import tls
    cert_p, key_p = tls.ensure_server(tmp_path, ["nuc", "nuc.local"], ["192.168.1.50"])
    assert key_p.stat().st_mode & 0o777 == 0o600 and (tmp_path / "ca.key").stat().st_mode & 0o777 == 0o600
    cert = x509.load_pem_x509_certificate(cert_p.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "nuc.local" in san.get_values_for_type(x509.DNSName)
    mtime = cert_p.stat().st_mtime_ns
    tls.ensure_server(tmp_path, ["nuc", "nuc.local"], ["192.168.1.50"])
    assert cert_p.stat().st_mtime_ns == mtime  # без изменений — не перевыпускается
    assert tls.ca_der(tmp_path)[:1] == b"\x30"


def test_apk_upload(setup, tmp_path, monkeypatch):
    remote, client = setup
    monkeypatch.setenv("HOME", str(tmp_path))
    hdr = dict(H, **{"Content-Type": "application/vnd.android.package-archive"})
    assert client.post("/api/apk", headers=hdr, content=b"PK\x03\x04data").status_code == 401   # не сопряжён
    remote.pair_limit = auth.RateLimiter(rate=100, burst=100)
    pair(remote, client)
    bad = client.post("/api/apk", headers=hdr, content=b"MZnotapk")
    assert bad.status_code == 400 and "APK" in bad.json()["error"]
    ok = client.post("/api/apk", headers=hdr, content=b"PK\x03\x04data")
    assert ok.status_code == 200
    method, params = remote.ipc.calls[-1]
    assert method == "android.install" and params["path"].endswith(".apk")
    assert (tmp_path / ".cache/home-tv/apk").stat().st_mode & 0o777 == 0o700
    # без CSRF-заголовка — отказ
    assert client.post("/api/apk", headers={"Origin": BASE}, content=b"PK\x03\x04").status_code == 403


def test_apk_badging_and_path(tmp_path, monkeypatch):
    from home_tv.manager import apk
    out = ("package: name='com.example.tv' versionCode='1'\napplication-label:'Example'\n"
           "application-label-ru:'Пример'\napplication: label='Example' icon='res/x.png'\n")
    assert apk.parse_badging(out) == ("com.example.tv", "Пример")
    assert apk.parse_badging("garbage") == ("", "")
    monkeypatch.setenv("HOME", str(tmp_path))
    d = apk.upload_dir()
    d.mkdir(parents=True)
    f = d / "a.apk"
    f.write_bytes(b"PK")
    assert apk.check_path(str(f)) == f
    for bad in (str(tmp_path / "a.apk"), str(d / "a.txt"), str(d / "../a.apk")):
        with pytest.raises(ValueError):
            apk.check_path(bad)
