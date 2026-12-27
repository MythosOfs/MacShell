"""Item 792 (R13d-2, -5, -6, -7, -8, R13c-5): what the popups and the Notification Center do with real D-Bus notifications."""
import re
import unittest

from macbar_rt import DEFAULT_TIMEOUT, Sandbox
from strict_timing import STRICT_TIMING


def timed_js(js: str) -> str:
    if STRICT_TIMING:
        return js
    js = re.sub(r"\bafter\(300\b", "after(900", js)
    js = re.sub(r"\bafter\(100\b", "after(300", js)
    js = re.sub(r"\bafter\(4000\b", "after(3000", js)
    js = re.sub(r"\bafter\(12000\b", "after(15000", js)
    return js.replace("sleep 0.5", "sleep 1.0")


POPUPS = """
    readonly property var notifToasts: bar.lazyIds.notifToasts
    property var pal: ({ accent: "red", fg: "red", fg2: "red", fam: "sans" })
    Item {
        width: 800; height: 600
        Item { id: ui; property string pop: ""; property bool toastsShown: true; property var glassSrc: null; width: 800; height: 600 }
        NotificationPopups { id: popups; barRef: bar; uiRef: ui; perScreenRef: ({ modelData: { name: "x" } }) }
    }
    function texts(it) {
        var out = [];
        for (var i = 0; i < it.children.length; i++) {
            var c = it.children[i];
            if (c.visible && typeof c.text === "string" && c.text !== "") out.push(c.text);
            out = out.concat(texts(c));
        }
        return out;
    }
"""
JS = """
    var hist = bar.lazyIds.notifHist, toasts = bar.lazyIds.notifToasts;
    var list = m => { var o = []; for (var i = 0; i < m.count; i++) o.push(m.get(i).summary); return o; };
    var state = () => ({ hist: list(hist), toasts: list(toasts), unread: bar.notifUnread, apps: bar.notifAppCounts });
    var send = (args, fn) => sh("notify-send -p " + args, fn);
    var read = () => { bar.notifOpen = true; while (toasts.count) bar.notifToastRemove(toasts.get(0).nid);
                       bar.notifUnread = 0; bar.notifAppCounts = ({}); bar.notifOpen = false; };
"""
AI = """
import QtQuick
Item {
    property var barCtx; signal configChanged()
    property bool loaded: true; property bool aiEnabled: true; property bool summaryOn: true
    property bool priorityOn: false; property bool repliesOn: true
    property var asked: []          // { what, texts, cb }
    function summarize(t, lang, cb) { asked.push({ what: "summary", texts: t.items.map(i => i.summary), cb: cb }); }
    function replies(r, lang, cb) { asked.push({ what: "replies", texts: [r.summary], cb: cb }); }
}
"""


class NotifCase(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)

    def run_js(self, js, items="", timeout=DEFAULT_TIMEOUT, **kw):
        return self.box.bar(timed_js(JS + js), items=items, timeout=timeout, **kw)


class UpdateTest(NotifCase):
    """notify-send -r: Quickshell keeps the notification object and only changes its properties."""

    def test_update_after_reading_shows_one_new_banner(self):
        out = self.run_js("""
            var shown = 0; toasts.rowsInserted.connect(() => shown++);
            send("-a Akku eins", id => send("-a Mail post", () => { read(); shown = 0;
                send("-r " + id + " -a Akku -u critical zwei text", () => after(300, () => {
                    var t = toasts.count ? toasts.get(0) : {};
                    done(Object.assign(state(), { shown: shown, urgency: t.urgency, body: t.body, focus: hist.get(0).urgency }));
                })); }));
        """)
        self.assertEqual(out, {"hist": ["zwei", "post"], "toasts": ["zwei"], "unread": 1, "apps": {"akku": 1}, "shown": 1,
                               "urgency": 2, "body": "text", "focus": 2})

    def test_update_of_a_visible_banner_reuses_it(self):
        out = self.run_js("""
            var shown = 0; toasts.rowsInserted.connect(() => shown++);
            send("-a Akku eins", id => send("-r " + id + " -a Akku zwei", () => send("-r " + id + " -a Akku drei", () =>
                after(300, () => done(Object.assign(state(), { shown: shown, gen: toasts.get(0).gen }))))));
        """)
        self.assertEqual(out, {"hist": ["drei"], "toasts": ["drei"], "unread": 1, "apps": {"akku": 1}, "shown": 1, "gen": 2})

    def test_focus_still_blocks_the_update(self):
        out = self.run_js("""
            send("-a Akku eins", id => { read(); bar.setFocusMode("dnd", false);
                send("-r " + id + " -a Akku zwei", () => after(300, () => done(state()))); });
        """)
        self.assertEqual((out["hist"], out["toasts"], out["unread"]), (["zwei"], [], 1))

    def test_progress_does_not_bring_the_banner_back(self):
        out = self.run_js("""
            send("-a Dl -h int:value:10 lade10", id => { read();
                send("-r " + id + " -a Dl -h int:value:20 lade20", () => after(300, () => done(state()))); });
        """)
        self.assertEqual((out["hist"], out["toasts"], out["unread"]), (["lade20"], [], 0))


class BurstTest(NotifCase):
    def test_critical_survives_a_burst(self):
        out = self.run_js("""
            send("-a Akku -u critical leer", () => sh("for i in 1 2 3 4 5; do notify-send -a Chat n$i; done",
                () => after(300, () => done(state()))));
        """)
        self.assertEqual(out["toasts"], ["n5", "n4", "n3", "leer"])

    def test_open_reply_survives_a_burst(self):
        out = self.run_js("""
            send("-a Chat frage", () => { bar.notifStartReply(hist.get(0).nid, "x");
                sh("for i in 1 2 3 4 5; do notify-send -a Chat n$i; done", () => after(300, () =>
                    done(Object.assign(state(), { reply: bar.notifReplyNid })))); });
        """)
        self.assertEqual((out["toasts"], out["reply"]), (["n5", "n4", "n3", "frage"], 1))

    def test_at_most_four_critical(self):
        out = self.run_js("""
            sh("for i in 1 2 3 4 5; do notify-send -u critical -a Akku k$i; done; notify-send -a Chat n",
                () => after(300, () => done(state())));
        """)
        self.assertEqual(out["toasts"], ["k5", "k4", "k3", "k2"])
        self.assertEqual(len(out["hist"]), 6)


class LifeTest(NotifCase):
    def test_critical_and_never_stay(self):
        out = self.run_js("""
            sh("notify-send -a A normal; notify-send -a A -t 0 nie; notify-send -a A -u critical kritisch; notify-send -a A -t 2000 kurz", () => {
                var r = {};
                after(4000, () => r.s4 = list(toasts)); after(12000, () => { r.s12 = list(toasts); done(r); }); });
        """, items=POPUPS)
        self.assertEqual(out, {"s4": ["kritisch", "nie", "normal"], "s12": ["kritisch", "nie"]})


class ClearAllTest(NotifCase):
    def test_late_arrival_stays(self):
        out = self.run_js("""
            send("-a A alt1", id => send("-a A alt2", () => { bar.notifOpen = true; bar.notifUnread = 0; bar.notifClearAnimated();
                send("-a B neu", () => send("-r " + id + " -a A alt1neu", () => when(() => !bar.notifClearing, () => {
                    var ids = []; for (var i = 0; i < hist.count; i++) ids.push(hist.get(i).nid);
                    done(Object.assign(state(), { refs: Object.keys(bar.notifRefs).length, ids: ids.length }));
                }))); }));
        """)
        self.assertEqual((sorted(out["hist"]), out["unread"], out["refs"]), (["alt1neu", "neu"], 0, 2))

    def test_card_updated_while_clearing_gets_a_new_card(self):
        out = self.run_js("""
            send("-a A alt1", id => { for (var i = 0; i < cards.count; i++) cards.objectAt(i).dust = true;
                bar.notifClearAnimated();
                send("-r " + id + " -a A alt1neu", () => when(() => !bar.notifClearing, () =>
                    done({ n: cards.count, dust: cards.objectAt(0).dust }))); });
        """, items="""Instantiator { id: cards; model: bar.lazyIds.notifHist; delegate: QtObject { property bool dust: false } }""")
        self.assertEqual(out, {"n": 1, "dust": False})

    def test_unread_follows_what_is_left(self):
        out = self.run_js("""
            send("-a A alt1", () => { bar.notifClearAnimated();
                send("-a B neu", () => when(() => !bar.notifClearing, () => done(state()))); });
        """)
        self.assertEqual(out, {"hist": ["neu"], "toasts": ["neu"], "unread": 1, "apps": {"b": 1}})

    def test_clear_over_ipc_empties_everything(self):
        out = self.run_js("""send("-a A alt1", () => { bar.notifClear();
            done(Object.assign(state(), { refs: Object.keys(bar.notifRefs).length })); });""")
        self.assertEqual(out, {"hist": [], "toasts": [], "unread": 0, "apps": {}, "refs": 0})


class AiTest(NotifCase):
    def setUp(self):
        super().setUp()
        (self.box.dir / "cfg/MacShell/NotifAi.qml").write_text(AI, encoding="utf-8")

    def ai(self, js, **kw):
        return self.run_js("""
            var ai = bar.notifAi.live();
            var burst = (app, n) => "for i in $(seq " + n + "); do notify-send -a " + app + " " + app + "$i; done; ";
        """ + js, **kw)

    def test_banner_shows_only_visible_apps(self):
        out = self.ai("""
            bar.setFocusMode("dnd", false);
            sh(burst("Chat", 3) + "notify-send -u critical -a Akku leer", () => {
                ai.asked[0].cb({ ok: true, text: "CHATTEXT" });
                after(300, () => { var blocked = texts(popups).join(); bar.setFocusMode("", false);
                    send("-a Chat Chat4", () => { ai.asked[ai.asked.length - 1].cb({ ok: true, text: "CHATNEU" });
                        after(300, () => done({ blocked: blocked, open: texts(popups).join() })); }); });
            });
        """, items=POPUPS)
        self.assertIn("leer", out["blocked"])
        self.assertNotIn("CHATTEXT", out["blocked"])
        self.assertIn("CHATNEU", out["open"])

    def test_critical_from_a_blocked_app_does_not_open_its_summary(self):
        out = self.ai("""
            bar.setFocusMode("dnd", false);
            sh(burst("Chat", 3) + "notify-send -u critical -a Chat leer", () => {
                ai.asked.slice().forEach(a => a.cb({ ok: true, text: "CHATTEXT" }));
                after(100, () => { ai.asked.slice().forEach(a => a.cb({ ok: true, text: "CHATTEXT" }));
                    after(300, () => done({ blocked: texts(popups).join(), summary: !!bar.notifSummaries.chat })); });
            });
        """, items=POPUPS)
        self.assertTrue(out["summary"])
        self.assertIn("leer", out["blocked"])
        self.assertNotIn("CHATTEXT", out["blocked"])

    def test_answer_after_clear_is_dropped(self):
        out = self.ai("""
            sh(burst("Chat", 3), () => { bar.notifClear(); ai.asked[0].cb({ ok: true, text: "ALT" });
                done({ summaries: bar.notifSummaries, asked: ai.asked.length }); });
        """)
        self.assertEqual(out, {"summaries": {}, "asked": 1})

    def test_answer_for_an_older_burst_is_asked_again(self):
        out = self.ai("""
            sh(burst("Chat", 4), () => { ai.asked[0].cb({ ok: true, text: "ALT" });
                var first = bar.notifSummaries.chat;
                ai.asked[1].cb({ ok: true, text: "NEU" });
                done({ first: first ? first.text : "", texts: ai.asked[1].texts.length, now: bar.notifSummaries.chat.text }); });
        """)
        self.assertEqual(out, {"first": "", "texts": 4, "now": "NEU"})

    def test_answer_from_before_the_clear_keeps_the_new_request(self):
        out = self.ai("""
            sh(burst("Chat", 3), () => { bar.notifClear(); sh(burst("Chat", 3), () => {
                ai.asked[0].cb({ ok: true, text: "ALT" });
                var first = bar.notifSummaries.chat, n = ai.asked.length;
                ai.asked[1].cb({ ok: true, text: "NEU" });
                done({ first: first ? first.text : "", asked: n, now: bar.notifSummaries.chat.text }); }); });
        """)
        self.assertEqual(out, {"first": "", "asked": 2, "now": "NEU"})

    def test_replies_only_for_the_text_they_were_made_for(self):
        out = self.ai("""
            var chat = (args, text) => "timeout 150 notify-send -p -a Chat -A inline-reply=Antwort " + args + " " + text + " >/tmp/id & sleep 0.5; cat /tmp/id";
            sh(chat("", "eins"), id => { var nid = hist.get(0).nid;
                sh(chat("-r " + id, "zwei"), () => {
                    ai.asked[0].cb({ ok: true, replies: ["zu eins"] });
                    var stale = bar.notifRepliesFor(nid);
                    var asked = ai.asked.map(a => a.texts[0]);
                    ai.asked[1].cb({ ok: true, replies: ["zu zwei"] });
                    var fresh = bar.notifRepliesFor(nid);
                    bar.notifClear();
                    ai.asked[1].cb({ ok: true, replies: ["zu spät"] });
                    done({ asked: asked, stale: stale, fresh: fresh, left: bar.notifSuggestions });
                }); });
        """)
        self.assertEqual(out, {"asked": ["eins", "zwei"], "stale": [], "fresh": ["zu zwei"], "left": {}})


if __name__ == "__main__":
    unittest.main()
