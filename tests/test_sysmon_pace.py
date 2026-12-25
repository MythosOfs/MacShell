"""Item 1118: the bar's CPU/RAM readings run every 10 s, every 2 s while the System Monitor popover is open; opening it reads at once."""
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


if __name__ == "__main__":
    unittest.main()
