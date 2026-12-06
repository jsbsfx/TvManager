import QtQuick
import QtQuick.Shapes

// Векторные иконки шапки (шестерёнка, питание), построенные от геометрического центра:
// символы шрифта ⚙/⏻ имеют неровные отступы и визуально съезжают внутри круга.
Item {
    id: root
    property string kind: "gear"     // "gear" | "power"
    property color color: "white"
    property real size: 34
    width: size; height: size

    // ---------- шестерёнка: кольцо + 8 зубцов (центр прозрачный) ----------
    Item {
        anchors.fill: parent
        visible: root.kind === "gear"
        Repeater {
            model: 8
            Item {
                anchors.fill: parent
                rotation: index * 45
                Rectangle {
                    width: root.size * 0.2; height: root.size * 0.24
                    radius: width * 0.3
                    x: (root.size - width) / 2; y: 0
                    color: root.color
                    antialiasing: true
                }
            }
        }
        Rectangle {
            width: root.size * 0.72; height: width; radius: width / 2
            anchors.centerIn: parent
            color: "transparent"
            border.color: root.color; border.width: root.size * 0.15
            antialiasing: true
        }
    }

    // ---------- питание: дуга с разрывом сверху + вертикальная черта ----------
    Shape {
        anchors.fill: parent
        visible: root.kind === "power"
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: root.color; strokeWidth: root.size * 0.11
            fillColor: "transparent"; capStyle: ShapePath.RoundCap
            PathAngleArc {
                centerX: root.size / 2; centerY: root.size / 2 + root.size * 0.04
                radiusX: root.size * 0.4; radiusY: root.size * 0.4
                startAngle: -55; sweepAngle: 290
            }
        }
        ShapePath {
            strokeColor: root.color; strokeWidth: root.size * 0.11
            fillColor: "transparent"; capStyle: ShapePath.RoundCap
            startX: root.size / 2; startY: root.size * 0.06
            PathLine { x: root.size / 2; y: root.size * 0.5 }
        }
    }
}
