import QtQuick
import QtQuick.Shapes

// Векторные иконки шапки и меню питания (шестерёнка, питание, сон, перезагрузка, отмена), построенные от геометрического центра:
// символы шрифта ⚙/⏻ имеют неровные отступы и визуально съезжают внутри круга.
Item {
    id: root
    property string kind: "gear"     // "gear" | "power" | "moon" | "restart" | "close"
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

    readonly property real sw: size * 0.11      // толщина линий

    // ---------- сон: полумесяц (круг минус смещённый круг), рогами вправо ----------
    // точки пересечения окружностей считаются, чтобы фигура была точной при любом размере
    readonly property real mR: size * 0.42                  // внешний круг, центр (cx, cy)
    readonly property real mr: size * 0.34                  // вырезающий круг
    readonly property real mdx: size * 0.26; readonly property real mdy: -size * 0.14  // его смещение
    readonly property var mPts: {
        var d = Math.sqrt(mdx * mdx + mdy * mdy)
        var a = (mR * mR - mr * mr + d * d) / (2 * d), h = Math.sqrt(Math.max(0, mR * mR - a * a))
        var ux = mdx / d, uy = mdy / d, cx = size * 0.54, cy = size / 2  // чуть правее: «масса» полумесяца слева
        return [cx + a * ux - h * uy, cy + a * uy + h * ux, cx + a * ux + h * uy, cy + a * uy - h * ux]
    }
    Shape {
        anchors.fill: parent
        visible: root.kind === "moon"
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: "transparent"; fillColor: root.color
            startX: root.mPts[0]; startY: root.mPts[1]
            PathArc { x: root.mPts[2]; y: root.mPts[3]; radiusX: root.mR; radiusY: root.mR
                      useLargeArc: true; direction: PathArc.Clockwise }
            PathArc { x: root.mPts[0]; y: root.mPts[1]; radiusX: root.mr; radiusY: root.mr
                      useLargeArc: false; direction: PathArc.Counterclockwise }
        }
    }

    // ---------- перезагрузка: дуга по часовой с разрывом сверху и стрелкой на конце ----------
    readonly property real rR: size * 0.36
    readonly property real rEnd: 240 * Math.PI / 180      // конец дуги (-60° + 300°)
    readonly property real rEx: size / 2 + rR * Math.cos(rEnd)
    readonly property real rEy: size / 2 + rR * Math.sin(rEnd)
    readonly property real rTx: -Math.sin(rEnd); readonly property real rTy: Math.cos(rEnd)  // касательная
    readonly property real rNx: Math.cos(rEnd); readonly property real rNy: Math.sin(rEnd)   // нормаль
    readonly property real rH: size * 0.26
    Shape {
        anchors.fill: parent
        visible: root.kind === "restart"
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: root.color; strokeWidth: root.sw
            fillColor: "transparent"; capStyle: ShapePath.FlatCap
            PathAngleArc {
                centerX: root.size / 2; centerY: root.size / 2
                radiusX: root.rR; radiusY: root.rR
                startAngle: -60; sweepAngle: 290
            }
        }
        ShapePath {
            strokeColor: "transparent"; fillColor: root.color
            startX: root.rEx + root.rTx * root.rH * 0.55; startY: root.rEy + root.rTy * root.rH * 0.55
            PathLine { x: root.rEx - root.rTx * root.rH * 0.35 + root.rNx * root.rH * 0.5
                       y: root.rEy - root.rTy * root.rH * 0.35 + root.rNy * root.rH * 0.5 }
            PathLine { x: root.rEx - root.rTx * root.rH * 0.35 - root.rNx * root.rH * 0.5
                       y: root.rEy - root.rTy * root.rH * 0.35 - root.rNy * root.rH * 0.5 }
        }
    }

    // ---------- отмена: крест ----------
    Shape {
        anchors.fill: parent
        visible: root.kind === "close"
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: root.color; strokeWidth: root.sw
            fillColor: "transparent"; capStyle: ShapePath.RoundCap
            startX: root.size * 0.24; startY: root.size * 0.24
            PathLine { x: root.size * 0.76; y: root.size * 0.76 }
            PathMove { x: root.size * 0.76; y: root.size * 0.24 }
            PathLine { x: root.size * 0.24; y: root.size * 0.76 }
        }
    }
}
