import QtQuick
import QtQuick.Window
import QtQuick.Shapes

Window {
    id: win
    title: "Home TV"
    width: 1920; height: 1080
    visible: true
    visibility: screenshotMode ? Window.Windowed : Window.FullScreen
    flags: Qt.FramelessWindowHint
    color: theme.bg

    // ---------- тема ----------
    QtObject {
        id: theme
        readonly property bool dark: (tv.ui.theme || "dark") !== "light"
        readonly property color bg: dark ? "#0b0b10" : "#eceef3"
        readonly property color text: dark ? "#f5f5f7" : "#1d1d1f"
        readonly property color sub: dark ? "#a1a1aa" : "#52525b"
        readonly property color panel: dark ? Qt.rgba(0.11, 0.11, 0.14, 0.92) : Qt.rgba(1, 1, 1, 0.94)
        readonly property color chip: dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.07)
        readonly property color accent: "#ffffff"
        readonly property int dur: tv.ui.animations === "off" ? 0 : (tv.ui.animations === "reduced" ? 90 : 200)
    }

    readonly property var apps: tv.apps
    // ---------- отклик на запуск: индикатор на плитке, пока приложение не вышло на экран ----------
    property string launchingId: ""
    property bool inputReady: false
    Timer { interval: 1500; running: true; onTriggered: win.inputReady = true }
    Timer { id: launchTimer; interval: 90000; onTriggered: win.launchingId = "" }
    Connections {
        target: tv
        function onAppsChanged() {
            if (win.launchingId === "") return
            for (var i = 0; i < tv.apps.length; i++) {
                var a = tv.apps[i]
                if (a.id === win.launchingId && ["foreground", "failed", "background"].indexOf(a.state) >= 0) {
                    win.launchingId = ""; launchTimer.stop()
                }
            }
        }
    }
    readonly property var current: apps.length > 0 && grid.currentIndex >= 0 && grid.currentIndex < apps.length ? apps[grid.currentIndex] : ({})
    property string zone: "grid"       // grid | top | settings | power
    property int topIndex: 0           // 0 — настройки, 1 — питание
    property string movingId: ""
    property real tilt: 0
    // Прокрутка страницы: на экране помещаются 2 ряда под Top Shelf; ниже — сдвигаем всё вверх.
    // сетка плиток: 5 в ряд (по умолчанию) или 4 крупнее — выбор в настройках
    readonly property int cols: tv.ui.columns === 4 ? 4 : 5
    readonly property real tileK: cols === 4 ? 1.33 : 1.0
    readonly property int gridTop: cols === 4 ? 430 : 500
    readonly property int currentRow: Math.floor(Math.max(0, grid.currentIndex) / grid.columns)
    // низ выбранного ряда на экране (плитка в фокусе увеличена на 12 %, плюс подпись под плиткой)
    readonly property bool labelsBelow: tv.ui.tile_labels === "below"
    readonly property real rowBottom: gridTop + currentRow * grid.cellHeight + 30
                                      + 180 * tileK * 1.06 + (labelsBelow ? 50 * tileK : 0)
    // Ряд ниже второго — сдвиг по рядам; если выбранный ряд всё равно упирается в низ экрана — ещё выше
    readonly property real pageShift: {
        var base = Math.max(0, currentRow - 1) * grid.cellHeight
        return currentRow > 0 ? Math.max(base, rowBottom - (height - 36)) : base
    }

    function focusZone(z) {
        zone = z
        if (z === "grid") grid.forceActiveFocus()
        else if (z === "top") topBar.forceActiveFocus()
        else if (z === "settings") settings.open()
        else if (z === "power") power.open()
    }

    Connections {
        target: tv
        // «Меню» перехватывает Openbox (в приложениях оно переключает окна) — в лаунчере приходит сюда
        function onMenuKey() {
            if (settings.opacity > 0) settings.close()
            else if (zone === "grid" || zone === "top") focusZone("settings")
        }
        function onShowLauncher() { win.raise(); win.requestActivate(); if (zone === "grid") grid.forceActiveFocus() }
        function onToast(msg) { toast.show(msg) }
        function onToastHide() { if (osd.mode === "toast") osd.visible = false }
    }

    // ---------- фон: мягкие статические градиенты в цветах выбранного приложения ----------
    Item {
        anchors.fill: parent
        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                GradientStop { position: 0.0; color: Qt.tint(theme.bg, Qt.rgba(0, 0, 0, 0)) }
                GradientStop { position: 1.0; color: theme.dark ? "#050507" : "#dfe2ea" }
            }
        }
        Shape {
            id: glow
            property color tint: (current.colors || ["#333344"])[0]
            Behavior on tint { ColorAnimation { duration: theme.dur * 3 } }
            anchors.fill: parent
            opacity: theme.dark ? 0.75 : 0.45
            visible: tv.ui.background !== "plain"
            preferredRendererType: Shape.CurveRenderer
            ShapePath {
                strokeWidth: -1
                fillGradient: RadialGradient {
                    centerX: 520; centerY: 120; centerRadius: 1250
                    focalX: 520; focalY: 120
                    GradientStop { position: 0.0; color: glow.tint }
                    GradientStop { position: 0.45; color: Qt.rgba(glow.tint.r, glow.tint.g, glow.tint.b, 0.35) }
                    GradientStop { position: 1.0; color: "transparent" }
                }
                startX: 0; startY: 0
                PathLine { x: 1920; y: 0 }
                PathLine { x: 1920; y: 1080 }
                PathLine { x: 0; y: 1080 }
                PathLine { x: 0; y: 0 }
            }
        }
        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                GradientStop { position: 0.0; color: Qt.rgba(theme.bg.r, theme.bg.g, theme.bg.b, 0.25) }
                GradientStop { position: 0.55; color: Qt.rgba(theme.bg.r, theme.bg.g, theme.bg.b, 0.92) }
                GradientStop { position: 1.0; color: theme.bg }
            }
        }
    }

    // ---------- Top Shelf ----------
    Item {
        id: shelf
        x: 96; y: 64 - pageShift
        opacity: pageShift > 0 ? 0.0 : 1.0
        Behavior on y { NumberAnimation { duration: theme.dur * 1.6; easing.type: Easing.OutCubic } }
        Behavior on opacity { NumberAnimation { duration: theme.dur } }
        width: parent.width - 192; height: win.gridTop - 80

        Column {
            id: shelfColumn
            anchors.left: parent.left
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 40
            spacing: 12
            Text {
                text: current.name || "Home TV"
                color: theme.text
                font.pixelSize: 84; font.weight: Font.Bold
            }
            Row {
                spacing: 14
                Rectangle {
                    visible: current.state === "failed" && (current.error || "") !== ""
                    radius: 10; color: "#7f1d1d"
                    width: hint3.implicitWidth + 28; height: 44
                    Text { id: hint3; anchors.centerIn: parent; color: "white"; font.pixelSize: 22; text: current.error || "" }
                }
            }
        }
        // «Запускается…» — вне колонки, чтобы название не сдвигалось
        Text {
            id: launchingText
            anchors.left: shelfColumn.left
            anchors.top: shelfColumn.bottom
            anchors.topMargin: -6
            visible: win.launchingId !== "" && win.launchingId === current.id
            text: "Запускается…"
            color: theme.sub
            font.pixelSize: 30
            SequentialAnimation on opacity {
                running: launchingText.visible; loops: Animation.Infinite
                NumberAnimation { to: 0.35; duration: 700; easing.type: Easing.InOutSine }
                NumberAnimation { to: 1.0; duration: 700; easing.type: Easing.InOutSine }
            }
        }
    }

    // ---------- погода: слева вверху (часы — справа) ----------
    Row {
        id: weatherRow
        readonly property var w: tv.weather || {}
        function fmt(v) {
            if (v === undefined || v === null) return ""
            var r = Math.round(v * 10) / 10
            return (r < 0 ? "\u2212" : "") + Math.abs(r).toFixed(1).replace(".", ",") + "°"
        }
        spacing: 14
        x: 96; y: topBar.y + (topBar.height - height) / 2
        opacity: topBar.opacity; visible: w.available === true && topBar.visible
        Text { text: weatherRow.w.icon || ""; font.pixelSize: 38; anchors.verticalCenter: parent.verticalCenter }
        Column {
            anchors.verticalCenter: parent.verticalCenter
            Text { text: weatherRow.fmt(weatherRow.w.outdoor); color: theme.text; font.pixelSize: 36; font.weight: Font.Medium }
            Text { text: weatherRow.w.condition || ""; color: theme.sub; font.pixelSize: 18 }
        }
        Rectangle { width: 2; height: 44; radius: 1; color: theme.chip; anchors.verticalCenter: parent.verticalCenter
                    visible: weatherRow.w.indoor !== undefined && weatherRow.w.indoor !== null }
        Column {
            visible: weatherRow.w.indoor !== undefined && weatherRow.w.indoor !== null
            anchors.verticalCenter: parent.verticalCenter
            Text { text: "\u2302 " + weatherRow.fmt(weatherRow.w.indoor); color: theme.text; font.pixelSize: 36; font.weight: Font.Medium }
            Text { text: weatherRow.w.indoor_label || ""; color: theme.sub; font.pixelSize: 18 }
        }
    }
    // ---------- верхняя панель: часы, сеть, настройки, питание ----------
    FocusScope {
        id: topBar
        anchors { top: parent.top; right: parent.right; topMargin: 48; rightMargin: 96 }
        width: topRow.width; height: topRow.height
        Keys.onLeftPressed: topIndex = Math.max(0, topIndex - 1)
        Keys.onRightPressed: topIndex = Math.min(1, topIndex + 1)
        Keys.onDownPressed: focusZone("grid")
        Keys.onEscapePressed: focusZone("grid")
        Keys.onBackPressed: focusZone("grid")
        Keys.onReturnPressed: focusZone(topIndex === 0 ? "settings" : "power")
        Keys.onEnterPressed: focusZone(topIndex === 0 ? "settings" : "power")

        Row {
            id: topRow
            spacing: 20
            Rectangle {
                width: 14; height: 14; radius: 7
                anchors.verticalCenter: parent.verticalCenter
                color: !tv.connected ? "#f59e0b" : ((tv.status.network || {}).online ? "#4ade80" : "#ef4444")
            }
            Text {
                id: clock
                visible: tv.ui.show_clock !== false
                anchors.verticalCenter: parent.verticalCenter
                color: theme.text; font.pixelSize: 36; font.weight: Font.Medium
                text: Qt.formatTime(new Date(), "HH:mm")
                Timer { interval: 10000; running: true; repeat: true; triggeredOnStart: true
                        onTriggered: clock.text = Qt.formatTime(new Date(), "HH:mm") }
            }
            Repeater {
                model: [ { kind: "gear", label: "Настройки" }, { kind: "power", label: "Питание" } ]
                Rectangle {
                    id: topBtn
                    readonly property bool hl: zone === "top" && topIndex === index
                    width: 64; height: 64; radius: 32
                    color: hl ? theme.accent : theme.chip
                    scale: hl ? 1.12 : 1.0
                    Behavior on scale { NumberAnimation { duration: theme.dur } }
                    GlyphIcon {
                        anchors.centerIn: parent
                        kind: modelData.kind
                        size: 32
                        color: topBtn.hl ? "#111" : theme.text
                    }
                }
            }
        }
    }

    // ---------- сетка приложений ----------
    GridView {
        id: grid
        focus: true
        x: 96 - 22
        y: win.gridTop - pageShift
        Behavior on y { NumberAnimation { duration: theme.dur * 1.6; easing.type: Easing.OutCubic } }
        width: parent.width - 192 + 44
        height: Math.ceil(count / columns) * cellHeight + 60
        cellWidth: win.cols === 4 ? Math.floor(width / 4) : 344
        cellHeight: Math.round(82 + (180 + (win.labelsBelow ? 40 : 0)) * win.tileK)
        model: apps
        clip: false
        interactive: false
        keyNavigationEnabled: false
        highlightFollowsCurrentItem: false
        readonly property int columns: Math.max(1, Math.floor(width / cellWidth))

        delegate: Item {
            width: grid.cellWidth; height: grid.cellHeight
            AppTile {
                id: tile
                app: modelData
                k: win.tileK
                showLabel: tv.ui.tile_labels === true || tv.ui.tile_labels === undefined
                labelBelow: tv.ui.tile_labels === "below"
                launching: win.launchingId === modelData.id || modelData.state === "starting"
                x: 22; y: 30
                focused: zone === "grid" && index === grid.currentIndex
                moving: movingId === modelData.id
                dur: theme.dur
                parallax: tv.ui.parallax !== false && theme.dur > 0
                tiltX: win.tilt
                dark: theme.dark
            }
        }

        function moveBy(delta) {
            var target = currentIndex + delta
            if (target < 0 || target >= count) return false
            if (movingId !== "") {
                var ids = apps.map(function (a) { return a.id })
                var tmp = ids[currentIndex]; ids[currentIndex] = ids[target]; ids[target] = tmp
                tv.setUi("order", ids)
            }
            currentIndex = target
            selectedId = movingId !== "" ? movingId : (apps[target] ? apps[target].id : "")
            return true
        }

        // Список приложений приходит заново при каждой смене состояния (запуск, фон);
        // GridView при новой модели сбрасывает выделение на первую плитку — возвращаем его по id.
        property string selectedId: ""
        onModelChanged: Qt.callLater(restoreSelection)
        function restoreSelection() {
            if (selectedId === "") return
            for (var i = 0; i < apps.length; i++)
                if (apps[i].id === selectedId) { currentIndex = i; return }
        }

        Keys.onLeftPressed: { tilt = -1; moveBy(-1) }
        Keys.onRightPressed: { tilt = 1; moveBy(1) }
        Keys.onUpPressed: { tilt = 0; if (currentIndex < columns) { if (movingId === "") focusZone("top") } else moveBy(-columns) }
        Keys.onDownPressed: { tilt = 0; if (currentIndex + columns < count) moveBy(columns); else if (Math.floor(currentIndex / columns) < Math.floor((count - 1) / columns)) moveBy(count - 1 - currentIndex) }
        Keys.onReturnPressed: activate()
        Keys.onEnterPressed: activate()
        Keys.onSpacePressed: activate()
        Keys.onMenuPressed: focusZone("settings")
        Keys.onEscapePressed: movingId = ""
        Keys.onBackPressed: movingId = ""
        function activate() {
            // сразу после (пере)запуска лаунчера (смена разрешения) OK пульта может прийти
            // повтором уже нажатой клавиши — не запускаем приложение случайно
            if (!win.inputReady || resConfirm.visible || ((tv.status.display || {}).pending_s || 0) > 0) return
            if (movingId !== "") { movingId = ""; return }
            var app = apps[currentIndex]
            if (!app) return
            if (app.installed === false) { toast.show(app.name + ": приложение не установлено"); return }
            if (["foreground", "background", "running"].indexOf(app.state) < 0) {
                win.launchingId = app.id; launchTimer.restart()
            }
            tv.launch(app.id)
        }
        Component.onCompleted: forceActiveFocus()
    }

    Settings {
        id: settings
        anchors.fill: parent
        theme: theme
        onClosed: focusZone("grid")
        onReorderRequested: { movingId = current.id || ""; focusZone("grid") }
    }

    // ---------- подтверждение нового разрешения: без ответа менеджер сам вернёт прежнее ----------
    FocusScope {
        id: resConfirm
        readonly property var d: tv.status.display || {}
        property int secs: 0
        anchors.fill: parent
        visible: secs > 0
        z: 50
        onVisibleChanged: if (visible) forceActiveFocus(); else focusZone("grid")
        onActiveFocusChanged: if (visible && !activeFocus) Qt.callLater(forceActiveFocus)
        Connections {
            target: tv
            function onStatusChanged() {
                var p = (tv.status.display || {}).pending_s || 0
                if (p > 0 && (resConfirm.secs === 0 || p < resConfirm.secs)) { resConfirm.secs = p; resTick.restart() }
                if (p === 0) resConfirm.secs = 0
            }
        }
        Timer { id: resTick; interval: 1000; repeat: true; onTriggered: if (resConfirm.secs > 0) resConfirm.secs-- ; else stop() }
        Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.6) }
        Rectangle {
            anchors.centerIn: parent; width: 1000; height: 360; radius: 32; color: theme.panel
            Column {
                anchors.centerIn: parent; spacing: 24
                Text { anchors.horizontalCenter: parent.horizontalCenter; color: theme.text; font.pixelSize: 48; font.weight: Font.Bold
                       text: "Оставить " + ({ "720p": "720p", "1080p": "1080p", "1440p": "1440p", "2160p": "4K" }[resConfirm.d.resolution] || resConfirm.d.resolution) + "?" }
                Text { anchors.horizontalCenter: parent.horizontalCenter; color: theme.sub; font.pixelSize: 30
                       text: "OK — оставить · Назад — вернуть прежнее" }
                Text { anchors.horizontalCenter: parent.horizontalCenter; color: theme.sub; font.pixelSize: 30
                       text: "Без ответа вернётся само через " + resConfirm.secs + " с" }
            }
        }
        // Сочетания окна срабатывают раньше обычной обработки клавиш: OK не уйдёт в сетку плиток
        // (иначе после перезапуска лаунчера OK запускал выбранное приложение)
        function keep() { tv.confirmResolution(); secs = 0 }
        function revert() { if (d.previous) tv.setResolution(d.previous); secs = 0 }
        Shortcut { sequences: ["Return", "Enter", "Space"]; enabled: resConfirm.visible; context: Qt.WindowShortcut; onActivated: resConfirm.keep() }
        Shortcut { sequences: ["Escape", "Back", "Backspace"]; enabled: resConfirm.visible; context: Qt.WindowShortcut; onActivated: resConfirm.revert() }
        Keys.onPressed: (e) => { e.accepted = true }  // стрелки и прочее — не дальше диалога
    }

    PowerMenu {
        id: power
        anchors.fill: parent
        theme: theme
        onClosed: focusZone(zone === "power" ? "top" : zone)
    }

    // ---------- OSD поверх любых приложений ----------
    // Отдельное override-redirect окно (Qt.ToolTip): видно поверх полноэкранного видео,
    // не забирает фокус у приложения. Без композитора прозрачности нет — панель непрозрачная.
    QtObject {
        id: toast
        function show(msg) { osd.mode = "toast"; osd.message = msg; osd.flash(4000) }
    }
    Window {
        id: osd
        property string mode: "volume"     // volume | toast
        property string message: ""
        readonly property var a: tv.status.audio || {}
        function flash(ms) { hideTimer.interval = ms; visible = true; raise(); hideTimer.restart() }
        flags: Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        // громкость — вертикальная шкала справа, уведомления — внизу по центру
        width: mode === "volume" ? 110 : Math.min(1600, toastText.implicitWidth + 80)
        height: mode === "volume" ? 460 : 96
        x: mode === "volume" ? Screen.width - width - 64 : (Screen.width - width) / 2
        y: mode === "volume" ? (Screen.height - height) / 2 : Screen.height - height - 72
        color: theme.dark ? "#1c1c22" : "#f4f4f7"
        visible: false
        Timer { id: hideTimer; interval: 2000; onTriggered: osd.visible = false }

        Column {
            visible: osd.mode === "volume"
            anchors.centerIn: parent
            spacing: 18
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: osd.a.muted ? "\u2014" : (osd.a.volume || 0)
                color: theme.text; font.pixelSize: 30; font.weight: Font.Medium
            }
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                width: 16; height: 300; radius: 8
                color: theme.chip
                Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width; radius: 8
                    height: parent.height * Math.min(1, (osd.a.volume || 0) / 100)
                    color: osd.a.muted ? "#71717a" : theme.text
                    Behavior on height { NumberAnimation { duration: 80 } }
                }
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: osd.a.muted ? "\u{1F507}" : ((osd.a.volume || 0) > 50 ? "\u{1F50A}" : "\u{1F509}")
                font.pixelSize: 34
            }
        }
        Text {
            id: toastText
            visible: osd.mode === "toast"
            anchors.centerIn: parent
            text: osd.message
            color: theme.text; font.pixelSize: 28
        }
        Connections {
            target: tv
            function onAudioEvent() { if (osd.a.available) { osd.mode = "volume"; osd.flash(2000) } }
        }
    }

    // ---------- код сопряжения веб-пульта (поверх любых приложений, фокус не забирает) ----------
    Window {
        id: pairWin
        property var d: ({})
        property int left: 0
        flags: Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        width: 1120; height: 560
        x: (Screen.width - width) / 2; y: (Screen.height - height) / 2
        color: theme.dark ? "#1c1c22" : "#f4f4f7"
        visible: false
        Timer { id: pairTick; interval: 1000; repeat: true
                onTriggered: { pairWin.left -= 1; if (pairWin.left <= 0) { stop(); pairWin.visible = false } } }
        Rectangle {   // QR: тёмные модули на белом с полями
            id: qrBox
            x: 48; anchors.verticalCenter: parent.verticalCenter
            width: 464; height: 464; radius: 18; color: "white"
            Canvas {
                id: qrCanvas
                anchors.centerIn: parent
                width: 400; height: 400
                onPaint: {
                    var ctx = getContext("2d"); ctx.reset()
                    ctx.fillStyle = "white"; ctx.fillRect(0, 0, width, height)
                    var rows = pairWin.d.qr || []; var n = rows.length; if (!n) return
                    var m = Math.floor(width / n), off = Math.floor((width - m * n) / 2)
                    ctx.fillStyle = "black"
                    for (var r = 0; r < n; r++)
                        for (var c = 0; c < rows[r].length; c++)
                            if (rows[r][c] === "1") ctx.fillRect(off + c * m, off + r * m, m, m)
                }
            }
        }
        Column {
            anchors { left: qrBox.right; leftMargin: 56; right: parent.right; rightMargin: 48; verticalCenter: parent.verticalCenter }
            spacing: 18
            Text { text: "Веб-пульт"; color: theme.text; font.pixelSize: 48; font.weight: Font.Bold }
            Text { width: parent.width; wrapMode: Text.WordWrap; color: theme.sub; font.pixelSize: 26
                   text: "Наведите камеру iPhone на QR-код или откройте адрес в Safari и введите код:" }
            Text { text: pairWin.d.url || ""; color: theme.text; font.pixelSize: 28 }
            Text { text: (pairWin.d.pin || "").replace(/(\d{3})(\d{3})/, "$1 $2"); color: theme.text
                   font.pixelSize: 110; font.weight: Font.Bold; font.letterSpacing: 10 }
            Text { text: "Код действует ещё " + pairWin.left + " с"; color: theme.sub; font.pixelSize: 24 }
        }
        Connections {
            target: tv
            function onPairingShow(data) {
                pairWin.d = data; pairWin.left = data.ttl || 120
                pairWin.visible = true; pairWin.raise(); qrCanvas.requestPaint(); pairTick.restart()
            }
            function onPairingHide() { pairTick.stop(); pairWin.visible = false }
        }
    }
}
