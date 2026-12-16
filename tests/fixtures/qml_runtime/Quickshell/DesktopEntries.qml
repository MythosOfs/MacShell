pragma Singleton
import QtQuick
QtObject {
  property QtObject applications: QtObject { property var values: [] }
  function byId(id) { return null }
  function heuristicLookup(id) { return null }
  function byName(n) { return null }
  function load() {}
}
