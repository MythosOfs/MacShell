"""Item 792: deafen / undeafen leaves the microphone the way it was, also with fast clicks (MS5-1, MS5-8).

The real bar and the real mac-discord-ctl on a private PipeWire with one microphone.
"""
import unittest

import macbar_rt

CLICKS = """
    function mic() { return bar.micSource && bar.micSource.audio; }
    function clicks(n, gap, fn) {
        if (n === 0) return after(200, () => when(() => idle(), () => after(100, fn)));
        bar.discordAction("toggle-deaf");
        if (gap > 0) after(gap, () => clicks(n - 1, gap, fn)); else clicks(n - 1, gap, fn);
    }
    var busy = 1;
    function poll() { sh("pgrep -fc '[m]ac-discord-ctl toggle'", n => { busy = Number(n); after(30, poll); }); }
    function idle() { return busy === 0; }
    poll();
    var out = [];
    function round(i, cases) {
        if (i === cases.length) return done({ wrong: out });
        var c = cases[i];
        // the F-key and the Control Center mute like this: straight on the node, unknown to the helper
        mic().muted = c.muted;
        after(80, () => clicks(c.clicks, c.gap, () => sh("wpctl get-volume @DEFAULT_AUDIO_SOURCE@", v => {
            var want = c.clicks % 2 ? true : c.muted;
            if (/MUTED/.test(v) !== want) out.push(c);
            if (c.clicks % 2) clicks(1, 0, () => round(i + 1, cases)); else round(i + 1, cases);
        })));
    }
    when(() => mic() !== null && mic() !== undefined, () => round(0, CASES));
"""


class Microphone(unittest.TestCase):
    def wrong(self, cases, slow_first=False):
        box = macbar_rt.Sandbox(self)
        if slow_first:
            # every other helper call starts late: started side by side, the second one would overtake the first
            box.stub("python3", f'case "$*" in *toggle-*) if mkdir "{box.dir}/late" 2>/dev/null; then sleep 0.4; '
                                f'else rmdir "{box.dir}/late"; fi;; esac\nexec /usr/bin/python3 "$@"')
        return box.bar(CLICKS.replace("CASES", str(cases).replace("True", "true").replace("False", "false")),
                       pipewire=True)["wrong"]

    def test_deafen_and_undeafen_restore_the_microphone(self):
        self.assertEqual(self.wrong([{"muted": m, "clicks": 2, "gap": 600} for m in (True, False, True)]), [])

    def test_fast_clicks_end_in_the_right_state(self):
        cases = [{"muted": m, "clicks": n, "gap": g} for n in (2, 3, 4) for m in (True, False) for g in (0, 60)]
        self.assertEqual(self.wrong(cases, slow_first=True), [])


if __name__ == "__main__":
    unittest.main()
