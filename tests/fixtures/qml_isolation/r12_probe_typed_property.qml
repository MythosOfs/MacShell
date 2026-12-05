import QtQuick
import QtQuick.Controls
Item {
    required property StackView stackView
    function openPage(page) { stackView.push(page) }
}
