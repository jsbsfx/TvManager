import QtQuick

// Заставка лаунчера: часы, дата, погода. Блок медленно переезжает по экрану (защита OLED от
// выгорания). Включает менеджер (нет ввода N минут, на экране лаунчер, ничего не играет);
// любая кнопка убирает заставку и ничего больше не делает.
FocusScope {
    id: root
    property var theme
    signal dismissed()
    visible: opacity > 0
    opacity: 0
    Behavior on opacity { NumberAnimation { duration: 600 } }

    function show() { opacity = 1; forceActiveFocus(); jump() }
    function hide() { if (opacity > 0) { opacity = 0; dismissed() } }

    readonly property var w: tv.weather || {}
    function fmt(v) {
        if (v === undefined || v === null) return ""
        var r = Math.round(v * 10) / 10
        return (r < 0 ? "−" : "") + Math.abs(r).toFixed(1).replace(".", ",") + "°"
    }
    property date now: new Date()
    Timer { interval: 1000; repeat: true; running: root.visible; onTriggered: root.now = new Date() }

    function jump() {
        block.x = Math.random() * Math.max(0, width - block.width)
        block.y = Math.random() * Math.max(0, height - block.height)
    }
    Timer { interval: 20000; repeat: true; running: root.visible; onTriggered: root.jump() }

    Keys.onPressed: function (e) { e.accepted = true; root.hide() }

    Rectangle { anchors.fill: parent; color: "black" }

    Column {
        id: block
        spacing: 8
        Behavior on x { NumberAnimation { duration: 4000; easing.type: Easing.InOutSine } }
        Behavior on y { NumberAnimation { duration: 4000; easing.type: Easing.InOutSine } }
        Text {
            text: Qt.formatTime(root.now, "HH:mm")
            color: "#e5e5e5"; font.pixelSize: 200; font.weight: Font.Light
        }
        Text {
            text: root.now.toLocaleDateString(Qt.locale("ru_RU"), "dddd, d MMMM")
            color: "#9a9aa2"; font.pixelSize: 44
        }
        Row {
            spacing: 18
            visible: root.w.available === true
            Text { text: root.w.icon || ""; font.pixelSize: 48; anchors.verticalCenter: parent.verticalCenter }
            Text { text: root.fmt(root.w.outdoor); color: "#cfcfd4"; font.pixelSize: 48; anchors.verticalCenter: parent.verticalCenter }
            Text {
                visible: root.w.indoor !== undefined && root.w.indoor !== null
                text: "⌂ " + root.fmt(root.w.indoor)
                color: "#9a9aa2"; font.pixelSize: 40; anchors.verticalCenter: parent.verticalCenter
            }
            Text { text: root.w.condition || ""; color: "#9a9aa2"; font.pixelSize: 34; anchors.verticalCenter: parent.verticalCenter }
        }
    }
}
