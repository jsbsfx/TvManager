import QtQuick

// Панель настроек, полностью управляемая стрелками/OK/Back.
FocusScope {
    id: root
    property var theme
    signal closed()
    signal reorderRequested()
    visible: opacity > 0
    opacity: 0
    Behavior on opacity { NumberAnimation { duration: theme ? theme.dur : 0 } }

    function open() { resChoice = ""; opacity = 1; keepIndex = 0; list.currentIndex = 0; list.forceActiveFocus(); tv.devicesRefresh() }
    function close() { opacity = 0; closed() }

    readonly property var ui: tv.ui
    readonly property var net: tv.status.network || {}
    readonly property var aud: tv.status.audio || {}
    readonly property var devs: tv.devices || {}
    readonly property var outs: devs.outputs || []
    readonly property var bt: devs.bluetooth || ({ adapter: {}, devices: [] })
    function outputTitle() {
        for (var i = 0; i < outs.length; i++) if (outs[i]["default"]) return outs[i].title
        return outs.length ? outs[0].title : "нет выхода"
    }
    function btValue() {
        var c = (bt.devices || []).filter(function (d) { return d.connected })
        return c.length ? c.map(function (d) { return d.name }).join(", ") : "OK — устройства"
    }
    function cycleOutput(dir) {
        if (outs.length < 2) return
        var i = 0
        for (var j = 0; j < outs.length; j++) if (outs[j]["default"]) i = j
        tv.audioOutput(outs[(i + dir + outs.length) % outs.length].id)
    }

    function cycle(key, values, dir) {
        var i = values.indexOf(ui[key]); if (i < 0) i = 0
        tv.setUi(key, values[(i + dir + values.length) % values.length])
    }
    function label(map, v) { return map[v] !== undefined ? map[v] : v }
    readonly property var autocloseSteps: [0, 5, 10, 15, 30, 60, 120]
    function autocloseLabel(v) {
        if (v === undefined || v === null) v = 30
        if (v === 0) return "нет"
        return v < 60 ? "через " + v + " мин" : "через " + (v / 60) + " ч"
    }
    readonly property var freezeSteps: [0, 5, 10, 30, 60]
    function freezeValue() { return ui.freeze_after_s === undefined || ui.freeze_after_s === null ? 10 : ui.freeze_after_s }
    function freezeLabel() { var v = freezeValue(); return v === 0 ? "выкл" : "через " + v + " с" }
    // «Открытых приложений»: 1…10, затем «без ограничений» (0)
    readonly property var maxAppsSteps: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 0]
    function maxAppsValue() { return ui.max_apps === undefined || ui.max_apps === null ? 3 : ui.max_apps }
    function maxAppsLabel() { var v = maxAppsValue(); return v === 0 ? "без ограничений" : "не больше " + v }
    function openCount() {
        var n = 0
        for (var i = 0; i < tv.apps.length; i++) {
            var st = tv.apps[i].state
            if (tv.apps[i].kind !== "service" && (st === "foreground" || st === "background" || st === "running" || st === "starting")) n++
        }
        return n
    }

    // Разрешение: стрелками выбирается вариант, OK — применить (с подтверждением и откатом)
    readonly property var disp: tv.status.display || {}
    readonly property var resLabels: ({ "720p": "720p (HD)", "1080p": "1080p (Full HD)", "1440p": "1440p (2K)", "2160p": "4K" })
    property string resChoice: ""
    function resCurrent() { return disp.resolution || "1080p" }
    function resValue() {
        var c = resChoice || resCurrent()
        return (resLabels[c] || c) + (c !== resCurrent() ? " — OK, применить" : "")
    }
    readonly property var rows: [
        { key: "stop_all", title: "Закрыть все приложения", danger: true, value: closing ? "закрываю…" : (openCount() > 0 ? "открыто: " + openCount() : "нет открытых") },
        { key: "theme", title: "Тема", value: label({ dark: "Тёмная", light: "Светлая" }, ui.theme || "dark") },
        { key: "animations", title: "Анимации", value: label({ full: "Полные", reduced: "Сниженные", off: "Выключены" }, ui.animations || "full") },
        { key: "resolution", title: "Разрешение экрана", value: resValue() },
        { key: "window_fade", title: "Затемнение при переключении", value: ui.window_fade === false ? "Выкл" : "Вкл" },
        { key: "parallax", title: "Параллакс плиток", value: ui.parallax === false ? "Выкл" : "Вкл" },
        { key: "show_clock", title: "Часы", value: ui.show_clock === false ? "Скрыты" : "Показаны" },
        { key: "background", title: "Фон", value: label({ aurora: "Цветное сияние", plain: "Однотонный" }, ui.background || "aurora") },
        { key: "tile_labels", title: "Подписи плиток", value: ui.tile_labels === false ? "Скрыты" : (ui.tile_labels === "below" ? "Под плиткой" : "На плитке") },
        { key: "columns", title: "Плиток в ряд", value: ui.columns === 4 ? "4 (крупнее)" : "5" },
        { key: "audio_output", title: "Аудиовыход", value: outputTitle() },
        { key: "bluetooth", title: "Bluetooth", value: btValue() },
        { key: "volume", title: "Громкость", value: aud.available ? (aud.muted ? "Без звука" : aud.volume + "%") : "нет выхода" },
        { key: "reorder", title: "Порядок плиток", value: "OK — переместить выбранную" },
        { key: "webremote", title: "Веб-пульт с телефона", value: "OK — показать код и QR" },
        { key: "network", title: "Сеть", value: (net.addresses || []).map(function (a) { return a.iface + " " + a.ip }).join(", ") || "нет подключения" },
        { key: "hostname", title: "Имя устройства", value: net.hostname || "" },
        { key: "autoclose_min", title: "Автозакрытие в фоне", value: autocloseLabel(ui.autoclose_min) },
        { key: "sleep_mode", title: "Сон приставки", value: ui.sleep_mode === "suspend" ? "Глубокий (будит смена входа HDMI)" : "Ожидание (готова сразу)" },
        { key: "cec_sleep_with_tv", title: "Сон вместе с телевизором", value: ui.cec_sleep_with_tv === false ? "Выкл" : "Вкл" },
        { key: "cec_tv_power", title: "Телевизор вместе с приставкой", value: ui.cec_tv_power === false ? "Выкл" : "Вкл" },
        { key: "cec_volume", title: "Громкость с пульта", value: ui.cec_volume === "tv" ? "Телевизор (HDMI-CEC)" : "Приставка" },
        { key: "freeze_after_s", title: "Сон приложений в фоне", value: freezeLabel() },
        { key: "android_autoclose_min", title: "Автозакрытие Android", value: autocloseLabel(ui.android_autoclose_min === undefined ? 10 : ui.android_autoclose_min) },
        { key: "keep_alive", title: "YouTube для трансляций", value: ui.keep_alive === false ? "закрывать как все" : "не закрывать" },
        { key: "max_apps", title: "Открытых приложений", value: maxAppsLabel(ui.max_apps) }
    ]

    // rows пересчитывается при любом изменении настроек — ListView сбрасывает currentIndex на 0.
    // Запоминаем выбранную строку и возвращаем её после пересборки модели.
    property int keepIndex: 0
    // «Закрыть все»: пока менеджер закрывает приложения, строка показывает «закрываю…»
    property bool closing: false
    Timer { id: closingTimer; interval: 30000; onTriggered: root.closing = false }
    Connections {
        target: tv
        function onAppsChanged() { if (root.closing && root.openCount() === 0) { root.closing = false; closingTimer.stop() } }
    }
    function change(dir) {
        keepIndex = list.currentIndex
        var k = rows[list.currentIndex].key
        if (k === "theme") cycle("theme", ["dark", "light"], dir)
        else if (k === "animations") cycle("animations", ["full", "reduced", "off"], dir)
        else if (k === "parallax") tv.setUi("parallax", ui.parallax === false)
        else if (k === "show_clock") tv.setUi("show_clock", ui.show_clock === false)
        else if (k === "background") cycle("background", ["aurora", "plain"], dir)
        else if (k === "resolution") {
            var av = disp.available || ["1080p"]
            var ci = av.indexOf(resChoice || resCurrent()); if (ci < 0) ci = 0
            resChoice = av[Math.max(0, Math.min(av.length - 1, ci + dir))]
        }
        else if (k === "window_fade") tv.setUi("window_fade", ui.window_fade === false)
        else if (k === "keep_alive") tv.setUi("keep_alive", ui.keep_alive === false)
        else if (k === "tile_labels") tv.setUi("tile_labels", ui.tile_labels === false ? true : (ui.tile_labels === "below" ? false : "below"))  // на плитке → под → скрыты
        else if (k === "columns") tv.setUi("columns", ui.columns === 4 ? 5 : 4)
        else if (k === "volume") tv.volumeChange(dir * 5)
        else if (k === "audio_output") cycleOutput(dir)
        else if (k === "autoclose_min") {
            var cur = ui.autoclose_min === undefined ? 30 : ui.autoclose_min
            var i = autocloseSteps.indexOf(cur); if (i < 0) i = 4
            tv.setUi("autoclose_min", autocloseSteps[Math.max(0, Math.min(autocloseSteps.length - 1, i + dir))])
        }
        else if (k === "sleep_mode") tv.setUi("sleep_mode", ui.sleep_mode === "suspend" ? "standby" : "suspend")
        else if (k === "cec_sleep_with_tv") tv.setUi("cec_sleep_with_tv", ui.cec_sleep_with_tv === false)
        else if (k === "cec_tv_power") tv.setUi("cec_tv_power", ui.cec_tv_power === false)
        else if (k === "cec_volume") tv.setUi("cec_volume", ui.cec_volume === "tv" ? "box" : "tv")
        else if (k === "freeze_after_s") {
            var fi = freezeSteps.indexOf(freezeValue()); if (fi < 0) fi = 2
            tv.setUi("freeze_after_s", freezeSteps[Math.max(0, Math.min(freezeSteps.length - 1, fi + dir))])
        }
        else if (k === "android_autoclose_min") {
            var ac = ui.android_autoclose_min === undefined ? 10 : ui.android_autoclose_min
            var ai = autocloseSteps.indexOf(ac); if (ai < 0) ai = 2
            tv.setUi("android_autoclose_min", autocloseSteps[Math.max(0, Math.min(autocloseSteps.length - 1, ai + dir))])
        }
        else if (k === "max_apps") {
            var j = maxAppsSteps.indexOf(maxAppsValue()); if (j < 0) j = 2
            tv.setUi("max_apps", maxAppsSteps[Math.max(0, Math.min(maxAppsSteps.length - 1, j + dir))])
        }
    }

    Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.55) }

    Rectangle {
        anchors { right: parent.right; top: parent.top; bottom: parent.bottom }
        width: 860
        color: theme.panel
        Text {
            id: header
            x: 64; y: 72
            text: "Настройки"; color: theme.text
            font.pixelSize: 56; font.weight: Font.Bold
        }
        ListView {
            id: list
            anchors { top: header.bottom; topMargin: 40; left: parent.left; right: parent.right; bottom: parent.bottom
                      leftMargin: 48; rightMargin: 48; bottomMargin: 48 }
            model: root.rows
            onModelChanged: if (root.opacity > 0) { currentIndex = Math.min(root.keepIndex, count - 1); positionViewAtIndex(currentIndex, ListView.Contain) }
            Keys.onUpPressed: { decrementCurrentIndex(); root.keepIndex = currentIndex }
            Keys.onDownPressed: { incrementCurrentIndex(); root.keepIndex = currentIndex }
            spacing: 10
            clip: true
            keyNavigationWraps: false
            highlightMoveDuration: theme.dur
            delegate: Rectangle {
                readonly property bool hl: ListView.isCurrentItem
                width: list.width; height: 84; radius: 18
                readonly property bool danger: modelData.danger === true
                color: danger ? (hl ? "#dc2626" : "#7f1d1d") : (hl ? (theme.dark ? "#f5f5f7" : "#1d1d1f") : "transparent")
                scale: hl ? 1.02 : 1.0
                Behavior on scale { NumberAnimation { duration: theme.dur } }
                Text { id: rowTitle; anchors { left: parent.left; leftMargin: 28; verticalCenter: parent.verticalCenter }
                       text: modelData.title; font.pixelSize: 30
                       color: parent.danger ? "white" : (parent.hl ? (theme.dark ? "#111" : "#fff") : theme.text) }
                Text { anchors { right: parent.right; rightMargin: 28; verticalCenter: parent.verticalCenter }
                       text: modelData.value; font.pixelSize: 26; elide: Text.ElideRight
                       width: Math.max(80, parent.width - rowTitle.implicitWidth - 28 - 28 - 32)
                       horizontalAlignment: Text.AlignRight
                       color: parent.danger ? "#fecaca" : (parent.hl ? (theme.dark ? "#333" : "#ddd") : theme.sub) }
            }
            Keys.onLeftPressed: root.change(-1)
            Keys.onRightPressed: root.change(1)
            Keys.onReturnPressed: activate()
            Keys.onEnterPressed: activate()
            Keys.onEscapePressed: root.close()
            Keys.onBackPressed: root.close()
            Keys.onMenuPressed: root.close()
            function activate() {
                root.keepIndex = currentIndex
                var k = root.rows[currentIndex].key
                if (k === "reorder") { root.opacity = 0; root.reorderRequested() }
                else if (k === "webremote") tv.webRemote()
                else if (k === "stop_all" && !root.closing) {
                    if (root.openCount() > 0) { root.closing = true; closingTimer.restart() }
                    tv.stopAll()
                }
                else if (k === "volume") tv.volumeMute()
                else if (k === "audio_output") root.cycleOutput(1)
                else if (k === "bluetooth") btPanel.open()
                else if (k === "resolution") {
                    if (root.resChoice && root.resChoice !== root.resCurrent()) tv.setResolution(root.resChoice)
                    else root.change(1)
                }
                else root.change(1)
            }
        }
    }

    // ---------- Bluetooth: список устройств ----------
    FocusScope {
        id: btPanel
        anchors.fill: parent
        visible: opacity > 0
        opacity: 0
        Behavior on opacity { NumberAnimation { duration: theme ? theme.dur : 0 } }
        function open() { opacity = 1; btList.currentIndex = 0; btList.forceActiveFocus(); tv.devicesRefresh() }
        function close() { opacity = 0; list.forceActiveFocus() }
        readonly property var items: [{ action: "scan" }].concat(root.bt.devices || [])
        function iconText(icon) {
            if (/audio-head/.test(icon)) return "🎧"
            if (/audio/.test(icon)) return "🔊"
            if (/gaming/.test(icon)) return "🎮"
            if (/keyboard/.test(icon)) return "⌨"
            if (/mouse/.test(icon)) return "🖱"
            if (/phone/.test(icon)) return "📱"
            return "•"
        }
        Timer { interval: 3000; repeat: true; running: btPanel.visible; onTriggered: tv.devicesRefresh() }

        Rectangle {
            anchors { right: parent.right; top: parent.top; bottom: parent.bottom }
            width: 860
            color: theme.panel
            Text { id: btHeader; x: 64; y: 72; text: "Bluetooth"; color: theme.text; font.pixelSize: 56; font.weight: Font.Bold }
            Text { anchors { left: btHeader.left; top: btHeader.bottom; topMargin: 8 }
                   text: "OK — подключить / отключить · ← — забыть устройство · Назад — выйти"
                   color: theme.sub; font.pixelSize: 22 }
            ListView {
                id: btList
                anchors { top: btHeader.bottom; topMargin: 64; left: parent.left; right: parent.right; bottom: parent.bottom
                          leftMargin: 48; rightMargin: 48; bottomMargin: 48 }
                model: btPanel.items
                spacing: 10
                clip: true
                delegate: Rectangle {
                    readonly property bool hl: ListView.isCurrentItem
                    readonly property bool isScan: modelData.action === "scan"
                    width: btList.width; height: 84; radius: 18
                    color: hl ? (theme.dark ? "#f5f5f7" : "#1d1d1f") : "transparent"
                    Text { id: btTitle; anchors { left: parent.left; leftMargin: 28; verticalCenter: parent.verticalCenter }
                           font.pixelSize: 30; color: parent.hl ? (theme.dark ? "#111" : "#fff") : theme.text
                           text: parent.isScan ? (root.bt.scanning ? "Поиск устройств…" : "Найти устройства")
                                               : btPanel.iconText(modelData.icon) + "  " + modelData.name }
                    Text { anchors { right: parent.right; rightMargin: 28; verticalCenter: parent.verticalCenter }
                           font.pixelSize: 24; color: parent.hl ? (theme.dark ? "#333" : "#ddd") : theme.sub
                           text: parent.isScan ? "" : (modelData.connected ? "подключено" : (modelData.paired ? "сопряжено" : "")) }
                }
                Keys.onReturnPressed: activate()
                Keys.onEnterPressed: activate()
                Keys.onLeftPressed: {
                    var d = btPanel.items[currentIndex]
                    if (d && d.mac && d.paired) tv.bluetooth("forget", d.mac)
                }
                Keys.onEscapePressed: btPanel.close()
                Keys.onBackPressed: btPanel.close()
                Keys.onMenuPressed: btPanel.close()
                function activate() {
                    var d = btPanel.items[currentIndex]
                    if (!d) return
                    if (d.action === "scan") tv.bluetooth("scan", "")
                    else tv.bluetooth(d.connected ? "disconnect" : "connect", d.mac)
                }
            }
        }
    }
}
