//@ pragma Env QSG_NO_DEPTH_BUFFER=1
//@ pragma Env QSG_NO_STENCIL_BUFFER=1
//@ pragma Env QSG_ATLAS_WIDTH=1024
//@ pragma Env QSG_ATLAS_HEIGHT=512
// Entry point only: the shell itself is ShellMain.qml ("shell.qml" in older comments means that file).
// Quickshell loads this file as qs:@/qs/shell.qml, and everything it references inherits that scheme. Qt keeps compiled
// QML on disk only for file: URLs, so the whole shell was recompiled at every start (config loaded: 440 -> 159 ms).
// Only the first load goes that way. A reload names ShellMain statically: Quickshell then rejects a broken file before it takes
// the running shell down, and the old shell stays. The preprocessor's JS engine lives as long as the process, so it counts.
// The pragmas have to stay here: Quickshell reads them from the root file only.
import QtQuick
import "shared/FileUrl.js" as FileUrl
import Quickshell

ShellRoot {
//@ if (this.macShellLoads = (this.macShellLoads || 0) + 1) === 1
    Loader {
        id: main
        source: FileUrl.fromPath(Quickshell.shellPath("")) + "ShellMain.qml"
        // Quickshell reports "Configuration Loaded" even when ShellMain.qml does not compile. Say what really happened (the
        // installer's rollback reads this line) and end, as qs does for a broken shell.qml. A reload with fixed files replaces
        // this object before the timer fires.
        onStatusChanged: if (status === Loader.Error) { console.error("Failed to load configuration: ShellMain.qml"); quitT.start(); }
    }
    Timer { id: quitT; interval: 2000; onTriggered: Qt.exit(1) }
//@ endif
//@ if this.macShellLoads > 1
    ShellMain {}
//@ endif
}
