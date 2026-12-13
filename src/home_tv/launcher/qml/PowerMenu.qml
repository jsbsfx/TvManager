import QtQuick

// Меню питания: опасные действия требуют повторного OK.
FocusScope {
    id: root
    property var theme
    property string armed: ""
    signal closed()
    visible: opacity > 0
    opacity: 0
    Behavior on opacity { NumberAnimation { duration: theme ? theme.dur : 0 } }

    function open() { armed = ""; opacity = 1; row.currentIndex = 0; row.forceActiveFocus() }
    function close() { opacity = 0; armed = ""; closed() }

    readonly property var items: [
        { action: "suspend", title: "Сон", glyph: "moon" },
        { action: "reboot", title: "Перезагрузка", glyph: "restart" },
        { action: "poweroff", title: "Выключение", glyph: "power" },
        { action: "cancel", title: "Отмена", glyph: "close" }
    ]

    Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.9) }  // фон почти не виден — меню читается

    Column {
        anchors.centerIn: parent
        spacing: 48
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: root.armed ? "Нажмите OK ещё раз для подтверждения" : "Питание"
            color: "white"; font.pixelSize: 48; font.weight: Font.Bold
        }
        ListView {
            id: row
            orientation: ListView.Horizontal
            width: 4 * 240 + 3 * 40; height: 260
            spacing: 40
            interactive: false
            model: root.items
            delegate: Column {
                readonly property bool hl: ListView.isCurrentItem
                spacing: 18
                width: 240
                Rectangle {
                    width: 200; height: 200; radius: 100
                    anchors.horizontalCenter: parent.horizontalCenter
                    color: parent.hl ? (root.armed === modelData.action ? "#dc2626" : theme.hl) : Qt.rgba(1, 1, 1, 0.12)
                    scale: parent.hl ? 1.1 : 1.0
                    Behavior on scale { NumberAnimation { duration: theme.dur } }
                    GlyphIcon { anchors.centerIn: parent; kind: modelData.glyph; size: 96
                                color: parent.parent.hl && root.armed !== modelData.action ? theme.hlText : "white" }
                }
                Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.title
                       color: "white"; font.pixelSize: 30 }
            }
            Keys.onLeftPressed: { root.armed = ""; decrementCurrentIndex() }
            Keys.onRightPressed: { root.armed = ""; incrementCurrentIndex() }
            Keys.onEscapePressed: root.close()
            Keys.onBackPressed: root.close()
            Keys.onReturnPressed: activate()
            Keys.onEnterPressed: activate()
            function activate() {
                var a = root.items[currentIndex].action
                if (a === "cancel") { root.close(); return }
                if (a === "suspend") { tv.power(a, true); root.close(); return }
                if (root.armed === a) { tv.power(a, true); root.close() }
                else root.armed = a
            }
        }
    }
}
