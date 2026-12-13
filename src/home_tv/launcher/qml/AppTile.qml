import QtQuick
import QtQuick.Effects

// Плитка приложения: градиент, глиф, подпись под плиткой при фокусе.
Item {
    id: root
    property var app: ({})
    property bool focused: false
    property bool moving: false
    property int dur: 200
    property bool parallax: true
    property real tiltX: 0      // -1..1, направление последнего перемещения
    property bool dark: true
    property int radius: 20               // форма плиток (тема)
    property color ring: "#ffffff"        // рамка при перемещении (тема)
    property real k: 1.0      // масштаб плитки (сетка 4 в ряд)
    property bool launching: false  // нажали — приложение запускается (индикатор до выхода на экран)
    property bool showLabel: true   // подпись на плитке (настройка «Подписи плиток»)
    property bool labelBelow: false // подпись под плиткой (значок на плитке — как без подписи)
    property bool logoMode: false   // «логотипы»: родной значок приложения (Flatpak/APK) вместо глифа
    readonly property bool useLogo: logoMode && (app.logo || "") !== ""
    // поле под значок: квадратные значки занимают высоту, широкие (надпись Plex) — ширину
    readonly property real glyphH: Math.round((showLabel ? 96 : 116) * k)
    readonly property real glyphW: Math.round((showLabel ? 210 : 230) * k)
    width: Math.round(300 * k); height: Math.round(180 * k)

    readonly property bool installed: app.installed === true
    readonly property string state_: app.state || "stopped"

    z: focused ? 10 : 0
    scale: focused ? 1.12 : 1.0
    Behavior on scale { NumberAnimation { duration: root.dur; easing.type: Easing.OutCubic } }

    Rectangle {
        id: card
        anchors.fill: parent
        radius: Math.round(root.radius * root.k)
        antialiasing: true
        gradient: Gradient {
            GradientStop { position: 0.0; color: (root.app.colors || ["#333344"])[0] }
            GradientStop { position: 1.0; color: (root.app.colors || ["#333344", "#111118"])[1] }
        }
        opacity: root.installed ? 1.0 : 0.55
        border.width: root.moving ? 4 : 0
        border.color: root.ring
        clip: true
        // Тень при фокусе — слой только у карточки: подпись под плиткой не обрезается
        layer.enabled: root.focused && root.dur > 0
        layer.effect: MultiEffect {
            shadowEnabled: true
            shadowColor: "#000000"
            shadowOpacity: root.dark ? 0.65 : 0.35
            shadowBlur: 0.9
            shadowVerticalOffset: 14
            autoPaddingEnabled: true
        }

        Image {
            id: glyph
            visible: !root.useLogo && status !== Image.Error && source != ""
            source: root.app.icon ? "file://" + root.app.icon : ""
            sourceSize.width: root.glyphW * 2; sourceSize.height: root.glyphH * 2
            width: root.glyphW; height: root.glyphH
            fillMode: Image.PreserveAspectFit
            smooth: true
            asynchronous: true
            cache: true
            anchors.centerIn: parent
            anchors.verticalCenterOffset: root.showLabel ? -14 * root.k : 0
            anchors.horizontalCenterOffset: root.parallax && root.focused ? root.tiltX * 6 : 0
            Behavior on anchors.horizontalCenterOffset { NumberAnimation { duration: root.dur * 1.5; easing.type: Easing.OutCubic } }
        }
        // родной значок приложения (режим «логотипы»): квадратный, по центру
        Image {
            id: logo
            visible: root.useLogo && status !== Image.Error
            source: root.useLogo ? "file://" + root.app.logo : ""
            readonly property real side: Math.round((root.showLabel ? 104 : 124) * root.k)
            sourceSize.width: side * 2; sourceSize.height: side * 2
            width: side; height: side
            fillMode: Image.PreserveAspectFit
            smooth: true; mipmap: true
            asynchronous: true
            anchors.centerIn: parent
            anchors.verticalCenterOffset: root.showLabel ? -14 * root.k : 0
            anchors.horizontalCenterOffset: glyph.anchors.horizontalCenterOffset
        }
        // нет значка (или не загрузился) — буквы названия: «VK», «K»
        Text {
            visible: !glyph.visible && !logo.visible
            text: root.app.letters || (root.app.name || "?").charAt(0)
            color: "white"
            font.pixelSize: Math.round((text.length > 1 ? 64 : 84) * root.k)
            font.weight: Font.Bold
            anchors.centerIn: parent
            anchors.verticalCenterOffset: root.showLabel ? -14 * root.k : 0
            anchors.horizontalCenterOffset: glyph.anchors.horizontalCenterOffset
        }
        Text {
            visible: root.showLabel
            text: root.app.name || ""
            color: "white"
            font.pixelSize: Math.round(26 * root.k)
            font.weight: Font.DemiBold
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: Math.round(16 * root.k)
            anchors.horizontalCenterOffset: glyph.anchors.horizontalCenterOffset * 0.5
        }
        // Запуск: затемнение, крутящееся кольцо поверх значка, значок «дышит»
        Rectangle {
            anchors.fill: parent
            radius: parent.radius
            color: Qt.rgba(0, 0, 0, 0.35)
            visible: root.launching
        }
        Item {
            id: spinner
            visible: root.launching
            width: Math.round(84 * root.k); height: width
            anchors.centerIn: glyph
            Canvas {
                anchors.fill: parent
                onPaint: {
                    var ctx = getContext("2d"); ctx.reset()
                    var r = width / 2 - 4
                    ctx.lineWidth = 6; ctx.lineCap = "round"
                    ctx.strokeStyle = Qt.rgba(1, 1, 1, 0.25)
                    ctx.beginPath(); ctx.arc(width / 2, height / 2, r, 0, 2 * Math.PI); ctx.stroke()
                    ctx.strokeStyle = "white"
                    ctx.beginPath(); ctx.arc(width / 2, height / 2, r, -Math.PI / 2, Math.PI / 3); ctx.stroke()
                }
            }
            RotationAnimator on rotation {
                running: root.launching
                from: 0; to: 360; duration: 900; loops: Animation.Infinite
            }
        }
        SequentialAnimation {
            running: root.launching
            loops: Animation.Infinite
            onStopped: glyph.opacity = 1
            NumberAnimation { target: glyph; property: "opacity"; to: 0.45; duration: 600; easing.type: Easing.InOutSine }
            NumberAnimation { target: glyph; property: "opacity"; to: 1.0; duration: 600; easing.type: Easing.InOutSine }
        }
        // Блик при фокусе (статический, без постоянной анимации)
        Rectangle {
            anchors.fill: parent
            radius: parent.radius
            visible: root.focused
            gradient: Gradient {
                GradientStop { position: 0.0; color: Qt.rgba(1, 1, 1, 0.20) }
                GradientStop { position: 0.45; color: Qt.rgba(1, 1, 1, 0.0) }
            }
        }
        // Индикатор: из приложения идёт звук (зелёную точку «открыто» убрали по просьбе)
        readonly property bool isOpen: root.state_ === "background" || root.state_ === "foreground" || root.state_ === "running"
        // Из приложения идёт звук — значок динамика вместо точки
        Rectangle {
            id: audioBadge
            visible: parent.isOpen && app.audio === true
            width: Math.round(40 * root.k); height: width; radius: width / 2
            color: Qt.rgba(0, 0, 0, 0.45)
            anchors { top: parent.top; right: parent.right; margins: 10 }
            Canvas {
                id: spk
                anchors.fill: parent
                property real wave: 1.0
                onWaveChanged: requestPaint()
                onPaint: {
                    var c = getContext("2d"), w = width, h = height
                    c.reset()
                    c.fillStyle = "#ffffff"; c.strokeStyle = "#ffffff"
                    c.lineWidth = Math.max(2, w * 0.07); c.lineCap = "round"
                    c.beginPath()
                    c.moveTo(w * 0.20, h * 0.40); c.lineTo(w * 0.33, h * 0.40); c.lineTo(w * 0.50, h * 0.25)
                    c.lineTo(w * 0.50, h * 0.75); c.lineTo(w * 0.33, h * 0.60); c.lineTo(w * 0.20, h * 0.60)
                    c.closePath(); c.fill()
                    c.globalAlpha = 0.5 + 0.5 * wave
                    c.beginPath(); c.arc(w * 0.50, h * 0.50, w * 0.17, -0.8, 0.8); c.stroke()
                    c.globalAlpha = wave
                    c.beginPath(); c.arc(w * 0.50, h * 0.50, w * 0.29, -0.8, 0.8); c.stroke()
                }
                SequentialAnimation on wave {
                    running: audioBadge.visible && root.dur > 0
                    loops: Animation.Infinite
                    NumberAnimation { to: 0.25; duration: 700; easing.type: Easing.InOutSine }
                    NumberAnimation { to: 1.0; duration: 700; easing.type: Easing.InOutSine }
                }
            }
        }
        Rectangle {
            visible: !root.installed
            anchors { top: parent.top; left: parent.left; margins: 12 }
            radius: 8; color: Qt.rgba(0, 0, 0, 0.45)
            width: badge.implicitWidth + 16; height: badge.implicitHeight + 8
            Text { id: badge; anchors.centerIn: parent; text: "не установлено"; color: "#e5e5e5"; font.pixelSize: 16 }
        }
    }

    // Подпись под плиткой (режим «Под плиткой»)
    Text {
        visible: root.labelBelow
        text: root.app.name || ""
        color: root.dark ? "white" : "#111111"
        opacity: root.focused ? 1.0 : 0.75
        font.pixelSize: Math.round(24 * root.k)
        font.weight: root.focused ? Font.DemiBold : Font.Normal
        elide: Text.ElideRight
        horizontalAlignment: Text.AlignHCenter
        width: parent.width
        anchors.top: card.bottom
        anchors.topMargin: Math.round(10 * root.k)
    }
}
