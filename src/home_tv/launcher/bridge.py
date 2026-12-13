"""Мост QML ↔ TV Manager: асинхронный IPC-клиент на QLocalSocket с переподключением."""

from __future__ import annotations

import json
import uuid

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from PySide6.QtNetwork import QLocalSocket

from .. import protocol


class Bridge(QObject):
    appsChanged = Signal()
    uiChanged = Signal()
    statusChanged = Signal()
    connectedChanged = Signal()
    toast = Signal(str)
    toastHide = Signal()
    showLauncher = Signal()
    audioEvent = Signal()
    weatherChanged = Signal()
    screensaver = Signal(bool)
    pairingShow = Signal("QVariantMap")
    pairingHide = Signal()
    menuKey = Signal()
    devicesChanged = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._apps: list = []
        self._ui: dict = {}
        self._status: dict = {}
        self._weather: dict = {}
        self._devices: dict = {}
        self._connected = False
        self._first_status = True  # после (пере)запуска лаунчера вернуть фокус открытому приложению
        self._buf = b""
        self._pending: dict[str, str] = {}
        self._sock = QLocalSocket(self)
        self._sock.connected.connect(self._on_connected)
        self._sock.disconnected.connect(self._on_disconnected)
        self._sock.readyRead.connect(self._on_ready)
        self._sock.errorOccurred.connect(lambda _e: self._schedule_reconnect())
        self._reconnect = QTimer(self, singleShot=True, interval=1500)
        self._reconnect.timeout.connect(self._connect)
        self._poll = QTimer(self, interval=15000)
        self._poll.timeout.connect(lambda: self._send("status"))
        self._connect()

    # ---------- свойства для QML ----------
    @Property("QVariantList", notify=appsChanged)
    def apps(self):
        return self._apps

    @Property("QVariantMap", notify=uiChanged)
    def ui(self):
        return self._ui

    @Property("QVariantMap", notify=statusChanged)
    def status(self):
        return self._status

    @Property("QVariantMap", notify=weatherChanged)
    def weather(self):
        return self._weather

    @Property("QVariantMap", notify=devicesChanged)
    def devices(self):
        return self._devices

    @Property(bool, notify=connectedChanged)
    def connected(self):
        return self._connected

    # ---------- соединение ----------
    def _connect(self):
        if self._sock.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            self._sock.connectToServer(str(protocol.socket_path()))

    def _schedule_reconnect(self):
        if not self._reconnect.isActive():
            self._reconnect.start()

    def _on_connected(self):
        self._connected = True
        self.connectedChanged.emit()
        self._buf = b""
        for method in ("hello", "apps.list", "ui.get", "status", "weather.get"):
            self._send(method)
        self._poll.start()

    def _on_disconnected(self):
        self._connected = False
        self._pending.clear()
        self.connectedChanged.emit()
        self._poll.stop()
        self._schedule_reconnect()

    def _send(self, method: str, params: dict | None = None):
        if self._sock.state() != QLocalSocket.LocalSocketState.ConnectedState:
            return
        req_id = uuid.uuid4().hex[:12]
        self._pending[req_id] = method
        self._sock.write(protocol.encode(protocol.request(req_id, method, params)))
        self._sock.flush()

    def _on_ready(self):
        self._buf += bytes(self._sock.readAll().data())
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            try:
                msg = protocol.decode(line)
            except protocol.ProtocolError:
                continue
            if msg.get("type") == "event":
                self._on_event(msg.get("event"), msg.get("data") or {})
            elif msg.get("type") == "response":
                method = self._pending.pop(msg.get("id"), None)
                self._on_response(method, msg)

    def _on_response(self, method: str | None, msg: dict):
        if not msg.get("ok"):
            err = msg.get("error") or {}
            if err.get("code") != "confirm_required":
                self.toast.emit(err.get("message", "ошибка"))
            return
        result = msg.get("result")
        if method == "apps.list":
            self._apps = result.get("apps", [])
            self.appsChanged.emit()
        elif method in ("ui.get", "ui.set"):
            self._ui = result or {}
            self.uiChanged.emit()
        elif method == "status":
            self._status = result or {}
            self.statusChanged.emit()
            fg = self._status.get("foreground")
            if self._first_status and fg:
                # новое окно лаунчера встало поверх приложения — отдаём экран обратно
                self._send("app.launch", {"id": fg})
            self._first_status = False
        elif method == "devices.get":
            self._devices = result or {}
            self.devicesChanged.emit()
        elif method == "weather.get":
            self._weather = result or {}
            self.weatherChanged.emit()
        elif method == "app.launch" and isinstance(result, dict) and result.get("status") == "failed":
            self.toast.emit(result.get("error") or "не удалось запустить")

    def _on_event(self, name: str, data: dict):
        if name == "app.state":
            changed = False
            for app in self._apps:
                if app.get("id") == data.get("id"):
                    app["state"] = data.get("state")
                    app["error"] = data.get("error", "")
                    app["audio"] = bool(data.get("audio"))
                    changed = True
            if changed:
                self._apps = list(self._apps)
                self.appsChanged.emit()
            if data.get("state") == "failed" and data.get("error"):
                self.toast.emit(data["error"])
        elif name == "apps.changed":
            self._send("apps.list")
        elif name == "ui.changed":
            self._ui = data
            self.uiChanged.emit()
        elif name == "audio":
            self._status = dict(self._status, audio=data)
            self.statusChanged.emit()
            self.audioEvent.emit()
        elif name == "devices":
            self._devices = data
            self.devicesChanged.emit()
        elif name == "weather":
            self._weather = data
            self.weatherChanged.emit()
        elif name == "screensaver":
            self.screensaver.emit(bool(data.get("on")))
        elif name == "toast":
            self.toast.emit(str(data.get("message", ""))[:200])
        elif name == "toast.hide":
            self.toastHide.emit()
        elif name == "pairing":
            self.pairingShow.emit(data)
        elif name == "pairing.hide":
            self.pairingHide.emit()
        elif name == "launcher.menu":
            self.menuKey.emit()
        elif name == "launcher.show":
            self.showLauncher.emit()
            self._send("status")

    # ---------- действия из QML ----------
    @Slot(str)
    def launch(self, app_id: str):
        self._send("app.launch", {"id": app_id})

    @Slot(str)
    def stop(self, app_id: str):
        self._send("app.stop", {"id": app_id})

    @Slot(str, "QVariant")
    def setUi(self, key: str, value):
        if hasattr(value, "toVariant"):
            value = value.toVariant()
        self._send("ui.set", {"key": key, "value": json.loads(json.dumps(value))})

    @Slot(int)
    def volumeChange(self, delta: int):
        self._send("volume.change", {"delta": delta})

    @Slot()
    def volumeMute(self):
        self._send("volume.mute")

    @Slot(str, bool)
    def power(self, action: str, confirm: bool):
        self._send("power", {"action": action, "confirm": confirm})

    @Slot(str)
    def setResolution(self, res: str):
        self._send("display.set", {"resolution": res})

    @Slot()
    def confirmResolution(self):
        self._send("display.confirm")

    @Slot()
    def stopAll(self):
        self._send("apps.stop_all")

    @Slot()
    def webRemote(self):
        self._send("webremote.show")

    @Slot()
    def devicesRefresh(self):
        self._send("devices.get")

    @Slot(int)
    def audioOutput(self, node_id: int):
        self._send("audio.output", {"id": node_id})

    @Slot(str, str)
    def bluetooth(self, action: str, mac: str):
        """action: scan | connect | disconnect | forget"""
        if action in ("scan", "connect", "disconnect", "forget"):
            self._send("bt." + action, {"mac": mac} if mac else {})

    @Slot(str, str, str)
    def wifi(self, action: str, ssid: str, psk: str):
        """action: scan | connect | forget | eth_on | eth_off. Пароль уходит только в сокет менеджера."""
        if action in ("scan", "forget"):
            self._send("wifi." + action)
        elif action == "connect":
            self._send("wifi.connect", {"ssid": ssid, "psk": psk})
        elif action in ("eth_on", "eth_off"):
            self._send("wifi.ethernet", {"on": action == "eth_on"})

    @Slot(str, str)
    def haSet(self, key: str, value: str):
        """Home Assistant: ha_url | ha_outdoor | ha_indoor | ha_indoor_label."""
        self._send("ha.set", {"key": key, "value": value})

    @Slot(str)
    def haToken(self, token: str):
        """Токен уходит только в сокет менеджера (он пишет secrets.toml 0600)."""
        self._send("ha.token", {"token": token})

    @Slot()
    def haSensors(self):
        self._send("ha.sensors")

    @Slot(str)
    def weatherCity(self, query: str):
        self._send("weather.city", {"query": query})

    @Slot(int)
    def weatherSetCity(self, index: int):
        self._send("weather.set_city", {"index": index})

    @Slot()
    def refresh(self):
        self._send("status")
        self._send("apps.list")
