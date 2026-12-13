import QtQuick

// Панель настроек, полностью управляемая стрелками/OK/Back. Верхний уровень — разделы;
// OK — войти, Назад — выйти из раздела. Bluetooth и Wi-Fi — свои панели поверх.
FocusScope {
    id: root
    property var theme
    signal closed()
    signal reorderRequested()
    visible: opacity > 0
    opacity: 0
    Behavior on opacity { NumberAnimation { duration: theme ? theme.dur : 0 } }

    function open() {
        // старые панели (Bluetooth, Wi-Fi, пароль) не должны остаться поверх
        btPanel.opacity = 0; wifiPanel.opacity = 0; pwPanel.opacity = 0; pickPanel.opacity = 0
        resChoice = ""; section = ""; keepIndex = 0; opacity = 1
        list.currentIndex = 0; list.forceActiveFocus(); tv.devicesRefresh()
    }
    function close() { btPanel.opacity = 0; wifiPanel.opacity = 0; pwPanel.opacity = 0; pickPanel.opacity = 0; opacity = 0; closed() }

    readonly property var ui: tv.ui
    readonly property var net: tv.status.network || {}
    readonly property var aud: tv.status.audio || {}
    readonly property var devs: tv.devices || {}
    readonly property var outs: devs.outputs || []
    readonly property var bt: devs.bluetooth || ({ adapter: {}, devices: [] })
    readonly property var wf: devs.wifi || ({ available: false, networks: [] })
    readonly property var ha: devs.ha || ({ sensors: [], cities: [] })
    readonly property var androidApps: devs.android_apps || []
    function androidTilesLabel() {
        var n = androidApps.filter(function (a) { return a.shown }).length
        return androidApps.length ? n + " из " + androidApps.length + " · OK — выбрать" : "приложений нет"
    }
    function toggleAndroidTile(pkg) {
        var sel = androidApps.filter(function (a) { return a.shown && a.pkg !== pkg }).map(function (a) { return a.pkg })
        var was = androidApps.some(function (a) { return a.pkg === pkg && a.shown })
        if (!was) sel.push(pkg)
        tv.setUi("android_tiles", sel)
        tv.devicesRefresh()
    }
    function sensorName(id) {
        if (!id) return "не выбран"
        var ss = ha.sensors || []
        for (var i = 0; i < ss.length; i++) if (ss[i].id === id) return ss[i].name
        return id
    }
    function haStatus() {
        if (!ha.url) return "OK — указать адрес"
        if (!ha.has_token) return "нужен токен"
        return ha.status || "проверяю…"
    }
    readonly property bool audioAuto: devs.audio_auto !== false
    function outputTitle() {
        var t = outs.length ? outs[0].title : "нет выхода"
        for (var i = 0; i < outs.length; i++) if (outs[i]["default"]) t = outs[i].title
        return audioAuto ? "Авто — " + t : t
    }
    function btValue() {
        var c = (bt.devices || []).filter(function (d) { return d.connected })
        return c.length ? c.map(function (d) { return d.name }).join(", ") : "OK — устройства"
    }
    function speedLabel(mbit) {
        if (!mbit) return ""
        return mbit >= 1000 ? (Math.round(mbit / 100) / 10).toString().replace(".", ",") + " Гбит/с" : mbit + " Мбит/с"
    }
    function ethValue() {
        if (wf.eth_on === false) return "Выкл — трафик через Wi-Fi"
        var l = wf.eth_link || {}
        if (!l.carrier) return "Вкл · кабель не подключён"
        return "Вкл · " + (speedLabel(l.speed) || "скорость неизвестна") + (l.duplex === "half" ? " (полудуплекс)" : "")
    }
    function networkSummary() {
        var parts = []
        var l = wf.eth_link || {}
        if (wf.eth_on !== false && l.carrier) parts.push("кабель " + (speedLabel(l.speed) || ""))
        if (wf.connected) parts.push("Wi-Fi " + (wf.bitrate ? speedLabel(wf.bitrate) : wf.connected))
        return parts.length ? parts.join(" · ") : ((net.addresses || []).length ? "подключено" : "нет подключения")
    }
    function wifiValue() {
        if (!wf.available) return wf.error || "нет адаптера"
        if (wf.busy === "connect") return "подключаю…"
        if (wf.connected) return wf.connected + (wf.ip ? (wf.bitrate ? " · " + speedLabel(wf.bitrate) : "") : " (без адреса)")
        return wf.saved ? "не подключено" : "OK — выбрать сеть"
    }
    // Авто (0) → выходы по очереди → снова Авто
    function cycleOutput(dir) {
        var ids = [0].concat(outs.map(function (o) { return o.id }))
        var i = 0
        if (!audioAuto) for (var j = 0; j < outs.length; j++) if (outs[j]["default"]) i = j + 1
        tv.audioOutput(ids[(i + dir + ids.length) % ids.length])
    }

    function cycle(key, values, dir) {
        var i = values.indexOf(ui[key]); if (i < 0) i = 0
        tv.setUi(key, values[(i + dir + values.length) % values.length])
    }
    function step(key, steps, def, dir) {
        var v = ui[key] === undefined || ui[key] === null ? def : ui[key]
        var i = steps.indexOf(v); if (i < 0) i = steps.indexOf(def)
        tv.setUi(key, steps[Math.max(0, Math.min(steps.length - 1, i + dir))])
    }
    function label(map, v) { return map[v] !== undefined ? map[v] : v }
    readonly property var themeOrder: ["dark", "oled", "graphite", "midnight", "nord", "forest", "sunset", "light", "sand", "lavender"]
    readonly property var themeLabels: ({ dark: "Тёмная", oled: "Чёрная (OLED)", graphite: "Графит", midnight: "Полночь",
                                          nord: "Северная", forest: "Лес", sunset: "Закат", light: "Светлая",
                                          sand: "Песок", lavender: "Лаванда" })
    readonly property var autocloseSteps: [0, 5, 10, 15, 30, 60, 120]
    function autocloseLabel(v) {
        if (v === undefined || v === null) v = 30
        if (v === 0) return "нет"
        return v < 60 ? "через " + v + " мин" : "через " + (v / 60) + " ч"
    }
    readonly property var freezeSteps: [0, 1, 5, 10, 30, 60]
    function freezeValue() { return ui.freeze_after_s === undefined || ui.freeze_after_s === null ? 10 : ui.freeze_after_s }
    function freezeLabel() { var v = freezeValue(); return v === 0 ? "выкл" : (v === 1 ? "сразу" : "через " + v + " с") }
    readonly property var standbySteps: [0, 60, 180, 1440, 2880, 4320]
    function standbyLabel() {
        var v = ui.auto_standby_min || 0
        if (v === 0) return "нет"
        if (v < 1440) return "без действий " + (v / 60) + " ч"
        var d = v / 1440
        return "без действий " + d + (d === 1 ? " день" : " дня")
    }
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

    // ---------- разделы ----------
    property string section: ""
    property int sectionIndex: 0
    readonly property var sectionTitles: ({ screen: "Экран и плитки", sound: "Звук", network: "Сеть",
                                            apps: "Приложения", power: "Питание и HDMI-CEC", weather: "Погода и Home Assistant" })
    readonly property var rows: section === "screen" ? [
        { key: "resolution", title: "Разрешение экрана", value: resValue() },
        { key: "theme", title: "Тема", value: label(themeLabels, ui.theme || "dark") },
        { key: "tile_shape", title: "Форма плиток", value: label({ rounded: "Скруглённые", square: "Прямые", soft: "Мягкие" }, ui.tile_shape || "rounded") },
        { key: "background", title: "Фон", value: label({ aurora: "Цветное сияние", plain: "Однотонный" }, ui.background || "aurora") },
        { key: "animations", title: "Анимации", value: label({ full: "Полные", reduced: "Сниженные", off: "Выключены" }, ui.animations || "full") },
        { key: "window_fade", title: "Затемнение при переключении", value: ui.window_fade === false ? "Выкл" : "Вкл" },
        { key: "parallax", title: "Параллакс плиток", value: ui.parallax === false ? "Выкл" : "Вкл" },
        { key: "screensaver_min", title: "Заставка (часы и погода)", value: (ui.screensaver_min || 0) === 0 ? "Выкл" : "без действий " + ui.screensaver_min + " мин" },
        { key: "show_clock", title: "Часы", value: ui.show_clock === false ? "Скрыты" : "Показаны" },
        { key: "tile_labels", title: "Подписи плиток", value: ui.tile_labels === false ? "Скрыты" : (ui.tile_labels === "below" ? "Под плиткой" : "На плитке") },
        { key: "columns", title: "Плиток в ряд", value: ui.columns === 4 ? "4 (крупнее)" : "5" },
        { key: "reorder", title: "Порядок плиток", value: "OK — переместить выбранную" }
    ] : section === "sound" ? [
        { key: "audio_output", title: "Аудиовыход", value: outputTitle() },
        { key: "volume", title: "Громкость", value: aud.available ? (aud.muted ? "Без звука" : aud.volume + "%") : "нет выхода" },
        { key: "cec_volume", title: "Громкость с пульта", value: ui.cec_volume === "tv" ? "Телевизор (HDMI-CEC)" : "Приставка" },
        { key: "bluetooth", title: "Bluetooth-наушники", value: btValue() }
    ] : section === "network" ? [
        { key: "wifi", title: "Wi-Fi", value: wifiValue() },
        { key: "ethernet", title: "Проводная сеть" + (wf.eth ? " (" + wf.eth + ")" : ""), value: ethValue() },
        { key: "network", title: "Адреса", value: (net.addresses || []).map(function (a) { return a.iface + " " + a.ip }).join(", ") || "нет подключения" },
        { key: "hostname", title: "Имя устройства", value: net.hostname || "" },
        { key: "webremote", title: "Веб-пульт с телефона", value: "OK — показать код и QR" }
    ] : section === "apps" ? [
        { key: "android_tiles", title: "Плитки Android", value: androidTilesLabel() },
        { key: "freeze_after_s", title: "Сон приложений в фоне", value: freezeLabel() },
        { key: "autoclose_min", title: "Автозакрытие в фоне", value: autocloseLabel(ui.autoclose_min) },
        { key: "android_autoclose_min", title: "Автозакрытие Android", value: autocloseLabel(ui.android_autoclose_min === undefined ? 10 : ui.android_autoclose_min) },
        { key: "max_apps", title: "Открытых приложений", value: maxAppsLabel(ui.max_apps) },
        { key: "keep_alive", title: "YouTube для трансляций", value: ui.keep_alive === false ? "закрывать как все" : "не закрывать" },
        { key: "gamepad_nav", title: "Геймпад как пульт", value: ui.gamepad_nav === false ? "Выкл" : "Вкл (кроме игр, Kodi, YouTube, Plex)" }
    ] : section === "weather" ? [
        { key: "w_city", title: "Город для погоды", value: ha.place || "OK — выбрать" },
        { key: "ha_url", title: "Home Assistant: адрес", value: ha.url || "не указан" },
        { key: "ha_token", title: "Токен доступа", value: ha.has_token ? "задан · OK — заменить" : "не задан · OK — ввести" },
        { key: "ha_outdoor", title: "Датчик на улице", value: sensorName(ha.outdoor) },
        { key: "ha_indoor", title: "Датчик в доме", value: sensorName(ha.indoor) },
        { key: "ha_label", title: "Подпись датчика в доме", value: ha.indoor_label || "Дома" },
        { key: "ha_status", title: "Состояние", value: haStatus() }
    ] : section === "power" ? [
        { key: "auto_standby_min", title: "Автоожидание", value: standbyLabel() },
        { key: "sleep_mode", title: "Сон приставки", value: ui.sleep_mode === "suspend" ? "Глубокий (будит смена входа HDMI)" : "Ожидание (готова сразу)" },
        { key: "cec_sleep_with_tv", title: "Ожидание вместе с телевизором", value: ui.cec_sleep_with_tv === false ? "Выкл" : "Вкл" },
        { key: "cec_tv_power", title: "Телевизор вместе с приставкой", value: ui.cec_tv_power === false ? "Выкл" : "Вкл" },
        { key: "wake_tv_on_input", title: "Любая кнопка включает телевизор", value: ui.wake_tv_on_input === false ? "Выкл" : "Вкл" }
    ] : [
        { key: "stop_all", title: "Закрыть все приложения", danger: true, value: closing ? "закрываю…" : (openCount() > 0 ? "открыто: " + openCount() : "нет открытых") },
        { key: "sec:screen", title: "Экран и плитки", value: (resLabels[resCurrent()] || resCurrent()) + ", " + label(themeLabels, ui.theme || "dark").toLowerCase() },
        { key: "sec:sound", title: "Звук", value: outputTitle() },
        { key: "bluetooth", title: "Bluetooth", value: btValue() },
        { key: "sec:network", title: "Сеть и Wi-Fi", value: networkSummary() },
        { key: "sec:apps", title: "Приложения", value: "сон в фоне: " + freezeLabel() },
        { key: "sec:weather", title: "Погода и Home Assistant", value: (ha.place || "город не выбран") + (ha.url ? " · HA: " + haStatus() : "") },
        { key: "sec:power", title: "Питание и HDMI-CEC", value: "автоожидание: " + standbyLabel() }
    ]
    function enterSection(s) { sectionIndex = list.currentIndex; section = s; keepIndex = 0; list.currentIndex = 0 }
    function back() {
        if (section === "") { close(); return }
        section = ""; keepIndex = sectionIndex; list.currentIndex = sectionIndex
    }

    // rows пересчитывается при любом изменении настроек — ListView сбрасывает currentIndex на 0.
    // Запоминаем выбранную строку и возвращаем её после пересборки модели.
    property int keepIndex: 0
    // «Закрыть все»: пока менеджер закрывает приложения, строка показывает «закрываю…»
    property bool closing: false
    Timer { id: closingTimer; interval: 30000; onTriggered: root.closing = false }
    Timer { interval: 4000; repeat: true; running: root.visible && (root.section === "network" || root.section === "weather"); onTriggered: tv.devicesRefresh() }
    Connections {
        target: tv
        function onAppsChanged() { if (root.closing && root.openCount() === 0) { root.closing = false; closingTimer.stop() } }
    }
    function change(dir) {
        keepIndex = list.currentIndex
        var k = rows[list.currentIndex].key
        if (k === "theme") cycle("theme", themeOrder, dir)
        else if (k === "screensaver_min") step("screensaver_min", [0, 5, 10, 30], 0, dir)
        else if (k === "tile_shape") cycle("tile_shape", ["rounded", "soft", "square"], dir)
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
        else if (k === "autoclose_min") step("autoclose_min", autocloseSteps, 30, dir)
        else if (k === "sleep_mode") tv.setUi("sleep_mode", ui.sleep_mode === "suspend" ? "standby" : "suspend")
        else if (k === "cec_sleep_with_tv") tv.setUi("cec_sleep_with_tv", ui.cec_sleep_with_tv === false)
        else if (k === "cec_tv_power") tv.setUi("cec_tv_power", ui.cec_tv_power === false)
        else if (k === "cec_volume") tv.setUi("cec_volume", ui.cec_volume === "tv" ? "box" : "tv")
        else if (k === "freeze_after_s") step("freeze_after_s", freezeSteps, 10, dir)
        else if (k === "auto_standby_min") step("auto_standby_min", standbySteps, 0, dir)
        else if (k === "android_autoclose_min") step("android_autoclose_min", autocloseSteps, 10, dir)
        else if (k === "max_apps") step("max_apps", maxAppsSteps, 3, dir)
        else if (k === "gamepad_nav") tv.setUi("gamepad_nav", ui.gamepad_nav === false)
        else if (k === "wake_tv_on_input") tv.setUi("wake_tv_on_input", ui.wake_tv_on_input === false)
        else if (k === "ethernet") tv.wifi(wf.eth_on === false ? "eth_on" : "eth_off", "", "")
    }

    Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.55) }

    Rectangle {
        anchors { right: parent.right; top: parent.top; bottom: parent.bottom }
        width: 860
        color: theme.panel
        Text {
            id: header
            x: 64; y: 72
            text: root.section ? root.sectionTitles[root.section] : "Настройки"; color: theme.text
            font.pixelSize: 56; font.weight: Font.Bold
        }
        Text { anchors { left: header.left; top: header.bottom; topMargin: 8 }
               visible: root.section !== ""
               text: "← → — изменить · OK — выбрать · Назад — к разделам"
               color: theme.sub; font.pixelSize: 22 }
        ListView {
            id: list
            anchors { top: header.bottom; topMargin: 56; left: parent.left; right: parent.right; bottom: parent.bottom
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
                readonly property bool isSection: modelData.key.indexOf("sec:") === 0 || (root.section === "" && modelData.key === "bluetooth")
                width: list.width; height: 84; radius: 18
                readonly property bool danger: modelData.danger === true
                color: danger ? (hl ? "#dc2626" : "#7f1d1d") : (hl ? theme.hl : "transparent")
                scale: hl ? 1.02 : 1.0
                Behavior on scale { NumberAnimation { duration: theme.dur } }
                Text { id: rowTitle; anchors { left: parent.left; leftMargin: 28; verticalCenter: parent.verticalCenter }
                       text: modelData.title; font.pixelSize: 30
                       font.weight: parent.isSection ? Font.DemiBold : Font.Normal
                       color: parent.danger ? "white" : (parent.hl ? theme.hlText : theme.text) }
                Text { anchors { right: parent.right; rightMargin: parent.isSection ? 56 : 28; verticalCenter: parent.verticalCenter }
                       text: modelData.value; font.pixelSize: 26; elide: Text.ElideRight
                       width: Math.max(80, parent.width - rowTitle.implicitWidth - 28 - (parent.isSection ? 56 : 28) - 32)
                       horizontalAlignment: Text.AlignRight
                       color: parent.danger ? "#fecaca" : (parent.hl ? theme.hlSub : theme.sub) }
                Text { visible: parent.isSection
                       anchors { right: parent.right; rightMargin: 24; verticalCenter: parent.verticalCenter }
                       text: "›"; font.pixelSize: 40
                       color: parent.hl ? theme.hlSub : theme.sub }
            }
            Keys.onLeftPressed: if (root.section !== "") root.change(-1)
            Keys.onRightPressed: if (root.section !== "") root.change(1)
            Keys.onReturnPressed: activate()
            Keys.onEnterPressed: activate()
            Keys.onEscapePressed: root.back()
            Keys.onBackPressed: root.back()
            Keys.onMenuPressed: root.close()
            function activate() {
                root.keepIndex = currentIndex
                var k = root.rows[currentIndex].key
                if (k.indexOf("sec:") === 0) root.enterSection(k.substring(4))
                else if (k === "reorder") { root.opacity = 0; root.reorderRequested() }
                else if (k === "webremote") tv.webRemote()
                else if (k === "stop_all" && !root.closing) {
                    if (root.openCount() > 0) { root.closing = true; closingTimer.restart() }
                    tv.stopAll()
                }
                else if (k === "stop_all") {}
                else if (k === "volume") tv.volumeMute()
                else if (k === "audio_output") root.cycleOutput(1)
                else if (k === "bluetooth") btPanel.open()
                else if (k === "wifi") wifiPanel.open()
                else if (k === "w_city") pwPanel.openFor("city", "Город для погоды", "", 2, 80, "Найти", false)
                else if (k === "ha_url") pwPanel.openFor("ha_url", "Адрес Home Assistant (например 192.168.1.10:8123)", root.ha.url || "", 3, 200, "Сохранить", true)
                else if (k === "ha_token") pwPanel.openFor("ha_token", "Токен Home Assistant (Профиль → Безопасность → Долгосрочные токены)", "", 20, 4096, "Сохранить", true)
                else if (k === "ha_label") pwPanel.openFor("ha_label", "Подпись датчика в доме", root.ha.indoor_label || "", 1, 40, "Сохранить", false)
                else if (k === "ha_outdoor" || k === "ha_indoor") pickPanel.open(k)
                else if (k === "android_tiles") pickPanel.open("android")
                else if (k === "ha_status") { tv.haSensors() }
                else if (k === "network" || k === "hostname") {}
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
                    color: hl ? theme.hl : "transparent"
                    Text { id: btTitle; anchors { left: parent.left; leftMargin: 28; verticalCenter: parent.verticalCenter }
                           font.pixelSize: 30; color: parent.hl ? theme.hlText : theme.text
                           text: parent.isScan ? (root.bt.scanning ? "Поиск устройств…" : "Найти устройства")
                                               : btPanel.iconText(modelData.icon) + "  " + modelData.name }
                    Text { anchors { right: parent.right; rightMargin: 28; verticalCenter: parent.verticalCenter }
                           font.pixelSize: 24; color: parent.hl ? theme.hlSub : theme.sub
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

    // ---------- Wi-Fi: список сетей ----------
    FocusScope {
        id: wifiPanel
        anchors.fill: parent
        visible: opacity > 0
        opacity: 0
        Behavior on opacity { NumberAnimation { duration: theme ? theme.dur : 0 } }
        function open() { opacity = 1; wfList.currentIndex = 0; wfList.forceActiveFocus(); tv.wifi("scan", "", "") }
        function close() { opacity = 0; list.forceActiveFocus() }
        readonly property var items: [{ action: "scan" }]
            .concat(root.wf.saved ? [{ action: "forget" }] : [])
            .concat(root.wf.networks || [])
        function bars(n) { var b = n || 1; return "▂▄▆█".substring(0, b) + "    ".substring(0, 4 - b) }
        Timer { interval: 3000; repeat: true; running: wifiPanel.visible; onTriggered: tv.devicesRefresh() }

        Rectangle {
            anchors { right: parent.right; top: parent.top; bottom: parent.bottom }
            width: 860
            color: theme.panel
            Text { id: wfHeader; x: 64; y: 72; text: "Wi-Fi"; color: theme.text; font.pixelSize: 56; font.weight: Font.Bold }
            Text { id: wfStatus; anchors { left: wfHeader.left; right: parent.right; rightMargin: 48; top: wfHeader.bottom; topMargin: 8 }
                   wrapMode: Text.WordWrap; font.pixelSize: 24
                   color: root.wf.error ? "#f87171" : theme.sub
                   text: root.wf.error ? root.wf.error
                         : root.wf.busy === "connect" ? "Подключаю к «" + root.wf.target + "»…"
                         : root.wf.connected ? "Подключено: " + root.wf.connected + (root.wf.ip ? " · " + root.wf.ip : "")
                         : "OK — подключиться · Назад — выйти" }
            ListView {
                id: wfList
                anchors { top: wfStatus.bottom; topMargin: 32; left: parent.left; right: parent.right; bottom: parent.bottom
                          leftMargin: 48; rightMargin: 48; bottomMargin: 48 }
                model: wifiPanel.items
                spacing: 10
                clip: true
                onModelChanged: currentIndex = Math.min(Math.max(currentIndex, 0), count - 1)
                delegate: Rectangle {
                    readonly property bool hl: ListView.isCurrentItem
                    readonly property string act: modelData.action || ""
                    width: wfList.width; height: 84; radius: 18
                    color: hl ? theme.hl : "transparent"
                    Text { anchors { left: parent.left; leftMargin: 28; right: wfRight.left; rightMargin: 16; verticalCenter: parent.verticalCenter }
                           font.pixelSize: 30; elide: Text.ElideRight
                           color: parent.hl ? theme.hlText : theme.text
                           text: parent.act === "scan" ? (root.wf.busy === "scan" ? "Поиск сетей…" : "Обновить список")
                               : parent.act === "forget" ? "Забыть сеть «" + root.wf.saved + "»"
                               : (modelData.secure ? "🔒 " : "") + modelData.ssid }
                    Text { id: wfRight; anchors { right: parent.right; rightMargin: 28; verticalCenter: parent.verticalCenter }
                           font.pixelSize: 24; font.family: "monospace"
                           color: parent.hl ? theme.hlSub : theme.sub
                           text: parent.act ? "" : ((modelData.ssid === root.wf.connected ? "подключено  " : "") + wifiPanel.bars(modelData.bars)) }
                }
                Keys.onReturnPressed: activate()
                Keys.onEnterPressed: activate()
                Keys.onEscapePressed: wifiPanel.close()
                Keys.onBackPressed: wifiPanel.close()
                Keys.onMenuPressed: wifiPanel.close()
                function activate() {
                    var d = wifiPanel.items[currentIndex]
                    if (!d || root.wf.busy === "connect") return
                    if (d.action === "scan") tv.wifi("scan", "", "")
                    else if (d.action === "forget") tv.wifi("forget", "", "")
                    else if (d.ssid === root.wf.connected) return
                    else if (d.secure) pwPanel.open(d.ssid)
                    else tv.wifi("connect", d.ssid, "")
                }
            }
        }
    }

    // ---------- Ввод текста: экранная клавиатура (пульт) или ввод с веб-пульта/клавиатуры ----------
    // Пароль Wi-Fi, адрес и токен Home Assistant, подпись, поиск города.
    FocusScope {
        id: pwPanel
        anchors.fill: parent
        visible: opacity > 0
        opacity: 0
        Behavior on opacity { NumberAnimation { duration: theme ? theme.dur : 0 } }
        property string purpose: "wifi"
        property string ssid: ""
        property string title: ""
        property string text: ""
        property int minLen: 8
        property int maxLen: 63
        property string okLabel: "Подключить"
        property bool ascii: true       // только латиница (пароль, адрес, токен)
        property bool ru: false
        property bool upper: false
        property bool symbols: false
        property int r: 1
        property int c: 0
        readonly property var lower: ["1234567890", "qwertyuiop", "asdfghjkl-", "zxcvbnm_.@"]
        readonly property var lowerRu: ["1234567890", "йцукенгшщзх", "фывапролджэ", "ячсмитьбю.-"]
        readonly property var sym: ["1234567890", "!@#$%^&*()", "-_=+[]{}~`", ";:'\",.<>/?", "\\|"]
        readonly property var special: ascii ? ["⇧", "!#1", "пробел", "⌫", okLabel]
                                             : ["⇧", "!#1", ru ? "EN" : "RU", "пробел", "⌫", okLabel]
        readonly property var charRows: {
            var base = symbols ? sym : (ru ? lowerRu : lower)
            return (upper && !symbols) ? base.map(function (s) { return s.toUpperCase() }) : base
        }
        readonly property int rowCount: charRows.length + 1
        function rowLen(i) { return i < charRows.length ? charRows[i].length : special.length }
        function openFor(p, t, initial, mn, mx, ok, onlyAscii) {
            purpose = p; title = t; text = initial || ""; minLen = mn; maxLen = mx; okLabel = ok
            ascii = onlyAscii; ru = !onlyAscii; upper = false; symbols = false; r = 1; c = 0
            opacity = 1; forceActiveFocus()
        }
        function open(s) { ssid = s; openFor("wifi", "Пароль сети «" + s + "»", "", 8, 63, "Подключить", true) }
        function back() { opacity = 0; text = ""; if (purpose === "wifi") wfList.forceActiveFocus(); else list.forceActiveFocus() }
        function close() { back() }
        function add(ch) { if (text.length < maxLen) text += ch }
        function press() {
            if (r < charRows.length) { add(charRows[r][c]); return }
            var k = special[c]
            if (k === "⇧") upper = !upper
            else if (k === "!#1") { symbols = !symbols; r = Math.min(r, rowCount - 1) }
            else if (k === "RU" || k === "EN") { ru = !ru; symbols = false }
            else if (k === "пробел") add(" ")
            else if (k === "⌫") text = text.slice(0, -1)
            else submit()
        }
        function submit() {
            if (text.length < minLen) return
            var v = text
            if (purpose === "wifi") tv.wifi("connect", ssid, v)
            else if (purpose === "ha_url") tv.haSet("ha_url", v.trim())
            else if (purpose === "ha_token") tv.haToken(v.trim())
            else if (purpose === "ha_label") tv.haSet("ha_indoor_label", v.trim())
            else if (purpose === "city") { tv.weatherCity(v.trim()); text = ""; opacity = 0; pickPanel.open("city"); return }
            back()
        }
        function move(dr, dc) {
            if (dr !== 0) {
                var nr = Math.max(0, Math.min(rowCount - 1, r + dr))
                c = Math.round(c * (rowLen(nr) - 1) / Math.max(1, rowLen(r) - 1))
                r = nr
            } else c = (c + dc + rowLen(r)) % rowLen(r)
        }
        Keys.onPressed: function (e) {
            if (e.key === Qt.Key_Up) move(-1, 0)
            else if (e.key === Qt.Key_Down) move(1, 0)
            else if (e.key === Qt.Key_Left) move(0, -1)
            else if (e.key === Qt.Key_Right) move(0, 1)
            else if (e.key === Qt.Key_Return || e.key === Qt.Key_Enter) press()
            else if (e.key === Qt.Key_Escape || e.key === Qt.Key_Back) back()
            else if (e.key === Qt.Key_Backspace) text = text.slice(0, -1)
            else if (e.text && e.text.length === 1 && e.text >= " " && (!ascii || e.text <= "~")) add(e.text)
            else return
            e.accepted = true
        }

        Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.6) }
        Rectangle {
            anchors.centerIn: parent
            width: 1180; height: 760; radius: 32
            color: theme.panel
            Text { id: pwTitle; x: 56; y: 44; text: pwPanel.title; color: theme.text
                   font.pixelSize: 40; font.weight: Font.Bold; width: parent.width - 112; elide: Text.ElideRight }
            Rectangle {
                id: pwField
                x: 56; anchors.top: pwTitle.bottom; anchors.topMargin: 24
                width: parent.width - 112; height: 80; radius: 16
                color: theme.chip
                Text { anchors { left: parent.left; leftMargin: 24; right: parent.right; rightMargin: 24; verticalCenter: parent.verticalCenter }
                       text: pwPanel.text + "▏"; color: theme.text; font.pixelSize: 36; font.family: "monospace"; elide: Text.ElideLeft }
            }
            Text { anchors { left: pwField.left; top: pwField.bottom; topMargin: 8 }
                   text: (pwPanel.text.length < pwPanel.minLen ? "не меньше " + pwPanel.minLen + " символов · " : pwPanel.text.length + " символов · ")
                         + (pwPanel.purpose === "ha_token" ? "токен удобнее вставить с веб-пульта (поле «Текст»)" : "можно набрать с веб-пульта")
                   color: theme.sub; font.pixelSize: 22 }
            Column {
                anchors { horizontalCenter: parent.horizontalCenter; top: pwField.bottom; topMargin: 56 }
                spacing: 12
                Repeater {
                    model: pwPanel.rowCount
                    Row {
                        readonly property int ri: index
                        anchors.horizontalCenter: parent.horizontalCenter
                        spacing: 12
                        Repeater {
                            model: pwPanel.rowLen(ri)
                            Rectangle {
                                readonly property bool sp: ri >= pwPanel.charRows.length
                                readonly property bool hl: pwPanel.r === ri && pwPanel.c === index
                                readonly property string cap: sp ? pwPanel.special[index] : pwPanel.charRows[ri][index]
                                width: sp ? (cap === "пробел" ? (pwPanel.ascii ? 300 : 220) : (cap === pwPanel.okLabel ? 260 : 120)) : (pwPanel.charRows[ri].length > 10 ? 84 : 92)
                                height: 80; radius: 14
                                color: hl ? theme.hl
                                          : ((cap === "⇧" && pwPanel.upper) || (cap === "!#1" && pwPanel.symbols) ? "#2563eb"
                                             : theme.chip)
                                opacity: cap === pwPanel.okLabel && pwPanel.text.length < pwPanel.minLen ? 0.5 : 1
                                Text { anchors.centerIn: parent; text: parent.cap; font.pixelSize: parent.sp ? 28 : 36
                                       color: parent.hl ? theme.hlText : theme.text }
                            }
                        }
                    }
                }
            }
        }
    }

    // ---------- Выбор из списка: датчики Home Assistant, найденные города ----------
    FocusScope {
        id: pickPanel
        anchors.fill: parent
        visible: opacity > 0
        opacity: 0
        Behavior on opacity { NumberAnimation { duration: theme ? theme.dur : 0 } }
        property string purpose: ""
        function open(p) {
            purpose = p; opacity = 1; pkList.currentIndex = 0; pkList.forceActiveFocus()
            if (p === "ha_outdoor" || p === "ha_indoor") tv.haSensors()
            else tv.devicesRefresh()
        }
        function close() { opacity = 0; list.forceActiveFocus() }
        readonly property var items: purpose === "android"
            ? root.androidApps.map(function (a) { return { title: (a.shown ? "✓  " : "      ") + a.label, sub: a.pkg, id: a.pkg } })
            : purpose === "city"
            ? (root.ha.cities || []).map(function (c) { return { title: c.name, sub: c.where } })
            : [{ title: "— не показывать —", sub: "", id: "" }].concat((root.ha.sensors || []).map(function (x) {
                  return { title: x.name, sub: (x.state !== null && x.state !== undefined ? x.state + " " + x.unit + " · " : "") + x.id, id: x.id } }))
        readonly property string status: root.ha.busy === "sensors" ? "Загружаю датчики…"
            : root.ha.busy === "cities" ? "Ищу город…"
            : purpose === "android" ? (root.androidApps.length ? "OK — показать / убрать плитку · Назад — готово" : "В Android нет установленных приложений")
            : purpose === "city" ? ((root.ha.cities || []).length ? "OK — выбрать" : "Ничего не найдено — Назад, и попробуйте иначе")
            : (root.ha.sensors_error || "Датчики температуры из Home Assistant · OK — выбрать")

        Rectangle {
            anchors { right: parent.right; top: parent.top; bottom: parent.bottom }
            width: 860
            color: theme.panel
            Text { id: pkHeader; x: 64; y: 72; color: theme.text; font.pixelSize: 52; font.weight: Font.Bold
                   text: pickPanel.purpose === "android" ? "Плитки Android" : pickPanel.purpose === "city" ? "Город" : (pickPanel.purpose === "ha_outdoor" ? "Датчик на улице" : "Датчик в доме") }
            Text { id: pkStatus; anchors { left: pkHeader.left; right: parent.right; rightMargin: 48; top: pkHeader.bottom; topMargin: 8 }
                   wrapMode: Text.WordWrap; font.pixelSize: 24; color: theme.sub; text: pickPanel.status }
            ListView {
                id: pkList
                anchors { top: pkStatus.bottom; topMargin: 32; left: parent.left; right: parent.right; bottom: parent.bottom
                          leftMargin: 48; rightMargin: 48; bottomMargin: 48 }
                model: pickPanel.items
                spacing: 10
                clip: true
                onModelChanged: currentIndex = Math.min(Math.max(currentIndex, 0), count - 1)
                delegate: Rectangle {
                    readonly property bool hl: ListView.isCurrentItem
                    width: pkList.width; height: 96; radius: 18
                    color: hl ? theme.hl : "transparent"
                    Text { x: 28; y: 14; width: parent.width - 56; elide: Text.ElideRight; font.pixelSize: 30
                           color: parent.hl ? theme.hlText : theme.text; text: modelData.title }
                    Text { x: 28; y: 56; width: parent.width - 56; elide: Text.ElideRight; font.pixelSize: 20
                           color: parent.hl ? theme.hlSub : theme.sub; text: modelData.sub }
                }
                Keys.onReturnPressed: activate()
                Keys.onEnterPressed: activate()
                Keys.onEscapePressed: pickPanel.close()
                Keys.onBackPressed: pickPanel.close()
                Keys.onMenuPressed: pickPanel.close()
                function activate() {
                    var d = pickPanel.items[currentIndex]
                    if (!d) return
                    if (pickPanel.purpose === "android") { root.toggleAndroidTile(d.id); return }   // список остаётся открытым
                    if (pickPanel.purpose === "city") tv.weatherSetCity(currentIndex)
                    else tv.haSet(pickPanel.purpose, d.id)
                    pickPanel.close()
                }
            }
        }
    }
}
