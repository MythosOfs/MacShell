"""Item 1118: the bar's CPU/RAM readings run every 10 s, every 2 s while the System Monitor popover is open; opening it reads at once.
Item 1227: a second reading 2 s after the start, and nvidia-smi runs only for a GPU value that is on screen."""
import unittest

from macbar_rt import Sandbox


class SysmonPaceTest(unittest.TestCase):
    def test_pace_follows_the_popover(self):
        box = Sandbox(self)
        box.settings(barWidgets=["appleMenu", "cpuRam", "clock"])
        out = box.bar("""
            var reads = [], disk = 0, opened = 0, closed = 0;
            bar._cpuPrevChanged.connect(() => reads.push(Date.now()));
            bar.diskTotalGbChanged.connect(() => disk++);
            when(() => bar.diskTotalGb > 0, () => after(1000, () => {
                bar.diskTotalGb = 0; disk = 0; reads = []; opened = Date.now(); bar.sysOpenCount = 1;
                after(5000, () => {
                    var open = reads; reads = []; closed = Date.now(); bar.sysOpenCount = 0;
                    when(() => reads.length > 0, () => done({ open: open.map(t => t - opened), disk: disk, next: reads[0] - closed }), 600);
                });
            }));""")
        self.assertEqual(len(out["open"]), 3, out)
        for got, want in zip(out["open"], (0, 2000, 4000)):
            self.assertAlmostEqual(got, want, delta=700, msg=out)
        self.assertGreater(out["disk"], 0, "opening must refresh the disk usage too")
        self.assertAlmostEqual(out["next"], 10000, delta=1000, msg=out)

    def test_start_measures_twice_before_the_slow_pace(self):
        box = Sandbox(self)
        box.settings(barWidgets=["appleMenu", "cpuRam", "clock"])
        out = box.bar("""
            var reads = [];
            bar._cpuPrevChanged.connect(() => reads.push(Date.now()));
            bar.sysResWantedChanged.connect(() => { if (bar.sysResWanted) reads = []; });
            bar.gamingMode = true;
            after(300, () => { bar.gamingMode = false;
                when(() => reads.length >= 3, () => done({ gaps: [reads[1] - reads[0], reads[2] - reads[1]] }), 800); });""")
        self.assertAlmostEqual(out["gaps"][0], 2000, delta=700, msg=out)
        self.assertAlmostEqual(out["gaps"][1], 10000, delta=1000, msg=out)

    def test_nvidia_smi_follows_what_is_shown(self):
        box = Sandbox(self)
        box.settings(barWidgets=["appleMenu", "cpuRam", "clock"])
        box.stub("nvidia-smi", "echo 42\nexec sleep 300")
        out = box.bar("""
            var seen = {};
            // how many nvidia-smi (the stub ends as sleep) are alive
            function look(name, next) { after(1200, () => sh("pgrep -c -x sleep; true", n => { seen[name] = Number(n); next(); })); }
            when(() => bar._sysResSrc && bar._sysReads > 0, () => {
                bar.showGpu = false;
                // a host with an NVIDIA card has already started nvidia-smi for the value in the bar: forget that call
                after(300, () => sh("rm -f %s", () => { bar.gpuUsage = 0;
                bar._sysResSrc = { temps: [], gpu: "NVIDIA", gpuPath: "" };
                look("closedHidden", () => { bar.sysOpenCount = 1;
                look("open", () => { seen.gpu = bar.gpuUsage; bar.sysOpenCount = 0;
                look("closedAgain", () => { bar.showGpu = true;
                look("closedShown", () => { bar.sysOpenCount = 1;
                look("openShown", () => { bar.gamingMode = true;
                look("game", () => done(seen)); }); }); }); }); }); }));
            });""" % box.calls_file)
        self.assertEqual(out, {"closedHidden": 0, "open": 1, "gpu": 42, "closedAgain": 0, "closedShown": 1, "openShown": 1, "game": 0})
        paces = [c.split("--loop-ms=")[1].split()[0] for c in box.calls("nvidia-smi")]
        self.assertEqual(paces, ["2000", "10000", "2000"])


if __name__ == "__main__":
    unittest.main()
