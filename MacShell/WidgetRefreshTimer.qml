// The one refresh policy of the desktop widgets' periodic data (weather, stocks, photo of the moment): no wakeups while
// nobody can see the widget, and the overdue refresh at once when it is seen again. The due time is wall clock, so
// covering a widget now and then does not push it back, and after a suspend the data is refreshed within a minute.
import QtQuick

Timer {
    id: t
    property bool active: false          // some widget showing this data is visible
    property int period: 15 * 60 * 1000
    property double doneAt: 0            // when it was last due (ms); 0 = due now (never done, or the last try failed)
    signal due()

    function remaining() {
        var age = Date.now() - doneAt;
        return doneAt > 0 && age >= 0 ? Math.max(0, period - age) : 0;
    }
    function arm() {
        stop();
        if (!active) return;
        interval = Math.max(1, Math.min(60000, remaining()));   // a timer does not count suspended time: look again every minute
        start();
    }
    onActiveChanged: arm()
    onTriggered: {
        if (remaining() <= 0) { doneAt = Date.now(); due(); }
        arm();
    }
}
