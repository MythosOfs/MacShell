"""Item 792 (LT-I): the recording indicator stays while the daemon records, even when the bar loses its client."""
import re
import unittest

from macbar_rt import Sandbox
from strict_timing import STRICT_TIMING


def timed_js(js: str) -> str:
    if STRICT_TIMING:
        return js
    js = re.sub(r"after\((\d+)", lambda m: f"after({int(m.group(1)) * 2}", js)
    return re.sub(r"(when\([^\n]*?,\s*)(\d+)\)", lambda m: f"{m.group(1)}{int(m.group(2)) * 2})", js)


# Stands in for the helper: the daemon's real state lives in the file `daemon`, `crash` makes the client die at once.
HELPER = '''
import json, os, sys
D = %r
def state(): return open(D + "/daemon").read().strip()
def reply(**o): print(json.dumps(o), flush=True)
def now(): return {"ok": True, "running": state() != "dead", "state": "idle" if state() == "dead" else state()}
if sys.argv[1] == "status": reply(**now())
elif sys.argv[1] == "client":
    if os.path.exists(D + "/crash"): sys.exit(1)
    reply(type="ready")
    for line in sys.stdin:
        q = json.loads(line)
        if q["cmd"] == "start": open(D + "/daemon", "w").write("recording")
        if q["cmd"] == "stop" and os.path.exists(D + "/lose-stop"): sys.exit(1)
        if q["cmd"] == "subscribe" and os.path.exists(D + "/drop-stream"):
            os.remove(D + "/drop-stream")
            reply(type="done", id=q["id"], ok=False, error="no-daemon", subscribe=True)
        elif q["cmd"] != "subscribe": reply(type="done", id=q["id"], **now())
'''
WATCH = "property var seen: []; Connections { target: bar; function onTxStateChanged() { t.seen.push(bar.txState); } }"


class IndicatorTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        (self.box.dir / "cfg/MacShell/assets/live-transcribe.py").write_text(HELPER % str(self.box.dir), encoding="utf-8")
        self.set("daemon", "idle")

    def set(self, name, value=""):
        (self.box.dir / name).write_text(value, encoding="utf-8")

    def run_bar(self, js):
        return self.box.bar(timed_js(js.replace("DIR", str(self.box.dir))), items=WATCH)

    def test_indicator_survives_a_client_that_keeps_dying(self):
        out = self.run_bar("""bar.txStart();
            after(800, () => { seen = []; sh("touch DIR/crash; pkill -f 'live-transcribe.py client'");
                after(11000, () => { var kept = bar.txRecording && seen.length === 0;
                    sh("printf idle > DIR/daemon");
                    when(() => bar.txState === "idle", () => done({ kept: kept }), 200); }); });""")
        self.assertTrue(out["kept"])

    def test_lost_stop_shows_that_it_still_records(self):
        self.set("lose-stop")
        out = self.run_bar("""bar.txStart();
            after(800, () => { bar.txStop(); seen = [];
                after(3000, () => done({ seen: seen, state: bar.txState })); });""")
        self.assertEqual(out, {"seen": ["recording"], "state": "recording"})

    def test_dropped_event_stream_keeps_the_indicator(self):
        self.set("drop-stream")
        out = self.run_bar("bar.txStart(); after(2500, () => done({ seen: seen, state: bar.txState }));")
        self.assertEqual(out, {"seen": ["recording"], "state": "recording"})

    def test_dead_daemon_ends_the_indicator(self):
        out = self.run_bar("""bar.txStart();
            after(800, () => { sh("printf dead > DIR/daemon; pkill -f 'live-transcribe.py client'");
                when(() => bar.txState === "idle", () => done({}), 200); });""")
        self.assertEqual(out, {})


if __name__ == "__main__":
    unittest.main()
