import QtQuick
import Quickshell

Scope {
    property var barCtx: null
    function openUpdateLink() { Quickshell.execDetached(["xdg-open", barCtx.updateUrl]); }
}
