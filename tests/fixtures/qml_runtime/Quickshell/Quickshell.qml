pragma Singleton
import QtQuick
QtObject {
  property var screens: [({name:"DP-1", width:1920, height:1080, x:0, y:0})]
  function env(n) { return "" }
  function iconPath(n) { return "" }
  function execDetached(a) {}
  function exec(a) {}
  function monitorForScreen(s) { return ({name:"DP-1", width:1920, height:1080, x:0, y:0}) }
  property var monitorForScreenFn: null
}
