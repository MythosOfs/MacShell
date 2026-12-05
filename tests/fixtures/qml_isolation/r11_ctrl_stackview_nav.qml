import QtQuick
import QtQuick.Controls
Item {
    Component { id: pageOne; Item {} }
    Component { id: pageTwo; Item {} }
    StackView { id: stack; anchors.fill: parent; initialItem: pageOne }
    function next() { stack.push(pageTwo); }
    function back() { stack.pop(); }
    function home() { stack.clear(); }
    property bool canGoBack: stack.depth > 1
    property var page: stack.currentItem
    Keys.onEscapePressed: if (stack.depth > 1) stack.pop()
    function goTo(which) { stack.push(which === 2 ? pageTwo : pageOne); }
    function replaceTop() { stack.replace(pageTwo); }
    function nextAnimated() { stack.push(pageTwo, {}, StackView.Immediate); }
}
