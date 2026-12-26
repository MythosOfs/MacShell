"""Clock, Finder, Capture and Writing Tools run headless in quickshell with a private home and stub programs."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_r4_e2e_headless import _base_env, _copy_tree, _filter_qml_warnings, _make_sandbox, transform_panels  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

SHELL = """import QtQuick
import QtTest
import Quickshell
ShellRoot {
    id: t
    settings.watchFiles: false
    %(app)s { id: app; hub: QtObject { property var dock: null; property var bar: null } }
    TestEvent { id: ev }
    Component { id: timer; Timer { property var fn; running: true; onTriggered: { fn(); destroy(); } } }
    function after(ms, fn) { timer.createObject(t, { interval: ms, fn: fn }); }
    function when(cond, fn, tries) {
        var n = tries === undefined ? 200 : tries;
        if (cond()) fn();
        else if (n <= 0) done({ stuck: String(cond) });
        else after(20, () => when(cond, fn, n - 1));
    }
    function done(o) { console.log("RESULT:" + JSON.stringify(o)); Qt.quit(); }
    function click(item, x, y) { ev.mouseClick(item, x, y, Qt.LeftButton, Qt.NoModifier, 0); }
    function run() { %(body)s }
    Component.onCompleted: after(30, run)
}
"""


class AppCase(unittest.TestCase):
    app = ""
    files: tuple[str, ...] = ()
    expose: tuple[str, ...] = ()      # ids the test reaches as app.ids.<id>

    def setUp(self) -> None:
        td, self.home, self.cfg, self.cache, self.state, self.run_dir, self.proj = _make_sandbox("r13w2-")
        self.addCleanup(td.cleanup)
        self.base = Path(td.name)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.log = self.base / "log"
        _copy_tree(ROOT / "MacShell", self.proj, skip=("MacBar.qml", "shell.qml"))
        for name in (self.app + ".qml", *self.files):
            p = self.proj / name
            p.write_text(transform_panels(p.read_text("utf-8")).replace("id: mkWin\n", "id: mkWin; implicitWidth: 900; implicitHeight: 700\n"), "utf-8")
        p = self.proj / (self.app + ".qml")
        src = p.read_text("utf-8").replace("\n    id: root\n", "\n    id: root\n    property var ids: ({})\n", 1)
        for i in self.expose:
            src, n = re.subn(r"(?m)^(\s*)id: %s$" % i, r"\1id: %s\n\1Component.onCompleted: root.ids.%s = %s" % (i, i, i), src)
            self.assertEqual(n, 1, i)
        p.write_text(src, "utf-8")
        self.config = self.home / ".config/macshell"
        self.config.mkdir(parents=True)
        for name in ("pw-play", "notify-send", "xdg-open", "gio", "wl-copy"):
            self.stub(name)

    def stub(self, name: str, body: str = "") -> None:
        p = self.bin / name
        p.write_text(f'#!/bin/bash\necho "{name} $*" >> "{self.log}"\n{body}\n', "utf-8")
        p.chmod(0o755)

    def logged(self) -> str:
        return self.log.read_text("utf-8") if self.log.exists() else ""

    def qml(self, body: str, warnings: bool = True) -> dict:
        (self.proj / "shell.qml").write_text(SHELL % {"app": self.app, "body": body}, "utf-8")
        env = _base_env(self.home, self.cfg, self.cache, self.state, self.run_dir,
                        {"PATH": f"{self.bin}:{os.environ['PATH']}", "LANG": "C.UTF-8"})
        r = subprocess.run(["qs", "-p", str(self.proj)], env=env, capture_output=True, text=True, timeout=20)
        out = r.stdout + r.stderr
        m = re.search(r"RESULT:(\{.*\})", out)
        self.assertIsNotNone(m, out[-3000:])
        res = json.loads(m.group(1))
        self.assertNotIn("stuck", res, out[-3000:])
        if warnings:
            self.assertEqual(_filter_qml_warnings(out), [])
        return res


class ClockTests(AppCase):
    app = "ClockApp"
    expose = ("banner",)

    def clock_json(self, **o) -> Path:
        p = self.config / "clock.json"
        p.write_text(json.dumps(o), "utf-8")
        return p

    def alarm(self, minutes_ago: float, **o) -> dict:
        t = time.localtime(time.time() - minutes_ago * 60)
        return {"id": "a1", "h": t.tm_hour, "m": t.tm_min, "label": "wake", "on": True, "days": [], **o}

    def test_moved_alarm_rings_again_the_same_day(self) -> None:
        r = self.qml("""
            function at(h, m, s) { return new Date(2026, 5, 10, h, m, s || 0).getTime(); }
            function tick(from, to) { app.lastCheckMs = from; app.nowMs = to; app.check(); var n = app.ringQueue.length; app.setRings([]); return n; }
            when(() => app.loaded, () => {
                var o = { days: [1, 2, 3, 4, 5] };
                app.alarms = [{ id: "a", h: 8, m: 0, label: "", on: true, days: o.days }];
                o.first = tick(at(7, 59), at(8, 0, 5));
                o.same = tick(at(7, 59), at(8, 0, 20));
                app.updateAlarm("a", 9, 0, "", o.days);
                o.moved = tick(at(8, 59), at(9, 0, 5));
                app.alarms = [{ id: "b", h: 10, m: 0, label: "", on: true, days: [] }];
                o.once = tick(at(9, 59), at(10, 0, 5));
                o.off = !app.alarms[0].on;
                app.updateAlarm("b", 11, 0, "", []); app.setAlarmOn("b", true);
                o.onceMoved = tick(at(10, 59), at(11, 0, 5));
                done(o);
            });""")
        r.pop("days")
        self.assertEqual(r, {"first": 1, "same": 0, "moved": 1, "once": 1, "off": True, "onceMoved": 1})

    def test_alarm_due_during_a_restart_rings_but_an_old_one_does_not(self) -> None:
        now = time.time() * 1000
        probe = "when(() => app.loaded, () => after(120, () => done({ rings: app.ringQueue.map(r => r.label) })));"
        for ago, last_check, rings in ((2, 3, ["wake"]), (8, 9, []), (3, 60, ["wake"]), (2, None, []), (2, -5, [])):
            with self.subTest(ago=ago, last_check=last_check):
                o = {} if last_check is None else {"lastCheckMs": now - last_check * 60000}
                self.clock_json(alarms=[self.alarm(ago)], **o)
                self.assertEqual(self.qml(probe)["rings"], rings)

    def test_rings_survive_a_restart_with_sound(self) -> None:
        self.qml("""when(() => app.loaded, () => {
            app.lastCheckMs = Date.now();
            app.ring({ key: "timer", kind: "timer", label: "tea", total: 1000, time: "00:01" });
            app.ring({ key: "alarm:x", kind: "alarm", label: "wake", time: "08:00" });
            after(400, () => done({}));
        });""")
        self.log.unlink(missing_ok=True)
        r = self.qml("""when(() => app.ringing !== null, () => after(200, () => {
            var o = { rings: app.ringQueue.map(r => r.label) };
            app.stopRing(); o.left = app.ringing.label; app.stopRing();
            after(400, () => done(o));
        }));""")
        self.assertEqual(r, {"rings": ["tea", "wake"], "left": "wake"})
        self.assertIn("pw-play", self.logged())
        self.assertEqual(self.qml("when(() => app.loaded, () => after(100, () => done({ n: app.ringQueue.length })));"), {"n": 0})

    def test_an_old_ring_is_cleared_for_the_lock_screen(self) -> None:
        ring = {"key": "alarm:x", "kind": "alarm", "label": "wake", "time": "08:00"}
        old = time.time() * 1000 - 3600_000
        for o in ({"ringing": ring}, {"ringing": ring, "ringQueue": [ring], "lastCheckMs": old}):
            with self.subTest(o=o):
                p = self.clock_json(alarms=[], **o)
                r = self.qml("when(() => app.loaded, () => after(400, () => done({ n: app.ringQueue.length })));")
                self.assertEqual(r, {"n": 0})
                self.assertIsNone(json.loads(p.read_text("utf-8"))["ringing"])

    def test_a_ring_is_visible_with_the_app_switched_off(self) -> None:
        r = self.qml("""when(() => app.loaded, () => {
            app.appEnabled = false;
            app.ring({ key: "alarm:x", kind: "alarm", label: "wake", time: "08:00" });
            var o = { on: app.ids.banner.visible };
            app.stopRing();
            when(() => !app.ids.banner.visible, () => { o.off = true; done(o); });
        });""")
        self.assertEqual(r, {"on": True, "off": True})


class CaptureTests(AppCase):
    app = "CaptureSuite"
    expose = ("countdownPill", "mkCanvas", "mkCard", "mkShot", "thumbLoader", "thumbCard", "mkSaveBtn")

    def setUp(self) -> None:
        super().setUp()
        self.shot = self.base / "a shot.png"
        shutil.copy(next((ROOT / "MacShell/assets").rglob("*.png")), self.shot)
        self.open = f"app.openMarkup({json.dumps(str(self.shot))}); when(() => app.ids.mkCanvas && app.ids.mkCanvas.width > 20, () => {{ var c = app.ids.mkCanvas; %s }});"

    def test_countdown_is_cancelled_by_a_click_on_the_pill(self) -> None:
        r = self.qml("""app.delaySecs = 5; app.runCapture("screen");
            when(() => app.ids.countdownPill && app.ids.countdownPill.width > 0, () => after(50, () => {
                var o = { before: app.countdown }; click(app.ids.countdownPill, 20, 20);
                o.after = app.countdown; o.mode = app.pendingMode; done(o); }));""")
        self.assertEqual(r, {"before": 5, "after": 0, "mode": ""})

    def test_a_click_without_a_drag_leaves_no_shape(self) -> None:
        r = self.qml(self.open % """
            var o = {};
            for (const tool of ["arrow", "rect", "pen", "redact", "text"]) {
                app.markupTool = tool; app.markupShapes = []; click(c, 10, 10); o[tool] = app.markupShapes.length;
            }
            app.markupShapes = []; app.markupTool = "pen";
            ev.mousePress(c, 10, 10, Qt.LeftButton, Qt.NoModifier, 0);
            ev.mouseMove(c, 16, 16, 0, Qt.LeftButton, Qt.NoModifier); ev.mouseMove(c, 10, 10, 0, Qt.LeftButton, Qt.NoModifier);
            ev.mouseRelease(c, 10, 10, Qt.LeftButton, Qt.NoModifier, 0);
            o.loop = app.markupShapes.length;          // a stroke that ends where it began is a drawing
            done(o);""")
        self.assertEqual(r, {"arrow": 0, "rect": 0, "pen": 0, "redact": 0, "text": 1, "loop": 1})

    def test_a_drawing_stays_on_the_picture_when_the_editor_changes_size(self) -> None:
        """The editor moves to a smaller monitor when its own is unplugged: a redaction must still hide the same part."""
        from PIL import Image
        Image.new("RGB", (640, 400), (224, 32, 32)).save(self.shot)
        self.qml(self.open % f"""
            const save = (name, then) => app.ids.mkShot.grabToImage(r => {{ r.saveToFile({json.dumps(str(self.base))} + "/" + name); then(); }}, Qt.size(1280, 800));
            var w = c.width, h = c.height;
            app.markupTool = "redact";
            ev.mousePress(c, w * 0.25, h * 0.8, Qt.LeftButton, Qt.NoModifier, 0);
            ev.mouseMove(c, w * 0.75, h * 0.9, 0, Qt.LeftButton, Qt.NoModifier);
            ev.mouseRelease(c, w * 0.75, h * 0.9, Qt.LeftButton, Qt.NoModifier, 0);
            after(300, () => save("before.png", () => {{
                app.ids.mkCard.height = 300;
                when(() => c.height < h * 0.7, () => after(300, () => save("after.png", () => done({{}}))));
            }}));""")
        for name in ("before.png", "after.png"):
            black = Image.open(self.base / name).convert("L").point(lambda v: 255 if v < 20 else 0).getbbox()
            self.assertIsNotNone(black, name)
            for got, want in zip(black, (320, 640, 960, 720)):
                self.assertAlmostEqual(got, want, delta=8, msg=f"{name}: {black}")

    def test_escape_asks_before_a_drawing_is_lost(self) -> None:
        r = self.qml(self.open % """
            const esc = () => { ev.keyClick(Qt.Key_Escape, Qt.NoModifier, 0); return [app.markupOpen, app.markupAsk === true]; };
            app.markupTool = "text"; click(c, 10, 10);
            var o = { ask: esc(), keep: esc(), shapes: app.markupShapes.length };
            app.markupShapes = []; o.empty = esc();
            done(o);""")
        self.assertEqual(r, {"ask": [True, True], "keep": [True, False], "shapes": 1, "empty": [False, False]})

    def test_saving_again_takes_a_free_name(self) -> None:
        for name in ("a shot-markup.png", "a shot-markup-2.png"):
            (self.base / name).write_text("mine")
        r = self.qml(self.open % 'when(() => app.markupFreePath !== "", () => done({ p: app.markupFreePath }));')
        self.assertEqual(r["p"], str(self.base / "a shot-markup-3.png"))

    def test_the_thumbnail_takes_clicks_only_on_its_card(self) -> None:
        r = self.qml(f"""app.showThumbnail({json.dumps(str(self.shot))});
            when(() => app.ids.thumbLoader.item, () => {{
                const m = app.ids.thumbLoader.item.mask; done({{ card: !!m && m.item === app.ids.thumbCard }}); }});""")
        self.assertEqual(r, {"card": True})

    def test_saving_recreates_a_target_folder_removed_while_editing(self) -> None:
        gone = self.base / "gone"
        gone.mkdir()
        shot = gone / "shot.png"
        shutil.copy(self.shot, shot)
        r = self.qml(f"""app.openMarkup({json.dumps(str(shot))});
            when(() => app.ids.mkCanvas && app.ids.mkCanvas.width > 20, () => when(() => app.markupFreePath !== "", () => {{
                Quickshell.execDetached(["rm", "-rf", {json.dumps(str(gone))}]);
                after(300, () => {{
                    click(app.ids.mkSaveBtn, 10, 10);
                    when(() => !app.markupOpen, () => done({{ saved: true }}), 400);
                }});
            }}));""")
        self.assertEqual(r, {"saved": True})
        self.assertGreater((gone / "shot-markup.png").stat().st_size, 0)

    def test_closing_markup_clears_the_path_and_free_name(self) -> None:
        r = self.qml(self.open % """when(() => app.markupFreePath !== "", () => {
            app.closeMarkup();
            done({ path: app.markupPath, free: app.markupFreePath, open: app.markupOpen, ask: app.markupAsk });
        });""")
        self.assertEqual(r, {"path": "", "free": "", "open": False, "ask": False})


class FinderTests(AppCase):
    app = "EcosystemApps"

    def setUp(self) -> None:
        super().setUp()
        self.dir = self.home / "big"
        self.dir.mkdir()

    def listing(self, path: Path) -> dict:
        return self.qml(f"""app.finderNavigate({json.dumps(str(path))}); app.startFinderPar({json.dumps(str(path))}); app.startTmDir({json.dumps(str(path))});
            after(400, () => done({{ cur: [app.finderCurItems.length, app.finderCurNote], par: [app.finderParentItems.length, app.finderParNote],
                                     tm: [app.tmFiles.length, app.tmNote] }}));""")

    def test_cut_listings_say_so_and_hidden_entries_do_not_count(self) -> None:
        for i in range(120):
            (self.dir / f"d{i:03}").mkdir()
        for i in range(30):
            (self.dir / f".h{i}").mkdir()
        more = "More items are not shown."
        self.assertEqual(self.listing(self.dir), {"cur": [120, ""], "par": [80, more], "tm": [60, more]})
        (self.dir / "x").touch()
        self.assertEqual(self.listing(self.dir)["cur"], [120, more])

    def test_unreadable_folder_is_reported(self) -> None:
        self.dir.chmod(0o300)
        self.addCleanup(self.dir.chmod, 0o700)
        err = [0, "This folder can't be read."]
        self.assertEqual(self.listing(self.dir), {"cur": err, "par": err, "tm": err})
        self.assertEqual(self.listing(self.home)["cur"][1], "")

    def test_the_finder_window_shows_the_note(self) -> None:
        for i in range(121):
            (self.dir / f"f{i:03}").touch()
        r = self.qml(f"""app.openFinder({json.dumps(str(self.dir))});
            function texts(item, out) {{ if (item.text !== undefined && item.children.length === 0 && item.visible && item.height > 0 && item.width > 0) out.push(item.text);
                for (const c of item.children) texts(c, out); return out; }}
            when(() => app.finderCurItems.length > 0, () => after(200, () => {{
                const lists = [];
                (function walk(i) {{ if (i.footerItem !== undefined && i.count === 120) lists.push(i); for (const c of i.children) walk(c); }})(app.ids.finderLoader.item.contentItem);
                done({{ notes: texts(lists[0].footerItem, []) }}); }}));""")
        self.assertEqual(r, {"notes": ["More items are not shown."]})

    expose = ("finderLoader",)

    def test_a_damaged_tag_file_is_kept_as_bak(self) -> None:
        p = self.config / "finder-tags.json"
        for bad in ('{"/a": ["red"], "/b"', '["red"]'):
            with self.subTest(bad=bad):
                p.write_text(bad)
                self.qml('after(200, () => { app.toggleFinderTag("/c", "blue"); after(300, () => done({})); });')
                self.assertEqual((self.config / "finder-tags.json.bak").read_text(), bad)
                self.assertEqual(json.loads(p.read_text()), {"/c": ["blue"]})
        (self.config / "finder-tags.json.bak").unlink()
        self.assertEqual(self.qml("after(200, () => done({ t: app.finderTags }));")["t"], {"/c": ["blue"]})
        self.assertFalse((self.config / "finder-tags.json.bak").exists())

    def test_files_are_opened_through_the_guard(self) -> None:
        self.stub("zenity", "exit 1")
        (self.dir / "x.desktop").write_text("[Desktop Entry]\n")
        self.qml(f'app.openFile({json.dumps(str(self.dir / "x.desktop"))}); after(700, () => done({{}}));')
        self.assertIn("zenity --question", self.logged())
        self.assertNotRegex(self.logged(), r"(?m)^(xdg-open|gio)")
        src = (ROOT / "MacShell/EcosystemApps.qml").read_text("utf-8")
        self.assertNotRegex(src, r'"xdg-open", (?!root\.finderDir\])')

    def test_a_failed_clipboard_share_is_not_reported_as_success(self) -> None:
        for code in (0, 1):
            self.stub("kdeconnect-cli", f"exit {code}")
            r = self.qml('app.sendClipboardToDevice("id", "Phone"); when(() => app.continuityNotice !== "", () => done({ ok: app.continuityOk }));')
            self.assertEqual(r, {"ok": code == 0})


CLIENT = '''import json, os, sys, time
log = os.path.join(os.environ["HOME"], "client.log")
runs = os.path.join(os.environ["HOME"], "runs")
n = os.path.getsize(runs) if os.path.exists(runs) else 0
open(runs, "a").write("x")
def out(o): print(json.dumps(o), flush=True)
if n < DYING and MODE == "before-ready": time.sleep(0.15); sys.exit(0)
out({"type": "ready"})
for line in sys.stdin:
    m = json.loads(line)
    open(log, "a").write(line)
    if m["op"] == "selection":
        if n < DYING: sys.exit(0)
        time.sleep(0.2)
        out({"type": "selection", "id": m["id"], "text": "hello", "source": "primary"})
    if m["op"] == "rewrite": out({"type": "done", "id": m["id"], "ok": True, "text": m["mode"] + ":" + m["text"]})
'''


class WritingToolsTests(AppCase):
    app = "WritingTools"
    files = ("WritingToolsWindow.qml",)

    def client(self, dying: int = 0, mode: str = "before-ready") -> None:
        (self.proj / "assets/writing-tools.py").write_text(f"DYING = {dying}\nMODE = {mode!r}\n" + CLIENT, "utf-8")
        for f in ("runs", "client.log"):
            (self.home / f).unlink(missing_ok=True)

    def runs(self) -> int:
        return (self.home / "runs").stat().st_size

    def test_a_mode_picked_while_the_selection_loads_is_used(self) -> None:
        self.client()
        r = self.qml("""app.openPanel(); app.applyMode("casual"); var e = app.errorText;
            when(() => app.hasResult, () => done({ early: e, error: app.errorText, text: app.resultText }));""", warnings=False)
        self.assertEqual(r, {"early": "", "error": "", "text": "casual:hello"})

    def test_a_client_that_ends_while_the_panel_opens_is_replaced(self) -> None:
        for mode in ("before-ready", "on-request"):
            with self.subTest(mode=mode):
                self.client(1, mode)
                r = self.qml('app.openPanel(); app.applyMode("casual"); when(() => app.hasResult, () => done({ text: app.resultText, error: app.errorText }));',
                             warnings=False)
                self.assertEqual(r, {"text": "casual:hello", "error": ""})
                self.assertEqual(self.runs(), 2)

    def test_a_client_that_always_ends_gives_an_error_not_a_loop(self) -> None:
        self.client(99, "on-request")
        r = self.qml('app.openPanel(); when(() => app.errorText !== "", () => after(500, () => done({ busy: app.busy, sel: app.selectionId, error: app.errorText })));',
                     warnings=False)
        self.assertEqual(r, {"busy": False, "sel": 0, "error": "Could not read the selection."})
        self.assertEqual(self.runs(), 2)

    def replace(self, clip: dict[str, str], hypr: str = "ok", owner: str = "") -> tuple[dict[str, str], str]:
        """Runs Replace over a clipboard {type: content} kept in files; returns the clipboard afterwards and at paste time."""
        d = self.base / "clip"
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir()
        for i, (k, v) in enumerate(clip.items()):
            (d / f"{i}").write_text(f"{k}\n{v}")
        self.stub("wl-paste", f'''cd "{d}"; if [ "$1" = --list-types ]; then [ -e 0 ] || exit 1; for f in *; do head -n1 $f; done; exit; fi
{owner}
for f in *; do [ "$(head -n1 $f)" = "$3" ] && {{ tail -n +2 $f; exit; }}; done; exit 1''')
        self.stub("wl-copy", f'''cd "{d}"; c=$(cat; echo .); rm -f *; t=text/plain; [ "$1" = --type ] && t=$2; printf '%s\\n%s' "$t" "${{c%.}}" > 0''')
        self.stub("hyprctl", f'cat "{d}/0" > "{self.base}/pasted"; echo "{hypr}"')
        self.qml('app.resultText = "new"; app.replaceResult(); after(%d, () => done({}));' % (2900 if owner else 1900), warnings=False)
        self.assertEqual(list(self.run_dir.glob("writing-tools.*")), [])
        after = dict(f.read_text().split("\n", 1) for f in sorted(d.iterdir()))
        return after, (self.base / "pasted").read_text()

    def test_replace_gives_the_clipboard_back(self) -> None:
        after, pasted = self.replace({"text/html": "<b>old</b>", "text/plain": "old\ntext\n"})
        self.assertEqual((after, pasted), ({"text/plain": "old\ntext\n"}, "text/plain\nnew"))
        self.assertEqual(self.replace({"image/png": "PNG"})[0], {"image/png": "PNG"})

    def test_replace_keeps_the_result_when_nothing_may_or_can_be_restored(self) -> None:
        self.assertEqual(self.replace({"text/plain": "pw", "x-kde-passwordManagerHint": "secret"})[0], {"text/plain": "new"})
        self.assertEqual(self.replace({})[0], {"text/plain": "new"})
        self.assertEqual(self.replace({"text/plain": "old"}, hypr="Invalid dispatcher")[0], {"text/plain": "new"})
        after, pasted = self.replace({"text/plain": "old"}, owner="exec sleep 8")      # the clipboard's owner hangs
        self.assertEqual((after, pasted), ({"text/plain": "new"}, "text/plain\nnew"))


if __name__ == "__main__":
    unittest.main()
