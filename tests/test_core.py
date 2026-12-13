import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from home_tv import protocol
from home_tv.config import Config, deep_merge
from home_tv.manifest import ManifestError, load_manifest, parse_manifest
from home_tv.registry import Registry

REPO = Path(__file__).resolve().parents[1]


def good(app_id="demo", **over):
    m = {"schema_version": 1, "id": app_id, "name": "Demo", "category": "video",
         "launch": {"argv": ["true"]}, "icon": "icon.svg"}
    m.update(over)
    return m


def write_module(base: Path, data: dict, name: str | None = None) -> Path:
    d = base / (name or data["id"])
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps(data))
    (d / "icon.svg").write_text("<svg/>")
    return d


# ---------- манифесты ----------
def test_all_repo_manifests_valid():
    reg = Registry([REPO / "apps"])
    reg.scan()
    assert not reg.errors, reg.errors
    assert len(reg.apps) == 12
    assert {"plex", "youtube", "kodi", "retroarch", "airplay", "vkvideo"} <= set(reg.apps)


@pytest.mark.parametrize("over,msg", [
    ({"launch": {"argv": ["sh", "-c", "x"], "shell": True}}, "shell"),
    ({"launch": {"argv": []}}, "argv"),
    ({"icon": "../../etc/passwd"}, "пределы"),
    ({"icon": "/etc/passwd"}, "небезопасный"),
    ({"category": "evil"}, "category"),
    ({"schema_version": 2}, "schema_version"),
    ({"colors": ["red", "blue"]}, "colors"),
    ({"adapter": "rm"}, "adapter"),
])
def test_bad_manifests(tmp_path, over, msg):
    with pytest.raises(ManifestError, match=msg):
        parse_manifest(good(**over), tmp_path / "demo")


def test_dir_name_must_match_id(tmp_path):
    with pytest.raises(ManifestError, match="каталог"):
        parse_manifest(good(), tmp_path / "other")


def test_unknown_capabilities_marked(tmp_path):
    m = parse_manifest(good(capabilities=["pause", "teleport"]), tmp_path / "demo")
    assert m.capabilities == ["pause"] and m.unknown_capabilities == ["teleport"]


def test_registry_isolates_broken_module_and_user_override(tmp_path):
    sys_dir, user_dir = tmp_path / "sys", tmp_path / "user"
    write_module(sys_dir, good("a", name="System A"))
    write_module(sys_dir, good("b"))
    bad = write_module(sys_dir, good("c"))
    (bad / "manifest.json").write_text("{not json")
    write_module(user_dir, good("a", name="User A"))
    reg = Registry([sys_dir, user_dir])
    reg.scan()
    assert set(reg.apps) == {"a", "b"}
    assert reg.apps["a"].name == "User A"
    assert len(reg.errors) == 1
    assert [m.id for m in reg.ordered(["b", "zzz", "a"])] == ["b", "a"]
    assert [m.id for m in reg.ordered(["b"], hidden=["a"])] == ["b"]


# ---------- протокол ----------
def test_protocol_roundtrip():
    frame = protocol.encode(protocol.request("1", "apps.list"))
    msg = protocol.decode(frame.strip())
    assert protocol.parse_request(msg) == ("1", "apps.list", {})


@pytest.mark.parametrize("raw,code", [
    (b"{bad", "bad_json"),
    (b"[]", "bad_frame"),
    (b'{"v":99}', "bad_version"),
])
def test_protocol_errors(raw, code):
    with pytest.raises(protocol.ProtocolError) as exc:
        protocol.decode(raw)
    assert exc.value.code == code


def test_protocol_rejects_bad_request():
    with pytest.raises(protocol.ProtocolError):
        protocol.parse_request({"v": 1, "type": "request", "id": "", "method": "x"})
    with pytest.raises(protocol.ProtocolError):
        protocol.parse_request({"v": 1, "type": "request", "id": "1", "method": "x", "params": []})


# ---------- конфигурация ----------
def test_deep_merge():
    assert deep_merge({"a": {"b": 1, "c": 2}}, {"a": {"b": 3}}) == {"a": {"b": 3, "c": 2}}


def test_config_ui_validation_and_persist(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    cfg = Config.load()
    assert cfg.get("display.mode") == "1920x1080"
    cfg.set_ui("theme", "light")
    with pytest.raises(ValueError):
        cfg.set_ui("theme", "neon")
    with pytest.raises(ValueError):
        cfg.set_ui("launch_cmd", "rm -rf /")
    assert Config.load().get("ui.theme") == "light"


# ---------- менеджер + IPC (интеграционно, с подменой окон) ----------
@pytest.fixture
def manager_env(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("HOME_TV_SOCKET", str(tmp_path / "run" / "m.sock"))
    apps = tmp_path / "apps"
    write_module(apps, good("sleeper", launch={"argv": [sys.executable, "-c", "import time; time.sleep(30)"]},
                           window={"timeout_s": 1}))
    write_module(apps, good("crasher", launch={"argv": [sys.executable, "-c", "import sys; sys.exit(3)"]},
                           window={"timeout_s": 1}))
    write_module(apps, good("missing", launch={"argv": ["/nonexistent/bin"]}))
    from home_tv.manager import windows
    from home_tv.manager import audio

    async def no_windows():
        return []

    async def no_mute(*_args):
        return 0
    monkeypatch.setattr(windows, "list_windows", no_windows)
    monkeypatch.setattr(audio, "mute_streams", no_mute)
    cfg = Config.load()
    cfg.data["apps"]["dirs"] = [str(apps)]
    cfg.data["apps"]["crash_retries"] = 0
    return cfg


async def _client(path):
    reader, writer = await asyncio.open_unix_connection(str(path))
    n = 0

    async def call(method, params=None):
        nonlocal n
        n += 1
        writer.write(protocol.encode(protocol.request(str(n), method, params)))
        await writer.drain()
        while True:
            msg = protocol.decode(await asyncio.wait_for(reader.readline(), 15))
            if msg["type"] == "response" and msg["id"] == str(n):
                return msg
    return call, writer


def test_manager_ipc_lifecycle(manager_env):
    from home_tv.manager.service import Manager

    async def scenario():
        mgr = Manager(manager_env)
        task = asyncio.create_task(mgr.serve())
        path = protocol.socket_path()
        for _ in range(50):
            if path.exists():
                break
            await asyncio.sleep(0.05)
        assert oct(path.stat().st_mode & 0o777) == "0o600"
        call, writer = await _client(path)
        assert (await call("hello"))["ok"]
        apps = (await call("apps.list"))["result"]["apps"]
        assert {a["id"] for a in apps} == {"sleeper", "crasher", "missing"}

        # конкурентные запуски (два клиента: лаунчер и веб-пульт) не создают дубликатов
        call2, writer2 = await _client(path)
        r1, r2 = await asyncio.gather(call("app.launch", {"id": "sleeper"}), call2("app.launch", {"id": "sleeper"}))
        writer2.close()
        statuses = sorted([r1["result"]["status"], r2["result"]["status"]])
        assert statuses == ["already_starting", "started"]
        rt = mgr.lifecycle.runtimes["sleeper"]
        assert rt.state.value == "running" and rt.pid
        pid = rt.pid
        again = await call("app.launch", {"id": "sleeper"})
        assert again["result"]["status"] == "focused" and mgr.lifecycle.runtimes["sleeper"].pid == pid

        # остановка завершает процесс
        await call("app.stop", {"id": "sleeper"})
        assert mgr.lifecycle.runtimes["sleeper"].state.value == "stopped"
        await asyncio.sleep(0.3)
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)

        # сбой → failed с сообщением, без бесконечных перезапусков
        await call("app.launch", {"id": "crasher"})
        await asyncio.sleep(2.0)
        crt = mgr.lifecycle.runtimes["crasher"]
        assert crt.state.value == "failed" and "код 3" in crt.last_error

        # отсутствующий бинарник
        res = await call("app.launch", {"id": "missing"})
        assert res["result"]["status"] == "failed"

        # ошибки протокола
        assert (await call("app.launch", {"id": "nope"}))["error"]["code"] == "not_found"
        assert (await call("power", {"action": "reboot"}))["error"]["code"] == "confirm_required"
        assert (await call("rm.rf"))["error"]["code"] == "unknown_method"
        assert (await call("ui.set", {"key": "order", "value": ["crasher", "sleeper"]}))["ok"]
        assert [a["id"] for a in (await call("apps.list"))["result"]["apps"]][:2] == ["crasher", "sleeper"]
        writer.close()
        task.cancel()

    asyncio.run(scenario())


# ---------- media.match (Flatpak/snap: PID песочницы не совпадает с хостовым) ----------
def test_media_match_validation(tmp_path):
    m = parse_manifest(good(media={"match": "^VacuumTube$"}), tmp_path / "demo")
    assert m.media_match == "^VacuumTube$"
    with pytest.raises(ManifestError, match="media.match"):
        parse_manifest(good(media={"match": "(["}), tmp_path / "demo")
    with pytest.raises(ManifestError, match="media.match"):
        parse_manifest(good(media={"match": "x" * 201}), tmp_path / "demo")


def test_stream_nodes_match_by_app_id(monkeypatch):
    from home_tv.manager import audio
    dump = [
        {"id": 41, "type": "PipeWire:Interface:Node", "info": {"props": {
            "media.class": "Stream/Output/Audio", "application.process.id": 2,
            "pipewire.access.portal.app_id": "rocks.shy.VacuumTube"}}},
        {"id": 42, "type": "PipeWire:Interface:Node", "info": {"props": {
            "media.class": "Stream/Output/Audio", "application.process.id": 777,
            "application.name": "Other"}}},
        {"id": 43, "type": "PipeWire:Interface:Node", "info": {"props": {
            "media.class": "Audio/Sink", "application.name": "VacuumTube"}}},
    ]

    async def fake_run(argv, timeout=10):
        return 0, json.dumps(dump)
    monkeypatch.setattr(audio, "run", fake_run)
    assert asyncio.run(audio.stream_nodes_for_pids(set(), r"rocks\.shy\.VacuumTube")) == [41]
    assert asyncio.run(audio.stream_nodes_for_pids({777})) == [42]
    assert asyncio.run(audio.stream_nodes_for_pids(set())) == []


def test_pause_key_validation(tmp_path):
    m = parse_manifest(good(media={"pause_key": "ctrl+p"}), tmp_path / "demo")
    assert m.pause_key == "ctrl+p"
    for bad in ("ctrl+p; rm -rf /", "--window 1", "a b"):
        with pytest.raises(ManifestError, match="pause_key"):
            parse_manifest(good(media={"pause_key": bad}), tmp_path / "demo")


def test_flatpak_pid_helpers():
    from home_tv.manager.proc import flatpak_app_id, pid_owned
    assert flatpak_app_id(["flatpak", "run", "--branch=stable", "tv.plex.PlexHTPC", "--x"]) == "tv.plex.PlexHTPC"
    assert flatpak_app_id(["flatpak", "run", "--command", "~/x/Plex", "tv.plex.PlexHTPC"]) == "tv.plex.PlexHTPC"
    assert flatpak_app_id(["flatpak", "run", "--command=~/x/Plex", "tv.plex.PlexHTPC"]) == "tv.plex.PlexHTPC"
    assert flatpak_app_id(["/snap/bin/plex-htpc"]) is None
    from home_tv.manager.lifecycle import expand_arg
    home = os.path.expanduser("~")
    assert expand_arg("--command=~/x") == f"--command={home}/x"
    assert expand_arg("~/y") == f"{home}/y" and expand_arg("a=~b") == "a=~b"
    assert pid_owned(os.getpid())
    assert not pid_owned(1) or os.getuid() == 0  # init — чужой процесс


def test_chromium_app_argv():
    from home_tv.chromium_app import build_argv, validate_url
    argv = build_argv("lampa", "http://lampa.mx", "/home/tv")
    assert "--force-dark-mode" in argv
    assert argv[:3] == ["flatpak", "run", "org.chromium.Chromium"]
    assert "--class=home-tv-lampa" in argv and "--app=http://lampa.mx" in argv
    assert not any("no-sandbox" in a for a in argv)
    for bad in ("javascript:alert(1)", "file:///etc/passwd", "http://x y", "lampa.mx"):
        with pytest.raises(ValueError):
            validate_url(bad)
    with pytest.raises(ValueError):
        build_argv("../x", "http://lampa.mx", "/home/tv")


def test_pids_by_cmdline():
    import subprocess
    from home_tv.manager.proc import pids_by_cmdline
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)", "--class=home-tv-probe"])
    try:
        assert p.pid in pids_by_cmdline(r"--class=home-tv-probe( |$)")
        assert p.pid not in pids_by_cmdline(r"--class=home-tv-other")
    finally:
        p.kill()
    with pytest.raises(ManifestError, match="process_match"):
        parse_manifest(good(window={"process_match": "(["}), Path("/tmp/demo"))


def test_unload_idle(tmp_path):
    from home_tv.manager.lifecycle import Lifecycle, State

    async def emit(*_a):
        pass

    lc = Lifecycle(emit, unload_after_s=60, keep_alive=["kept"])
    stopped = []

    async def fake_stop(m):
        stopped.append(m.id)
    playing = {"music": True}

    async def fake_playing(rt):
        return playing.get(rt.manifest.id, False)
    lc.stop, lc._is_playing = fake_stop, fake_playing
    for app_id, kind in (("idle", "app"), ("music", "app"), ("kept", "app"), ("svc", "service"), ("fresh", "app")):
        rt = lc.runtime(parse_manifest(good(app_id, kind=kind), tmp_path / app_id))
        rt.state = State.BACKGROUND
        rt.background_since = 0.0 if app_id != "fresh" else 100.0
    assert asyncio.run(lc.unload_idle(now=120.0)) == ["idle"]
    assert lc.runtimes["music"].background_since == 120.0  # играет — отсчёт заново
    assert Lifecycle(emit).unload_after_s == 0 and asyncio.run(Lifecycle(emit).unload_idle()) == []


def test_airplay_argv_and_pin(tmp_path):
    from home_tv.airplay import build_argv, load_or_create_pin

    pin_file = tmp_path / "cfg" / "airplay.pin"
    pin = load_or_create_pin(pin_file)
    assert len(pin) == 4 and pin.isdigit()
    assert oct(pin_file.stat().st_mode & 0o777) == "0o600"
    assert load_or_create_pin(pin_file) == pin  # стабилен между запусками
    argv = build_argv({"name": "Home TV"}, pin, "/home/tv")
    assert argv[:3] == ["uxplay", "-n", "Home TV"]
    assert argv[argv.index("-pin") + 1] == pin and "-reg" in argv
    assert argv[argv.index("-dacp") + 1] == "/home/tv/.uxplay.dacp"
    assert "-pin" not in build_argv({}, None, "/h")
    assert "-hls" in argv and "-hls" not in build_argv({"hls": False}, None, "/h")
    with pytest.raises(ValueError):
        build_argv({"name": "x; rm -rf /"}, None, "/h")
    with pytest.raises(ValueError):
        build_argv({}, "12a4", "/h")


def test_airplay_watcher(tmp_path, monkeypatch):
    from home_tv.manager import airplay_watch

    events = []

    async def start():
        events.append("start")

    async def end():
        events.append("end")
    dacp = tmp_path / ".uxplay.dacp"
    w = airplay_watch.AirPlayWatcher(start, end, dacp=dacp)
    pids = {"value": set()}
    monkeypatch.setattr(airplay_watch, "pids_by_cmdline", lambda _p: pids["value"])
    raised = []

    async def fake_window():
        return "0x1c00002"

    async def fake_show(wid):
        raised.append(wid)
    monkeypatch.setattr(airplay_watch, "find_video_window", fake_window)
    monkeypatch.setattr(airplay_watch, "show_fullscreen", fake_show)
    dacp.touch()
    asyncio.run(w.poll())
    assert events == []  # uxplay не запущен — файл не в счёт
    pids["value"] = {12345}
    asyncio.run(w.poll())
    asyncio.run(w.poll())
    assert events == ["start"] and raised == ["0x1c00002"]  # окно выводится один раз
    dacp.unlink()
    asyncio.run(w.poll())
    dacp.touch()  # краткое переподключение iPhone — не конец сеанса
    asyncio.run(w.poll())
    dacp.unlink()
    for _ in range(airplay_watch.END_POLLS):
        asyncio.run(w.poll())
    assert events == ["start", "end"]


def test_wake_on_play(tmp_path):
    from home_tv.manager.lifecycle import Lifecycle, State

    events = []

    async def emit(name, data):
        events.append(name)
    lc = Lifecycle(emit)
    status = {"yt": "Paused", "muted": "Playing"}

    class FakeAdapter:
        async def status(self, rt):
            return {"playback": status[rt.manifest.id]}
    import home_tv.manager.lifecycle as lcmod
    orig = lcmod.get_adapter
    lcmod.get_adapter = lambda _n: FakeAdapter()
    fronted = []

    async def fake_front(rt):
        fronted.append(rt.manifest.id)
        rt.state = State.FOREGROUND
    lc.bring_to_front = fake_front
    try:
        for app_id in ("yt", "muted"):
            rt = lc.runtime(parse_manifest(good(app_id, adapter="mpris", capabilities=["pause"]), tmp_path / app_id))
            rt.state = State.BACKGROUND
            rt.last_playback = "Paused"
        lc.runtimes["muted"].muted_by_manager = True
        assert asyncio.run(lc.wake_on_play()) is None  # всё ещё на паузе
        status["yt"] = "Playing"
        assert asyncio.run(lc.wake_on_play()) == "yt" and fronted == ["yt"] and "toast" in events
        lc.wake_on_play_enabled = False
        lc.runtimes["yt"].state = State.BACKGROUND
        lc.runtimes["yt"].last_playback = "Paused"
        assert asyncio.run(lc.wake_on_play()) is None
    finally:
        lcmod.get_adapter = orig


def test_kodi_adapter_explicit_pause(monkeypatch):
    from home_tv.manager.adapters import get_adapter, kodi

    state = {"speed": 1, "calls": []}

    async def handle(reader, writer):
        req = json.loads((await reader.read(65536)).decode())
        state["calls"].append((req["method"], req["params"]))
        if req["method"] == "Player.GetActivePlayers":
            result = [{"playerid": 1, "type": "video"}]
        elif req["method"] == "Player.GetProperties":
            result = {"speed": state["speed"]}
        elif req["method"] == "Player.PlayPause":
            state["speed"] = 1 if req["params"]["play"] else 0
            result = {"speed": state["speed"]}
        # уведомление без id перед ответом — должно пропускаться
        writer.write(b'{"jsonrpc":"2.0","method":"Player.OnPause","params":{}}')
        writer.write(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result}).encode())
        await writer.drain()
        writer.close()

    async def scenario():
        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        monkeypatch.setattr(kodi, "PORT", server.sockets[0].getsockname()[1])
        ad = get_adapter("kodi")
        assert (await ad.status(None))["playback"] == "Playing"
        assert await ad.pause(None) is True
        assert (await ad.status(None))["playback"] == "Paused"
        n = len(state["calls"])
        assert await ad.pause(None) is True  # уже на паузе — PlayPause не вызывается (не toggle)
        assert all(m != "Player.PlayPause" for m, _ in state["calls"][n:])
        server.close()
    asyncio.run(scenario())
    assert ("Player.PlayPause", {"playerid": 1, "play": False}) in state["calls"]


def test_max_apps_closes_oldest_background(tmp_path):
    from home_tv.manager.lifecycle import Lifecycle, State

    async def emit(*_a):
        pass

    lc = Lifecycle(emit, keep_alive=["youtube"], max_apps=2)
    stopped = []

    async def fake_stop(m):
        stopped.append(m.id)
        lc.runtimes[m.id].state = State.STOPPED
    playing = {"music": True}

    async def fake_playing(rt):
        return playing.get(rt.manifest.id, False)
    lc.stop, lc._is_playing = fake_stop, fake_playing
    for app_id, since in (("old", 1.0), ("music", 0.5), ("newer", 5.0), ("youtube", 0.1)):
        rt = lc.runtime(parse_manifest(good(app_id), tmp_path / app_id))
        rt.state, rt.background_since = State.BACKGROUND, since
    # открыто old, music, newer (+ youtube вне счёта); открываем 4-е при лимите 2 →
    # нужно закрыть 2: music играет — пропуск; закрываются old и newer
    assert asyncio.run(lc.enforce_limit("new")) == ["old", "newer"]
    assert "youtube" not in stopped and "music" not in stopped
    lc.max_apps = 0
    assert asyncio.run(lc.enforce_limit("x")) == []


def test_stop_all_skips_services(tmp_path):
    from home_tv.manager.lifecycle import Lifecycle, State

    async def emit(*_a):
        pass
    lc = Lifecycle(emit)
    stopped = []

    async def fake_stop(m):
        stopped.append(m.id)

    async def fake_show():
        pass
    lc.stop, lc.show_launcher = fake_stop, fake_show
    for app_id, kind, st in (("a", "app", State.BACKGROUND), ("b", "app", State.FOREGROUND),
                             ("svc", "service", State.RUNNING), ("c", "app", State.STOPPED)):
        rt = lc.runtime(parse_manifest(good(app_id, kind=kind), tmp_path / app_id))
        rt.state = st
    assert asyncio.run(lc.stop_all()) == ["a", "b"]


def test_ui_autoclose_and_max_apps_validation(tmp_path):
    cfg = Config({"ui": {}}, tmp_path / "ui.json")
    cfg.set_ui("autoclose_min", 0)
    cfg.set_ui("autoclose_min", 120)
    cfg.set_ui("max_apps", 10)
    cfg.set_ui("max_apps", 0)  # без ограничений
    cfg.set_ui("max_apps", 10)
    for key, bad in (("autoclose_min", 7), ("autoclose_min", True), ("max_apps", -1),
                     ("max_apps", 11), ("max_apps", "3")):
        with pytest.raises(ValueError):
            cfg.set_ui(key, bad)
    assert json.loads((tmp_path / "ui.json").read_text()) == {"autoclose_min": 120, "max_apps": 10}


def test_ui_keep_alive_toggle(tmp_path):
    cfg = Config({"ui": {}}, tmp_path / "ui.json")
    cfg.set_ui("keep_alive", False)
    with pytest.raises(ValueError):
        cfg.set_ui("keep_alive", "no")
    assert cfg.get("ui.keep_alive") is False


def test_max_apps_waits_for_new_app_on_screen(tmp_path):
    from home_tv.manager.lifecycle import Lifecycle, State

    async def emit(*_a):
        pass

    async def scenario():
        lc = Lifecycle(emit, max_apps=1, window_timeout=5)
        order = []

        async def fake_stop(m):
            order.append(("stop", m.id))

        async def not_playing(rt):
            return False
        lc.stop, lc._is_playing = fake_stop, not_playing
        old = lc.runtime(parse_manifest(good("old"), tmp_path / "old"))
        old.state, old.background_since = State.BACKGROUND, 1.0
        new = lc.runtime(parse_manifest(good("new"), tmp_path / "new"))
        new.state = State.STARTING
        task = asyncio.create_task(lc.enforce_limit("new"))
        await asyncio.sleep(0.7)
        assert order == []            # новое ещё не на экране — старое не трогаем
        order.append(("shown", "new"))
        new.state = State.FOREGROUND
        assert await task == ["old"]
        assert order == [("shown", "new"), ("stop", "old")]
    asyncio.run(scenario())


def test_previous_app_for_menu_switch(tmp_path):
    from home_tv.manager.lifecycle import Lifecycle, State

    async def emit(*_a):
        pass
    lc = Lifecycle(emit)
    for app_id in ("plex", "youtube", "kodi"):
        lc.runtime(parse_manifest(good(app_id), tmp_path / app_id)).state = State.BACKGROUND
    lc.recent = ["kodi", "youtube", "plex"]          # kodi — последнее на экране
    assert lc.previous_app("kodi") == "youtube"       # из Kodi — в YouTube
    assert lc.previous_app(None) == "kodi"            # из лаунчера — в последнее
    lc.runtimes["youtube"].state = State.STOPPED      # закрытые пропускаются
    assert lc.previous_app("kodi") == "plex"
    lc.runtimes["plex"].state = State.STOPPED
    assert lc.previous_app("kodi") == "kodi"
    assert Lifecycle(emit).previous_app(None) is None


def test_menu_switches_apps_and_opens_launcher_menu(tmp_path):
    from home_tv.manager import service as svc

    order = []

    class FakeLC:
        foreground = "kodi"
        runtimes: dict = {}

        def previous_app(self, current):
            return "youtube" if current == "kodi" else current

        async def launch(self, m):
            order.append("launch " + m.id)
            return {}

    class M:
        id = "youtube"
        name = "YouTube"

    async def scenario():
        mgr = svc.Manager.__new__(svc.Manager)
        mgr.lifecycle = FakeLC()
        mgr.registry = type("R", (), {"apps": {"youtube": M()}})()
        mgr._home_lock = asyncio.Lock()

        async def bc(name, data):
            order.append(name)
        mgr.broadcast = bc
        await mgr.menu_pressed()                    # из Kodi — в YouTube
        mgr.lifecycle.foreground = None
        await mgr.menu_pressed()                    # в лаунчере — его меню
        mgr.lifecycle.foreground = "youtube"
        mgr.lifecycle.previous_app = lambda c: c    # других открытых нет
        await mgr.menu_pressed()
        assert order == ["launch youtube", "launcher.menu", "toast"]
    asyncio.run(scenario())


def test_fader_always_returns_to_full_brightness():
    from home_tv.manager import fade

    class FakeX:
        def __init__(self):
            self.levels = []

        def set_level(self, v):
            self.levels.append(v)

    async def scenario():
        f = fade.Fader()
        fx = FakeX()
        f._gamma_sync = lambda: fx
        await f.restore()
        f._x = fx
        await f.out()
        assert f.level == 0.0 and fx.levels[-1] == 0.0
        await f.into()
        await asyncio.sleep(0.2)
        assert f.level == 1.0 and fx.levels[-1] == 1.0
        # затемнили и «забыли» проявить (отмена запроса) — сторож вернёт яркость
        t = asyncio.create_task(f.out())
        await asyncio.sleep(0.01)
        t.cancel()
        await asyncio.sleep(fade.WATCHDOG_S + 0.3)
        assert f.level == 1.0 and fx.levels[-1] == 1.0
        f._task.cancel()
    asyncio.run(scenario())


def test_display_modes_parse(monkeypatch):
    from home_tv import display
    out = """Screen 0: minimum 320 x 200, current 1920 x 1080
DP-1 connected primary 1920x1080+0+0 600mm x 340mm
   1920x1080     60.00*+  50.00
   3840x2160     60.00 +  50.00
   2560x1440     59.95
   1280x720      60.00
DP-2 disconnected
HDMI-1 disconnected
"""
    monkeypatch.setattr(display, "_xrandr", lambda *a, **k: (0, out))
    assert display.output_and_modes() == ("DP-1", {"1920x1080", "3840x2160", "2560x1440", "1280x720"})
    assert display.available() == ["720p", "1080p", "1440p", "2160p"]
    assert display.current() == "1080p"
    assert display.scale("2160p") == 2.0 and display.normalize("8k") == "1080p"


def test_audio_stream_matching():
    from home_tv.manager import audio
    objs = [
        {"type": "PipeWire:Interface:Node", "id": 45, "info": {"state": "running", "props": {
            "media.class": "Stream/Output/Audio", "application.name": "Chromium", "application.process.id": 133,
            "pipewire.access.portal.app_id": "org.chromium.Chromium"}}},
        {"type": "PipeWire:Interface:Node", "id": 46, "info": {"state": "idle", "props": {
            "media.class": "Stream/Output/Audio", "application.name": "Plex", "application.process.id": 7}}},
        {"type": "PipeWire:Interface:Node", "id": 52, "info": {"state": "running", "props": {"media.class": "Audio/Sink"}}},
    ]
    streams = audio._streams(objs)
    assert [s["id"] for s in streams] == [45, 46] and [s["running"] for s in streams] == [True, False]
    lampa = r"^Chromium$|org\.chromium\.Chromium"
    assert audio.stream_matches(streams[0], set(), lampa)
    assert not audio.stream_matches(streams[0], set(), "(?i)hdrezka")
    assert audio.stream_matches(streams[1], {7}, "")


def test_back_hold_detector():
    from home_tv.manager.keyhold import HoldDetector
    d = HoldDetector((1.0, 3.0))
    d.press(0.0)
    d.press(0.5)                    # автоповтор не сбрасывает начало удержания
    assert d.due(0.9) is None and d.next_in(0.9) == 0.1 or abs(d.next_in(0.9) - 0.1) < 1e-9
    assert d.due(1.0) == 0          # подсказка
    assert d.due(2.0) is None
    assert d.due(3.0) == 1          # закрытие
    assert d.due(5.0) is None and d.next_in(5.0) is None
    d.release()
    d.press(10.0)
    assert d.due(10.5) is None      # короткое нажатие — обычный «Назад»
    d.release()
    assert d.due(20.0) is None


def test_android_tiles_share_one_window():
    from pathlib import Path
    from home_tv.registry import Registry
    reg = Registry([Path(__file__).resolve().parent.parent / "apps"])
    reg.scan()
    android = [m for m in reg.apps.values() if m.adapter == "waydroid"]
    assert {m.id for m in android} >= {"hdrezka-atv", "rutube-atv", "kinopoisk-atv", "android"}
    for m in android:
        assert m.window.get("shared") is True and m.window["wm_class"] == "^N/A$"
        assert m.launch[0] == "/opt/home-tv/bin/home-tv-waydroid"


def test_android_front(tmp_path):
    from home_tv.manager.service import android_front
    for pid, cmd, adj in (("10", b"com.tvlauncher\0", "0"), ("11", b"ru.rutube.app\0", "900")):
        d = tmp_path / pid
        d.mkdir()
        (d / "cmdline").write_bytes(cmd)
        (d / "oom_score_adj").write_text(adj + "\n")
    assert android_front("com.tvlauncher", tmp_path)
    assert not android_front("ru.rutube.app", tmp_path)
    assert not android_front("ru.kinopoisk.tv", tmp_path)


def test_back_tap_only_before_hint():
    import asyncio
    from home_tv.manager.keyhold import BackHold
    calls = []

    async def rec(name):
        calls.append(name)

    async def main():
        bh = BackHold(lambda: rec("hint"), lambda: rec("hold"), hint_s=0.05, hold_s=0.2,
                      on_tap=lambda: rec("tap"), on_down=lambda: calls.append("down"))
        bh._loop = asyncio.get_running_loop()
        bh._on_key(True); await asyncio.sleep(0.01); bh._on_key(False); await asyncio.sleep(0.01)
        bh._on_key(True); await asyncio.sleep(0.1); bh._on_key(False); await asyncio.sleep(0.01)

    asyncio.run(main())
    assert calls == ["down", "tap", "down", "hint"]


def test_chromium_app_user_agent_and_spatial():
    from home_tv.chromium_app import build_argv
    argv = build_argv("vkvideo", "https://vkvideo.ru", "/home/tv", "Mozilla/5.0 (SMART-TV; Tizen 8.0)", True)
    assert "--user-agent=Mozilla/5.0 (SMART-TV; Tizen 8.0)" in argv
    assert "--enable-spatial-navigation" in argv
    plain = build_argv("lampa", "http://lampa.mx", "/home/tv")
    assert not any(a.startswith("--user-agent") for a in plain) and "--enable-spatial-navigation" not in plain
    with pytest.raises(ValueError):
        build_argv("vkvideo", "https://vkvideo.ru", "/home/tv", "x\ny")


def test_ui_tile_labels_modes(tmp_path):
    cfg = Config({"ui": {}}, tmp_path / "ui.json")
    for v in (True, "below", False):
        cfg.set_ui("tile_labels", v)
    for bad in ("above", 1, None):
        with pytest.raises(ValueError):
            cfg.set_ui("tile_labels", bad)
    assert json.loads((tmp_path / "ui.json").read_text()) == {"tile_labels": False}


def test_android_idle_off(tmp_path):
    from home_tv.manager.lifecycle import Lifecycle, State

    async def emit(*_a):
        pass

    lc = Lifecycle(emit, unload_after_s=60)
    calls = []

    async def fake_off(show_launcher=True):
        calls.append(show_launcher)
        return ["android"]

    async def fake_stop(m):
        calls.append(("stop", m.id))
    lc.stop_android, lc.stop = fake_off, fake_stop
    for app_id in ("android", "vk"):
        rt = lc.runtime(parse_manifest(good(app_id, window={"wm_class": "^N/A$", "shared": True}),
                                       tmp_path / app_id))
        rt.state, rt.background_since = State.BACKGROUND, 0.0
    lc.runtimes["vk"].background_since = 100.0
    # выключено настройкой — общее автозакрытие Android не трогает
    assert asyncio.run(lc.unload_idle(now=1000.0)) == [] and calls == []
    lc.android_off_after_s = 600
    assert asyncio.run(lc.unload_idle(now=650.0)) == []          # с ухода последней прошло 550 с
    lc.runtimes["vk"].state = State.FOREGROUND
    assert asyncio.run(lc.unload_idle(now=800.0)) == []          # Android на экране
    lc.runtimes["vk"].state = State.BACKGROUND
    assert asyncio.run(lc.unload_idle(now=800.0)) == ["android"] and calls == [False]


def test_freeze_app_cgroups(tmp_path):
    from home_tv.manager import freeze

    proc, root = tmp_path / "proc", tmp_path / "cg"
    app = "/user.slice/user-1001.slice/user@1001.service/app.slice/app-flatpak-tv.plex.PlexHTPC-1.scope"
    mgr = "/user.slice/user-1001.slice/user@1001.service/app.slice/home-tv-manager.service"
    for pid, cg in ((10, app), (11, app), (20, mgr)):
        (proc / str(pid)).mkdir(parents=True)
        (proc / str(pid) / "cgroup").write_text(f"0::{cg}\n")
    for cg, members in ((app, "10\n11\n"), (mgr, "20\n")):
        d = root / cg.lstrip("/")
        d.mkdir(parents=True)
        (d / "cgroup.procs").write_text(members)
        (d / "cgroup.freeze").write_text("0\n")
    # только отдельный Flatpak-scope; cgroup менеджера — никогда
    assert freeze.app_cgroups({10, 11, 20}, root, proc) == [root / app.lstrip("/")]
    # в scope есть процесс, которого приложение не знает: без others — не морозим,
    # с others — морозим, если это не процесс другого открытого приложения
    assert freeze.app_cgroups({10}, root, proc) == []
    assert freeze.app_cgroups({10}, root, proc, others={20}) == [root / app.lstrip("/")]
    assert freeze.app_cgroups({10}, root, proc, others={11}) == []
    cgs = freeze.app_cgroups({10, 11}, root, proc)
    assert freeze.set_frozen(cgs, True) == 1 and (cgs[0] / "cgroup.freeze").read_text() == "1"
    assert freeze.thaw_all_apps(1001, root) == 1 and (cgs[0] / "cgroup.freeze").read_text() == "0"


def test_freeze_idle_and_thaw(tmp_path, monkeypatch):
    from home_tv.manager import freeze
    from home_tv.manager.lifecycle import Lifecycle, State

    async def emit(*_a):
        pass

    frozen = {}
    monkeypatch.setattr(freeze, "app_cgroups", lambda pids, others=None: [tmp_path / "cg"] if pids else [])
    monkeypatch.setattr(freeze, "set_frozen", lambda cgs, f: frozen.update({str(c): f for c in cgs}) or len(cgs))
    monkeypatch.setattr(freeze, "android_cgroup", lambda: None)
    lc = Lifecycle(emit, keep_alive=["youtube"])
    lc.android_queue = tmp_path / "q"
    for app_id in ("plex", "youtube"):
        rt = lc.runtime(parse_manifest(good(app_id), tmp_path / app_id))
        rt.state, rt.background_since, rt.known_pids = State.BACKGROUND, 0.0, {1}
    rt.all_pids = lambda: {1}
    lc.runtimes["plex"].all_pids = lambda: {1}
    android = lc.runtime(parse_manifest(good("android", window={"wm_class": "^N/A$", "shared": True}),
                                        tmp_path / "android"))
    android.state, android.background_since = State.BACKGROUND, 0.0
    assert asyncio.run(lc.freeze_idle(now=100.0)) == []            # выключено
    lc.freeze_after_s = 10
    assert asyncio.run(lc.freeze_idle(now=5.0)) == []              # рано
    lc.runtimes["plex"].user_stopped = True
    assert asyncio.run(lc.freeze_idle(now=11.0)) == ["android"]    # закрывается — не усыплять
    lc.runtimes["plex"].user_stopped, lc.android_frozen = False, False
    (lc.android_queue / "_freeze").unlink()
    assert asyncio.run(lc.freeze_idle(now=11.0)) == ["plex", "android"]   # YouTube (keep_alive) не спит
    assert lc.runtimes["plex"].frozen and (lc.android_queue / "_freeze").exists()
    assert asyncio.run(lc._is_playing(lc.runtimes["plex"])) is False      # спящий не опрашиваем
    asyncio.run(lc.thaw(lc.runtimes["plex"]))
    assert not lc.runtimes["plex"].frozen and frozen[str(tmp_path / "cg")] is False
    asyncio.run(lc.thaw(android))
    assert not lc.android_frozen and (lc.android_queue / "_0thaw").exists()
    assert not (lc.android_queue / "_freeze").exists()            # невыполненная заявка на сон снята


def test_cec_edid_phys_addr():
    from home_tv.manager.cec import edid_phys_addr, pa_str

    cea = bytearray(128)
    cea[0], cea[1], cea[2] = 0x02, 0x03, 10
    cea[4:10] = bytes([0x65, 0x03, 0x0C, 0x00, 0x10, 0x00])   # HDMI VSDB, адрес 1.0.0.0
    assert pa_str(edid_phys_addr(bytes(128) + bytes(cea))) == "1.0.0.0"
    assert edid_phys_addr(bytes(128)) is None


def test_cec_handle_and_tv_standby(monkeypatch):
    from home_tv.manager import cec as cecmod

    async def scenario():
        fired, sent = [], []

        async def on_standby():
            fired.append(1)

        c = cecmod.Cec(on_tv_standby=on_standby)
        c.pa = 0x1000

        async def fake_send(dest, data, reply=0):
            sent.append((dest, bytes(data)))
            return b""
        c.send = fake_send
        c._handle(bytes([0x04, cecmod.GIVE_DEVICE_POWER_STATUS]))        # ТВ спрашивает питание
        c._handle(bytes([0x0F, cecmod.SET_STREAM_PATH, 0x10, 0x00]))      # ТВ переключился на нас
        c._handle(bytes([0x04, 0x99]))                                    # неизвестное — отказ
        await asyncio.sleep(0)
        assert (0, bytes([cecmod.REPORT_POWER_STATUS, 0])) in sent and c.active
        assert (15, bytes([cecmod.ACTIVE_SOURCE, 0x10, 0x00])) in sent
        assert (0, bytes([cecmod.FEATURE_ABORT, 0x99, 0])) in sent
        c._handle(bytes([0x0F, cecmod.ROUTING_CHANGE, 0x10, 0x00, 0x20, 0x00]))
        assert not c.active                                               # ушли на другой вход
        c._tv_power(cecmod.POWER_STANDBY)                                 # ещё не видели включённым
        c._tv_power(cecmod.POWER_STANDBY)
        await asyncio.sleep(0)
        assert fired == []
        c._tv_power(cecmod.POWER_ON)
        c._tv_power(cecmod.POWER_STANDBY)                                 # один ответ — не повод
        await asyncio.sleep(0)
        assert fired == []
        c._tv_power(cecmod.POWER_STANDBY)
        await asyncio.sleep(0)
        assert fired == [1]
        c._tv_power(cecmod.POWER_ON)
        c.quiet(60)                                                       # после пробуждения тихо
        c._tv_power(cecmod.POWER_ON)
        c._tv_power(cecmod.POWER_STANDBY)
        c._tv_power(cecmod.POWER_STANDBY)
        await asyncio.sleep(0)
        assert fired == [1]

    asyncio.run(scenario())


def test_cec_tv_on_callback():
    from home_tv.manager import cec as cecmod

    async def scenario():
        on = []

        async def tv_on():
            on.append(1)
        c = cecmod.Cec(on_tv_on=tv_on)
        c._tv_power(cecmod.POWER_ON)          # первый ответ — не «включили»
        c._tv_power(cecmod.POWER_STANDBY)
        c._tv_power(cecmod.POWER_TO_ON)       # включают — выйти из ожидания
        c._tv_power(cecmod.POWER_ON)
        await asyncio.sleep(0)
        assert on == [1]

    asyncio.run(scenario())


def test_devices_parse_outputs_and_bluez():
    from home_tv.manager import devices

    dump = [
        {"type": "PipeWire:Interface:Metadata", "props": {"metadata.name": "default"},
         "metadata": [{"key": "default.audio.sink", "value": {"name": "bluez_output.AA_BB.1"}}]},
        {"type": "PipeWire:Interface:Node", "id": 52, "info": {"props": {
            "media.class": "Audio/Sink", "node.name": "alsa_output.pci.hdmi-stereo",
            "node.description": "Built-in Audio Digital Stereo (HDMI)"}}},
        {"type": "PipeWire:Interface:Node", "id": 80, "info": {"props": {
            "media.class": "Audio/Sink", "node.name": "bluez_output.AA_BB.1", "device.api": "bluez5",
            "node.description": "WH-1000XM4", "api.bluez5.address": "AA:BB:CC:DD:EE:FF"}}},
        {"type": "PipeWire:Interface:Node", "id": 90, "info": {"props": {"media.class": "Stream/Output/Audio"}}},
    ]
    outs = devices.parse_outputs(dump)
    assert [(o["id"], o["kind"], o["default"]) for o in outs] == [(80, "bluetooth", True), (52, "hdmi", False)]
    assert outs[1]["title"] == "Телевизор (HDMI)"

    def b(v, t="s"):
        return {"type": t, "data": v}
    objs = {
        "/org/bluez/hci0": {"org.bluez.Adapter1": {"Powered": b(True, "b"), "Discovering": b(False, "b")}},
        "/org/bluez/hci0/dev_1": {"org.bluez.Device1": {"Address": b("AA:BB:CC:DD:EE:FF"), "Name": b("WH-1000XM4"),
                                                         "Icon": b("audio-headset"), "Paired": b(True, "b"),
                                                         "Connected": b(True, "b")}},
        "/org/bluez/hci0/dev_2": {"org.bluez.Device1": {"Address": b("11:22:33:44:55:66"), "Name": b("11-22-33-44-55-66"),
                                                         "Paired": b(False, "b"), "Connected": b(False, "b")}},
        "/org/bluez/hci0/dev_3": {"org.bluez.Device1": {"Address": b("22:22:33:44:55:66"), "Name": b("Xbox Controller"),
                                                         "Paired": b(False, "b"), "Connected": b(False, "b"),
                                                         "RSSI": b(-60, "n")}},
    }
    st = devices.parse_bluez(objs)
    assert st["adapter"]["powered"] and [d["name"] for d in st["devices"]] == ["WH-1000XM4", "Xbox Controller"]
    with pytest.raises(ValueError):
        devices._mac("aa:bb; rm -rf /")


def test_keep_fullscreen(tmp_path, monkeypatch):
    from home_tv.manager import windows
    from home_tv.manager.lifecycle import Lifecycle, State

    async def emit(*_a):
        pass

    calls = []
    state = {"active": "0x00000020", "fs": {"0x00000010": True, "0x00000020": False}}

    async def list_windows():
        return [windows.Window("0x00000010", 1, "steamlink.com.valvesoftware.SteamLink", "Big Picture"),
                windows.Window("0x00000020", 1, "steamlink.com.valvesoftware.SteamLink", "Streaming"),
                windows.Window("0x00000030", 2, "main.py.home-tv-launcher", "Home TV")]

    async def active():
        return state["active"]

    async def is_fs(wid):
        return state["fs"].get(wid)

    async def fullscreen(wid):
        calls.append(("fs", wid))

    async def activate(wid):
        calls.append(("act", wid))
    monkeypatch.setattr(windows, "list_windows", list_windows)
    monkeypatch.setattr(windows, "active_window_id", active)
    monkeypatch.setattr(windows, "is_fullscreen", is_fs)
    monkeypatch.setattr(windows, "fullscreen", fullscreen)
    monkeypatch.setattr(windows, "activate", activate)
    lc = Lifecycle(emit)
    rt = lc.runtime(parse_manifest(good("steamlink", window={"wm_class": "[Ss]team[Ll]ink|steamlink"}), tmp_path / "steamlink"))
    rt.state, rt.window_id, lc.foreground = State.FOREGROUND, "0x00000010", "steamlink"
    asyncio.run(lc.keep_fullscreen())
    # новое окно трансляции не на весь экран — следим за ним и разворачиваем
    assert rt.window_id == "0x00000020" and calls == [("fs", "0x00000020"), ("act", "0x00000020")]
    calls.clear()
    state["active"] = "0x00000030"           # на экране лаунчер (меню) — не трогаем
    state["fs"]["0x00000020"] = True
    asyncio.run(lc.keep_fullscreen())
    assert calls == []


# ---------- Wi-Fi, CEC-устройство, автоожидание ----------
def test_wifi_parse_link_and_valid():
    from home_tv.manager import wifi
    assert wifi.parse_link("Not connected.\n") == {}
    st = wifi.parse_link("Connected to aa:bb:cc:dd:ee:ff (on wlp58s0)\n\tSSID: Дом\n\tsignal: -52 dBm\n")
    assert st == {"ssid": "Дом", "signal": -52}
    assert wifi.valid("Дом", "")
    assert wifi.valid("net", "12345678")
    assert not wifi.valid("net", "1234567")
    assert not wifi.valid("", "12345678")
    assert not wifi.valid("bad\nname", "12345678")
    assert not wifi.valid("net", "пароль123")


def test_wifi_helper_scan_parse():
    import importlib.machinery, importlib.util
    path = str(Path(__file__).resolve().parents[1] / "bin" / "home-tv-wifi")
    loader = importlib.machinery.SourceFileLoader("home_tv_wifi_helper", path)
    spec = importlib.util.spec_from_loader("home_tv_wifi_helper", loader)
    h = importlib.util.module_from_spec(spec)
    loader.exec_module(h)
    text = ("BSS 00:11:22:33:44:55(on wlp58s0)\n\tsignal: -70.00 dBm\n\tSSID: Home\n\tRSN:\t * Version: 1\n"
            "BSS 00:11:22:33:44:66(on wlp58s0)\n\tsignal: -50.00 dBm\n\tSSID: Home\n\tRSN:\t * Version: 1\n"
            "BSS 00:11:22:33:44:77(on wlp58s0)\n\tsignal: -60.00 dBm\n\tSSID: \\xd0\\x94\\xd0\\xbe\\xd0\\xbc\n"
            "BSS 00:11:22:33:44:88(on wlp58s0)\n\tsignal: -40.00 dBm\n")
    nets = h.parse_scan(text)
    assert [n["ssid"] for n in nets] == ["Home", "Дом"]
    assert nets[0]["signal"] == -50.0 and nets[0]["secure"] and nets[0]["bars"] == 4
    assert not nets[1]["secure"]
    assert h.valid("Home", "12345678") and not h.valid("Home", "short")
    # тестовый вектор IEEE 802.11i: пароль «password», сеть «IEEE»
    assert h.psk_hex("IEEE", "password") == "f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e"
    conf = h.wpa_conf("Дом", "s3cretpass")
    assert "ssid=" + "Дом".encode().hex() in conf and "s3cretpass" not in conf     # пароль не открытым текстом
    assert "key_mgmt=SAE" in conf and "sae_password=" + b"s3cretpass".hex() in conf and "sae_pwe=2" in conf
    assert "key_mgmt=WPA-PSK WPA-PSK-SHA256" in h.wpa_conf("Дом", "a" * 64)        # готовый ключ — только WPA2
    assert "key_mgmt=NONE" in h.wpa_conf("Open", "")


def test_cec_find_dev(monkeypatch):
    from home_tv.manager import cec as cecmod
    monkeypatch.setattr(cecmod.glob, "glob", lambda p: ["/dev/cec1", "/dev/cec10", "/dev/cec2"])
    assert cecmod.find_dev() == "/dev/cec10"
    monkeypatch.setattr(cecmod.glob, "glob", lambda p: [])
    assert cecmod.find_dev() is None


def test_freeze_steps_and_auto_standby_validation():
    from home_tv import config as cfg
    assert 1 in cfg.FREEZE_AFTER_S
    assert cfg.AUTO_STANDBY_MIN[0] == 0 and 4320 in cfg.AUTO_STANDBY_MIN


def test_pick_auto_output():
    from home_tv.manager import devices
    outs = [{"id": 1, "kind": "hdmi", "title": "Телевизор (HDMI)", "default": True},
            {"id": 2, "kind": "bluetooth", "title": "AirPods", "default": False}]
    assert devices.pick_auto(outs)["id"] == 2
    assert devices.pick_auto(outs[:1])["id"] == 1
    assert devices.pick_auto([]) is None


def test_gamepad_translate():
    from home_tv.manager import gamepad as gp

    class FakePad:
        def __init__(self):
            self.sticks = {}
            st = gp.Stick(0, 255)
            self.sticks[gp.ABS_X] = self.sticks[gp.ABS_Y] = st
            self.hat = {gp.ABS_HAT0X: 0, gp.ABS_HAT0Y: 0}
    p = FakePad()
    assert gp.translate(p, gp.EV_KEY, 0x130, 1) == [("ok", True)]
    assert gp.translate(p, gp.EV_KEY, 0x130, 2) == []          # автоповтор ядра игнорируем
    assert gp.translate(p, gp.EV_ABS, gp.ABS_HAT0Y, -1) == [("up", True)]
    assert gp.translate(p, gp.EV_ABS, gp.ABS_HAT0Y, 1) == [("up", False), ("down", True)]
    assert gp.translate(p, gp.EV_ABS, gp.ABS_HAT0Y, 0) == [("down", False)]
    assert gp.translate(p, gp.EV_ABS, gp.ABS_X, 250) == [("right", True)]
    assert gp.translate(p, gp.EV_ABS, gp.ABS_X, 190) == []     # ещё не отпущен (гистерезис)
    assert gp.translate(p, gp.EV_ABS, gp.ABS_X, 128) == [("right", False)]


def test_ha_sensors_cities_token(tmp_path, monkeypatch):
    from home_tv.manager import weather as w
    states = [
        {"entity_id": "sensor.out_t", "state": "-3.5", "attributes": {"device_class": "temperature", "unit_of_measurement": "°C", "friendly_name": "Улица"}},
        {"entity_id": "sensor.hum", "state": "40", "attributes": {"device_class": "humidity", "unit_of_measurement": "%"}},
        {"entity_id": "light.x", "state": "on", "attributes": {}},
        {"entity_id": "sensor.in_t", "state": "unavailable", "attributes": {"unit_of_measurement": "°C", "friendly_name": "Гостиная"}},
    ]
    ss = w.parse_sensors(states)
    assert [x["id"] for x in ss] == ["sensor.in_t", "sensor.out_t"]
    assert ss[1]["state"] == -3.5 and ss[0]["state"] is None
    cities = w.parse_cities({"results": [{"name": "Москва", "latitude": 55.75580, "longitude": 37.6173,
                                          "admin1": "Московская область", "country": "Россия"}, {"name": "x"}]})
    assert cities == [{"name": "Москва", "where": "Московская область, Россия", "lat": 55.7558, "lon": 37.6173}]
    sec = tmp_path / "secrets.toml"
    monkeypatch.setenv("HOME_TV_SECRETS", str(sec))
    sec.write_text('plex_token = "abc"\n')
    sec.chmod(0o600)
    w.save_token("eyJ0eXAi.test-token_1")
    assert oct(sec.stat().st_mode & 0o777) == "0o600"
    assert w.load_secrets() == {"plex_token": "abc", "home_assistant_token": "eyJ0eXAi.test-token_1"}
    w.save_token("")
    assert w.load_secrets() == {"plex_token": "abc"}
    import pytest
    with pytest.raises(ValueError):
        w.save_token("with space")


def test_ha_ui_validators(tmp_path):
    from home_tv.config import Config
    c = Config({"ui": {}}, tmp_path / "ui.json")
    c.set_ui("ha_url", "http://192.168.1.10:8123")
    c.set_ui("ha_outdoor", "sensor.out_t")
    c.set_ui("weather_lat", 55.75)
    import pytest
    for k, v in (("ha_url", "ftp://x"), ("ha_url", "http://a b"), ("ha_outdoor", "sensor.bad id"), ("weather_lat", 91)):
        with pytest.raises(ValueError):
            c.set_ui(k, v)


def test_letters():
    from home_tv import manifest as mf
    assert mf.letters("VK Видео") == "VK" and mf.letters("Kodi") == "K" and mf.letters("") == "?"



def test_android_tiles_catalog(tmp_path):
    from home_tv import android_apps as aa
    from home_tv.registry import Registry
    marks = tmp_path / "marks"
    marks.mkdir()
    (marks / "ru.rutube.app").write_text("RUTUBE")
    (marks / "org.example.player").write_text("Плеер Пример")
    (marks / "bad name").write_text("x")
    apps_dir = tmp_path / "apps" / "rutube-atv"
    apps_dir.mkdir(parents=True)
    src = Path(__file__).resolve().parents[1] / "apps" / "rutube-atv"
    for f in src.iterdir():
        (apps_dir / f.name).write_bytes(f.read_bytes())
    assert [a["pkg"] for a in aa.installed(marks)] == ["org.example.player", "ru.rutube.app"]
    reg = Registry([tmp_path / "apps"], android_marks=marks)
    reg.scan()
    ids = sorted(reg.apps)
    assert ids == ["a-org-example-player", "rutube-atv"]     # для rutube — готовый модуль, без дубля
    m = reg.apps["a-org-example-player"]
    assert m.name == "Плеер Пример" and m.install.get("auto") and aa.package_of(m) == "org.example.player"
    assert m.public()["letters"] == "П"
    assert len(aa.tile_id("com." + "x" * 80)) <= 48


def test_eth_link_and_bitrate(tmp_path):
    from home_tv.manager import wifi
    d = tmp_path / "eno1"
    d.mkdir()
    (d / "carrier").write_text("1\n"); (d / "speed").write_text("1000\n"); (d / "duplex").write_text("full\n")
    assert wifi.eth_link("eno1", str(tmp_path)) == {"carrier": True, "speed": 1000, "duplex": "full"}
    (d / "carrier").write_text("0\n"); (d / "speed").write_text("-1\n")
    assert wifi.eth_link("eno1", str(tmp_path)) == {"carrier": False, "speed": None, "duplex": ""}
    st = wifi.parse_link("Connected to aa (on wlan0)\n\tSSID: Home\n\tsignal: -40 dBm\n"
                         "\ttx bitrate: 866.7 MBit/s VHT-MCS 9 80MHz short GI VHT-NSS 2\n")
    assert st["bitrate"] == 867
