import QtQuick
import QtQuick.Controls
Item {
    function openPage(page) { var sv = StackView.view; sv.push(page); }
}
