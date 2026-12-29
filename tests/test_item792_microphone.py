"""Item 792: deafen / undeafen leaves the microphone the way it was, also with fast clicks (MS5-1, MS5-8).

The real bar and the real mac-discord-ctl on a private PipeWire with one microphone.
"""
import re
import unittest

import macbar_rt
from strict_timing import STRICT_TIMING

TIME_SCALE = 1 if STRICT_TIMING else 2


def timed_js(js: str) -> str:
    if STRICT_TIMING:
        return js
    return re.sub(r"after\((\d+)", lambda m: f"after({int(m.group(1)) * TIME_SCALE}", js)


CLICKS = """
    function mic() { return bar.micSource && bar.micSource.audio; }
    function clicks(n, gap, fn) {
        if (n === 0) return after(200, () => when(() => idle(), () => after(100, fn)));
        issued++;
        bar.discordAction("toggle-deaf");
        if (gap > 0) after(gap, () => clicks(n - 1, gap, fn)); else clicks(n - 1, gap, fn);
    }
    // finished helper runs, not running ones: between two queued helpers none is running for a moment
    var issued = 0, finished = 0;
    function poll() { sh("wc -l < DONE", n => { finished = Number(n); after(30, poll); }); }
    function idle() { return finished === issued; }
    poll();
    // the clicks count from the state PipeWire has; on a busy host the mute above needs a moment to get there
    function reached(muted, fn) {
        volume(v => /MUTED/.test(v) === muted ? fn() : after(30, () => reached(muted, fn)));
    }
    // wpctl now and then answers without a volume ("Translate ID error", exit 0): that is no state, ask again
    function volume(fn) {
        sh("wpctl get-volume @DEFAULT_AUDIO_SOURCE@", v => /^Volume/.test(v) ? fn(v) : after(30, () => volume(fn)));
    }
    var out = [];
    function round(i, cases) {
        if (i === cases.length) return done({ wrong: out });
        var c = cases[i];
        // the F-key and the Control Center mute like this: straight on the node, unknown to the helper
        mic().muted = c.muted;
        after(80, () => reached(c.muted, () => clicks(c.clicks, c.gap, () => volume(v => {
            var want = c.clicks % 2 ? true : c.muted;
            if (/MUTED/.test(v) !== want) out.push(c);
            if (c.clicks % 2) clicks(1, 0, () => round(i + 1, cases)); else round(i + 1, cases);
        }))));
    }
    when(() => mic() !== null && mic() !== undefined, () => round(0, CASES));
"""


class Microphone(unittest.TestCase):
    def wrong(self, cases, slow_first=False, delay=0):
        box = macbar_rt.Sandbox(self)
        done = box.dir / "helpers-done"
        done.touch()
        # slow_first: every other helper call starts late; started side by side, the second would overtake the first
        late = (f'if mkdir "{box.dir}/late" 2>/dev/null; then sleep {0.4 * TIME_SCALE:g}; else rmdir "{box.dir}/late"; fi'
                if slow_first else f"sleep {delay * TIME_SCALE:g}")
        scaled_cases = [{**c, "gap": c["gap"] * TIME_SCALE} for c in cases]
        box.stub("python3", f'case "$*" in *toggle-*) {late}; /usr/bin/python3 "$@"; echo >> "{done}";; '
                            f'*) exec /usr/bin/python3 "$@";; esac')
        qml = CLICKS.replace("DONE", str(done)).replace("CASES", str(scaled_cases).replace("True", "true").replace("False", "false"))
        return box.bar(timed_js(qml), pipewire=True)["wrong"]

    def test_deafen_and_undeafen_restore_the_microphone(self):
        self.assertEqual(self.wrong([{"muted": m, "clicks": 2, "gap": 600} for m in (True, False, True)]), [])

    def test_fast_clicks_end_in_the_right_state(self):
        cases = [{"muted": m, "clicks": n, "gap": g} for n in (2, 3, 4) for m in (True, False) for g in (0, 60)]
        self.assertEqual(self.wrong(cases, slow_first=True), [])

    def test_a_status_read_while_the_helper_runs_does_not_turn_the_next_click_around(self):
        # the status sync 1.6 s after a click meets a helper that is not done yet and still reads the old state
        self.assertEqual(self.wrong([{"muted": False, "clicks": 2, "gap": 2000}], delay=2.3), [])


if __name__ == "__main__":
    unittest.main()
