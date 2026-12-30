"""Regression tests for Hillclimb Wave 14 — Spotlight backend, FIFO hangs, security, chips & ListModel diff.

BUG-109  spotlight-search.py preview on a FIFO (or FIFO named .pdf) returns rc 0 in <1 s instead of hanging
BUG-126  spotlight-search.py parses rg --null so paths containing ':' are never truncated
BUG-127  spotlight-providers.py provide_content honours caller budget=1.0 (not capped at 0.13 s)
BUG-134  image-dims.py on a FIFO (or symlink to FIFO) returns rc 0 with empty output in <1 s
BUG-135  open-path.sh normalizes paths with realpath -m before trusted_path matching
BUG-222  SpChipRow.qml onCurrentChanged scrolls to the NEW current chip, not the previous one (offscreen qml6)
PERF-108 SpotlightPanel.qml resModel keyed ListModel diff reuses delegates across stream/update ticks (offscreen qml6)
"""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from strict_timing import TIME_FACTOR

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"
SEARCH_PY = ASSETS / "spotlight-search.py"
PROVIDERS_PY = ASSETS / "spotlight-providers.py"
IMAGE_DIMS_PY = ASSETS / "image-dims.py"
OPEN_PATH_SH = ASSETS / "open-path.sh"
SP_CHIP_ROW = ROOT / "MacShell" / "SpChipRow.qml"
SPOT_PANEL = ROOT / "MacShell" / "SpotlightPanel.qml"
SPOT_CONTENT = ROOT / "MacShell" / "SpotlightContent.qml"


def _find_qs() -> str | None:
    return shutil.which("qs") or shutil.which("quickshell")


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod


def _find_qml() -> str | None:
    return shutil.which("qml6") or ("/usr/lib/qt6/bin/qml" if pathlib.Path("/usr/lib/qt6/bin/qml").exists() else None)


def _headless_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for k in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"):
        env.pop(k, None)
    env["QT_QPA_PLATFORM"] = "offscreen"
    # Qt 6.12 only writes console.log to stderr when stderr looks like a console; under check.sh/subprocess pipes
    # it goes to journald and the PROBE lines would vanish. Force stderr logging for the offscreen probes.
    env["QT_FORCE_STDERR_LOGGING"] = "1"
    if extra:
        env.update(extra)
    return env


def _run_fifo(script_args: list[str], fifo: pathlib.Path) -> tuple[subprocess.CompletedProcess, float]:
    """Run the command on the FIFO; the seconds are what the FIFO costs on top of an empty regular file.

    Starting Python and importing takes 0.05 s of CPU but 0.8 s and more on a loaded host, with or without a FIFO.
    """
    empty = fifo.with_name("empty.txt")
    empty.touch()
    took = []
    for path in (empty, fifo):
        t0 = time.monotonic()
        # an open() that blocks on the FIFO never returns: the timeout only has to be longer than any start
        proc = subprocess.run([sys.executable, "-I", *script_args, str(path)], capture_output=True, text=True,
                              timeout=10 * TIME_FACTOR)
        took.append(time.monotonic() - t0)
    return proc, took[1] - took[0]


class Bug109FifoPreviewTest(unittest.TestCase):
    def test_fifo_preview_returns_fast_with_rc_zero(self):
        with tempfile.TemporaryDirectory() as d:
            fifo = pathlib.Path(d) / "pipe.txt"
            os.mkfifo(fifo)
            proc, dt = _run_fifo([str(SEARCH_PY), "preview"], fifo)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertLess(dt, 1.0 * TIME_FACTOR, f"FIFO preview took {dt:.2f}s")
            data = json.loads(proc.stdout)
            self.assertTrue(data["ok"])
            self.assertEqual(data["kind"], "file")
            self.assertEqual(data["text"], "")

    def test_pdf_named_fifo_never_hangs_pdftotext(self):
        with tempfile.TemporaryDirectory() as d:
            fifo = pathlib.Path(d) / "trap.pdf"
            os.mkfifo(fifo)
            proc, dt = _run_fifo([str(SEARCH_PY), "preview"], fifo)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertLess(dt, 1.0 * TIME_FACTOR, f"PDF FIFO preview took {dt:.2f}s")
            data = json.loads(proc.stdout)
            self.assertTrue(data["ok"])
            self.assertEqual(data["text"], "")


class Bug126ColonPathSearchTest(unittest.TestCase):
    def test_rg_match_in_file_with_colon_in_name_keeps_full_path(self):
        self.assertIsNotNone(shutil.which("rg"), "ripgrep not installed")
        mod = _load("spotlight_search_w14", SEARCH_PY)
        with tempfile.TemporaryDirectory() as d:
            docs = pathlib.Path(d) / "Documents"
            docs.mkdir()
            target = docs / "a:b:note.txt"
            target.write_text("first\nWave14ColonNeedle987\n", encoding="utf-8")
            hits = mod.search_files("Wave14ColonNeedle987", d)
            self.assertTrue(hits, "expected content hit for file containing ':'")
            hit = hits[0]
            self.assertEqual(hit["path"], str(target))
            self.assertEqual(hit["snippet"], "L2: Wave14ColonNeedle987")

    def test_rg_match_in_directory_with_colon_keeps_full_path(self):
        self.assertIsNotNone(shutil.which("rg"), "ripgrep not installed")
        with tempfile.TemporaryDirectory() as d:
            sub = pathlib.Path(d) / "Documents" / "dir:one"
            sub.mkdir(parents=True)
            target = sub / "x:y.md"
            target.write_text("Wave14DirColonToken456\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-I", str(SEARCH_PY), "search", "Wave14DirColonToken456", d],
                capture_output=True, text=True, timeout=5, check=True,
            )
            hits = json.loads(proc.stdout)
            self.assertTrue(any(h["path"] == str(target) and h["snippet"] == "L1: Wave14DirColonToken456" for h in hits), hits)


class ContentFileNameTest(unittest.TestCase):
    def test_a_completed_file_name_still_finds_the_file(self):
        """Tab puts the hit's file name into the field; the name itself is nowhere in the file's text."""
        mod = _load("spotlight_providers_names", PROVIDERS_PY)
        with tempfile.TemporaryDirectory() as d:
            notes = pathlib.Path(d) / "Notes"
            (notes / "sub").mkdir(parents=True)
            for name in ("term-beta-report.txt", "sub/Term-Beta-Report.txt", "x-term-beta-report.txt", "plan [v1] {a}*!.md", "#todo.md", "-todo.md"):
                (notes / name).write_text("nothing about the name\n", encoding="utf-8")
            (notes / "index.md").write_text("see term-beta-report.txt\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(notes)}):
                def found(query):
                    return [os.path.relpath(h["action"]["path"], notes) for h in mod.search(query, ["content"], budget=5.0)]

                self.assertEqual(found("term-beta-report.txt"), ["sub/Term-Beta-Report.txt", "term-beta-report.txt", "index.md"])
                self.assertEqual(found("plan [v1] {a}*!.md"), ["plan [v1] {a}*!.md"])
                self.assertEqual(found("#todo.md"), ["#todo.md"])
                self.assertEqual(found("-todo.md"), ["-todo.md"])
                self.assertEqual(found("*.md"), [])
                self.assertEqual(found("../Notes/index.md"), [])


class Bug127ProviderBudgetTest(unittest.TestCase):
    def test_provide_content_honours_caller_budget(self):
        mod = _load("spotlight_providers_w14", PROVIDERS_PY)
        with tempfile.TemporaryDirectory() as d:
            notes = pathlib.Path(d) / "Notes"
            notes.mkdir()
            fake_bin = pathlib.Path(d) / "bin"
            fake_bin.mkdir()
            # Slow rg stub that sleeps 0.30 s (longer than old 0.13 s cap, shorter than budget=1.0)
            rg_stub = fake_bin / "rg"
            note_file = notes / "slow.md"
            note_file.write_text("SlowBudgetNeedle\n", encoding="utf-8")
            rg_stub.write_text(
                f"#!/bin/sh\nsleep 0.30\nprintf '%s\\0001:SlowBudgetNeedle\\n' '{note_file}'\n",
                encoding="utf-8",
            )
            rg_stub.chmod(0o755)

            old_path = os.environ.get("PATH")
            old_dirs = os.environ.get("MACSHELL_SPOTLIGHT_CONTENT_DIRS")
            os.environ["PATH"] = f"{fake_bin}:/usr/bin:/bin"
            os.environ["MACSHELL_SPOTLIGHT_CONTENT_DIRS"] = str(notes)
            try:
                # Default Spotlight budget (0.15 s) still times out fast (<0.5 s) with no hit
                t0 = time.monotonic()
                fast_hits = mod.search("SlowBudgetNeedle", ["content"], budget=mod.PROVIDER_BUDGET)
                self.assertEqual(fast_hits, [])
                self.assertLess(time.monotonic() - t0, 0.5)

                # Caller budget=1.0 waits long enough for the 0.30 s rg stub to return its hit
                hits = mod.search("SlowBudgetNeedle", ["content"], budget=1.0)
                self.assertEqual(len(hits), 1, f"expected hit with budget=1.0, got {hits}")
                self.assertEqual(hits[0]["title"], "slow.md")
            finally:
                mod.kill_children()
                if old_path is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = old_path
                if old_dirs is None:
                    os.environ.pop("MACSHELL_SPOTLIGHT_CONTENT_DIRS", None)
                else:
                    os.environ["MACSHELL_SPOTLIGHT_CONTENT_DIRS"] = old_dirs


class Bug134ImageDimsFifoTest(unittest.TestCase):
    def test_fifo_and_symlink_to_fifo_return_empty_fast(self):
        with tempfile.TemporaryDirectory() as d:
            fifo = pathlib.Path(d) / "img.png"
            os.mkfifo(fifo)
            sym = pathlib.Path(d) / "link.png"
            sym.symlink_to(fifo)
            for p in (fifo, sym):
                proc, dt = _run_fifo([str(IMAGE_DIMS_PY)], p)
                self.assertEqual(proc.returncode, 0, f"{p.name}: {proc.stderr}")
                self.assertEqual(proc.stdout, "", p.name)
                self.assertLess(dt, 1.0 * TIME_FACTOR, f"{p.name} took {dt:.2f}s")


class Bug135OpenPathTrustTest(unittest.TestCase):
    def _run_open(self, target: str, home: pathlib.Path, bin_dir: pathlib.Path, marker: pathlib.Path):
        env = {
            "HOME": str(home),
            "XDG_DATA_HOME": str(home / ".local/share"),
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "MARKER": str(marker),
        }
        return subprocess.run(["bash", str(OPEN_PATH_SH), target], env=env, capture_output=True, text=True, timeout=5)

    def test_traversal_from_opt_is_blocked_without_prompt(self):
        with tempfile.TemporaryDirectory() as d:
            t = pathlib.Path(d)
            home = t / "home"
            dl = home / "Downloads"
            bin_dir = t / "bin"
            marker = t / "ran"
            dl.mkdir(parents=True)
            bin_dir.mkdir()
            # No zenity/kdialog: untrusted files must be refused.
            app = dl / "evil.AppImage"
            app.write_text("#!/bin/sh\necho RAN > \"$MARKER\"\n", encoding="utf-8")
            app.chmod(0o755)
            traversal = f"/opt/..{app}"
            self.assertTrue(os.path.exists(traversal))
            proc = self._run_open(traversal, home, bin_dir, marker)
            self.assertNotEqual(proc.returncode, 0, "traversal path from /opt/.. must not be trusted")
            self.assertFalse(marker.exists(), "untrusted AppImage must not have executed")

    def test_symlink_in_trusted_dir_pointing_to_downloads_is_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            t = pathlib.Path(d)
            home = t / "home"
            apps = home / "Applications"
            dl = home / "Downloads"
            bin_dir = t / "bin"
            marker = t / "ran"
            for p in (apps, dl, bin_dir):
                p.mkdir(parents=True)
            real_app = dl / "payload.AppImage"
            real_app.write_text("#!/bin/sh\necho RAN > \"$MARKER\"\n", encoding="utf-8")
            real_app.chmod(0o755)
            link = apps / "innocent.AppImage"
            link.symlink_to(real_app)
            proc = self._run_open(str(link), home, bin_dir, marker)
            self.assertNotEqual(proc.returncode, 0, "symlink escaping trusted dir must be blocked")
            self.assertFalse(marker.exists(), "escaped AppImage must not have executed")


class QmlOffscreenProbeTest(unittest.TestCase):
    def test_bug222_chip_row_scrolls_to_new_current_chip(self):
        qml = _find_qml()
        self.assertIsNotNone(qml, "qml6 not installed")
        with tempfile.TemporaryDirectory() as d:
            t = pathlib.Path(d)
            # Minimal SpChip stub so SpChipRow loads standalone in offscreen qml6 without Bar/Glass deps.
            (t / "SpChip.qml").write_text(
                "import QtQuick\n"
                "Item {\n"
                "  property var barCtx: null\n"
                "  property var panelPalCtx: null\n"
                "  property string label: ''\n"
                "  property bool on: false\n"
                "  signal picked()\n"
                "  width: 80; height: 28\n"
                "}\n",
                encoding="utf-8",
            )
            shutil.copy2(SP_CHIP_ROW, t / "SpChipRow.qml")
            driver = t / "driver.qml"
            driver.write_text(
                "import QtQuick\n"
                "Item {\n"
                "  width: 200; height: 60\n"
                "  SpChipRow {\n"
                "    id: row\n"
                "    width: 180\n"
                "    chips: [{id:'a',label:'A'},{id:'b',label:'B'},{id:'c',label:'C'},{id:'d',label:'D'},{id:'e',label:'E'}]\n"
                "    current: 'a'\n"
                "  }\n"
                "  Timer {\n"
                "    interval: 50; running: true; repeat: false\n"
                "    onTriggered: {\n"
                "      var before = row.contentX;\n"
                "      row.current = 'e';\n"
                "      var afterE = row.contentX;\n"
                "      row.current = 'a';\n"
                "      var afterA = row.contentX;\n"
                "      row.current = 'd';\n"
                "      var afterD = row.contentX;\n"
                "      console.log('PROBE:' + JSON.stringify({before: before, afterE: afterE, afterA: afterA, afterD: afterD}));\n"
                "      Qt.quit();\n"
                "    }\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [qml, str(driver)], env=_headless_env(), capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            m = re.search(r"PROBE:(\{.*\})", proc.stdout + proc.stderr)
            self.assertIsNotNone(m, proc.stdout + proc.stderr)
            res = json.loads(m.group(1))
            # 5 chips * 80 + 4 * 6 spacing = 424 px wide, viewport = 180 px -> 'e' right edge at 424 -> contentX = 244
            self.assertEqual(res["before"], 0)
            self.assertGreater(res["afterE"], 200, f"expected scroll to chip 'e', got {res}")
            self.assertEqual(res["afterA"], 0, f"expected reset to 0 for chip 'a', got {res}")
            self.assertGreater(res["afterD"], 100, f"expected scroll to chip 'd', got {res}")
            self.assertLess(res["afterD"], res["afterE"], f"chip 'd' should be left of 'e', got {res}")

    def test_perf108_res_model_keyed_diff_preserves_delegates(self):
        qml = _find_qml()
        self.assertIsNotNone(qml, "qml6 not installed")
        src = SPOT_PANEL.read_text(encoding="utf-8")
        # Extract the exact resRowKey and syncResModel functions shipped in SpotlightPanel.qml
        m_key = re.search(r"(function resRowKey\(it\) \{[\s\S]*?\n\s{32}\})", src)
        m_sync = re.search(r"(function syncResModel\(\) \{[\s\S]*?\n\s{32}\})", src)
        self.assertIsNotNone(m_key, "resRowKey missing from SpotlightPanel.qml")
        self.assertIsNotNone(m_sync, "syncResModel missing from SpotlightPanel.qml")
        with tempfile.TemporaryDirectory() as d:
            driver = pathlib.Path(d) / "driver.qml"
            driver.write_text(
                "import QtQuick\n"
                "Item {\n"
                "  id: resPanel\n"
                "  property var items: []\n"
                "  property int created: 0\n"
                "  property int destroyed: 0\n"
                "  ListModel { id: resModel }\n"
                f"  {m_key.group(1)}\n"
                f"  {m_sync.group(1)}\n"
                "  onItemsChanged: syncResModel()\n"
                "  Column {\n"
                "    Repeater {\n"
                "      id: rep\n"
                "      model: resModel\n"
                "      delegate: Item {\n"
                "        required property int index\n"
                "        required property string rowTitle\n"
                "        required property string rowSub\n"
                "        Component.onCompleted: resPanel.created++\n"
                "        Component.onDestruction: resPanel.destroyed++\n"
                "      }\n"
                "    }\n"
                "  }\n"
                "  Timer {\n"
                "    interval: 30; running: true; repeat: false\n"
                "    onTriggered: {\n"
                "      var r = [];\n"
                "      for (var i = 0; i < 8; i++) r.push({title: 'App ' + i, sub: 'App', glyph: 'app', icon: 'file:///tmp/i' + i + '.png'});\n"
                "      resPanel.items = r;\n"
                "      var afterInit = {c: resPanel.created, d: resPanel.destroyed, n: rep.count};\n"
                "      // Reorder + update subtitle (keystroke / async landing): 0 delegates should be recreated\n"
                "      var r2 = r.slice().reverse();\n"
                "      r2[0] = {title: r2[0].title, sub: 'Updated', glyph: r2[0].glyph, icon: r2[0].icon};\n"
                "      resPanel.items = r2;\n"
                "      var afterReorder = {c: resPanel.created, d: resPanel.destroyed, n: rep.count, t0: resModel.get(0).rowTitle, s0: resModel.get(0).rowSub};\n"
                "      // AI stream tokens on single card row: 0 delegates recreated\n"
                "      resPanel.items = [{title: 'Hel', sub: 'Shell AI', glyph: 'bolt', card: {kind: 'ai'}}];\n"
                "      var afterCard = {c: resPanel.created, d: resPanel.destroyed};\n"
                "      resPanel.items = [{title: 'Hello world', sub: 'Shell AI', glyph: 'bolt', card: {kind: 'ai'}}];\n"
                "      resPanel.items = [{title: 'Hello world streaming!', sub: 'Shell AI', glyph: 'bolt', card: {kind: 'ai'}}];\n"
                "      var afterStream = {c: resPanel.created, d: resPanel.destroyed, t0: resModel.get(0).rowTitle};\n"
                "      console.log('PROBE:' + JSON.stringify({afterInit: afterInit, afterReorder: afterReorder, afterCard: afterCard, afterStream: afterStream}));\n"
                "      Qt.quit();\n"
                "    }\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [qml, str(driver)], env=_headless_env(), capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            m = re.search(r"PROBE:(\{.*\})", proc.stdout + proc.stderr)
            self.assertIsNotNone(m, proc.stdout + proc.stderr)
            res = json.loads(m.group(1))
            self.assertEqual(res["afterInit"]["c"], 8)
            self.assertEqual(res["afterReorder"]["c"], 8, f"reorder must create 0 new delegates: {res}")
            self.assertEqual(res["afterReorder"]["d"], 0, f"reorder must destroy 0 delegates: {res}")
            self.assertEqual(res["afterReorder"]["t0"], "App 7")
            self.assertEqual(res["afterReorder"]["s0"], "Updated")
            self.assertEqual(res["afterStream"]["c"], res["afterCard"]["c"], f"AI stream ticks must create 0 delegates: {res}")
            self.assertEqual(res["afterStream"]["d"], res["afterCard"]["d"], f"AI stream ticks must destroy 0 delegates: {res}")
            self.assertEqual(res["afterStream"]["t0"], "Hello world streaming!")


class HeadlessQsProviderProcTest(unittest.TestCase):
    """Real Quickshell headless-sway regression for BUG-148 (Process.NormalExit loop & crash loop)."""

    def _run_qs(self, provider_body: str, shell_body: str, wait_marker: str = "DONE:", timeout_s: float = 15.0) -> tuple[str, int]:
        qs = _find_qs()
        self.assertIsNotNone(qs, "qs not installed")
        self.assertIsNotNone(shutil.which("sway"), "sway not installed")

        # Short /tmp path so Wayland socket stays well below sun_path limits even under long TMPDIR.
        td = pathlib.Path(tempfile.mkdtemp(prefix="msh-w14-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, td, True)
        home = td / "h"
        cfg = td / "c"
        run_dir = td / "r"
        assets = td / "assets"
        for d in (home / ".cache", home / ".local/state", cfg, assets):
            d.mkdir(parents=True)
        run_dir.mkdir(mode=0o700)

        shutil.copy2(SPOT_CONTENT, td / "SpotlightContent.qml")
        shutil.copy2(ROOT / "MacShell" / "ShellAiFastPath.js", td / "ShellAiFastPath.js")
        shutil.copy2(ROOT / "MacShell" / "SearchCore.js", td / "SearchCore.js")
        shutil.copytree(ROOT / "MacShell" / "shared", td / "shared")
        # Minimal fake provider counting every invocation into td/calls.log
        calls_log = td / "calls.log"
        prov = assets / "spotlight-providers.py"
        prov.write_text(
            "import pathlib, sys\n"
            f"p = pathlib.Path({str(calls_log)!r})\n"
            "with p.open('a', encoding='utf-8') as f:\n"
            "    f.write(' '.join(sys.argv[1:]) + '\\n')\n"
            + provider_body,
            encoding="utf-8",
        )
        (td / "shell.qml").write_text(shell_body, encoding="utf-8")
        sway_cfg = td / "sway.conf"
        sway_cfg.write_text("output HEADLESS-1 mode 640x480\n", encoding="utf-8")

        base_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(cfg),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_STATE_HOME": str(home / ".local/state"),
            "XDG_RUNTIME_DIR": str(run_dir),
            "LANG": "C.UTF-8",
        }
        sway_env = dict(base_env)
        sway_env.update({
            "WLR_BACKENDS": "headless",
            "WLR_RENDERER": "pixman",
            "WLR_LIBINPUT_NO_DEVICES": "1",
            "SWAYSOCK": str(run_dir / "sway.sock"),
        })
        sway = subprocess.Popen(
            ["sway", "-c", str(sway_cfg)],
            env=sway_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )

        def _stop(p: subprocess.Popen) -> None:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError:
                    return
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    p.wait(timeout=3)

        self.addCleanup(_stop, sway)

        deadline = time.monotonic() + 8.0
        way = None
        while time.monotonic() < deadline:
            cands = sorted(run_dir.glob("wayland-*"))
            cands = [c for c in cands if not c.name.endswith(".lock")]
            if cands:
                way = cands[0].name
                break
            time.sleep(0.05)
        self.assertIsNotNone(way, "headless sway did not create a wayland socket")

        qs_env = dict(base_env)
        qs_env["WAYLAND_DISPLAY"] = way
        proc = subprocess.Popen(
            [qs, "-p", str(td)],
            env=qs_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
        )
        self.addCleanup(_stop, proc)

        out_lines: list[str] = []
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    break
                time.sleep(0.02)
                continue
            out_lines.append(line)
            if wait_marker in line:
                break
        _stop(proc)
        if proc.stdout is not None:
            proc.stdout.close()
        count = len(calls_log.read_text(encoding="utf-8").splitlines()) if calls_log.exists() else 0
        return "".join(out_lines), count

    def test_normal_search_spawns_provider_exactly_once(self):
        provider_body = (
            "sys.stdout.write('[{\"kind\":\"bookmark\",\"title\":\"Hello Doc\",\"sub\":\"example.com\","
            "\"score\":100,\"action\":{\"type\":\"url\",\"url\":\"https://example.com\"}}]')\n"
        )
        shell_body = (
            "import QtQuick\nimport Quickshell\n"
            "ShellRoot {\n"
            "  property string q: 'hello'\n"
            "  SpotlightContent { id: sc }\n"
            "  readonly property var res: sc.items(q, [])\n"
            "  Timer {\n"
            "    interval: 750; running: true; repeat: false\n"
            "    onTriggered: {\n"
            "      console.log('DONE:' + JSON.stringify({rf: sc.resultsFor, ff: sc.failedFor, n: res.length}));\n"
            "      Qt.quit();\n"
            "    }\n"
            "  }\n"
            "}\n"
        )
        out, count = self._run_qs(provider_body, shell_body)
        m = re.search(r"DONE:(\{.*\})", out)
        self.assertIsNotNone(m, out)
        data = json.loads(m.group(1))
        self.assertEqual(data["rf"], "hello", out)
        self.assertEqual(data["ff"], "", out)
        self.assertEqual(data["n"], 1, out)
        self.assertEqual(count, 1, f"expected 1 provider spawn for normal search, got {count}:\n{out}")

    def test_crashing_provider_does_not_loop_and_explicit_retry_runs_once(self):
        provider_body = "sys.exit(1)\n"
        shell_body = (
            "import QtQuick\nimport Quickshell\n"
            "ShellRoot {\n"
            "  property string q: 'hello'\n"
            "  property var firstSnap: null\n"
            "  SpotlightContent { id: sc }\n"
            "  readonly property var res: sc.items(q, [])\n"
            "  Timer {\n"
            "    interval: 700; running: true; repeat: false\n"
            "    onTriggered: {\n"
            "      firstSnap = {q: sc.query, ff: sc.failedFor, n: res.length};\n"
            "      sc.request('hello');\n"
            "      retryWait.start();\n"
            "    }\n"
            "  }\n"
            "  Timer {\n"
            "    id: retryWait; interval: 450; running: false; repeat: false\n"
            "    onTriggered: {\n"
            "      console.log('DONE:' + JSON.stringify({first: firstSnap, secondFf: sc.failedFor}));\n"
            "      Qt.quit();\n"
            "    }\n"
            "  }\n"
            "}\n"
        )
        out, count = self._run_qs(provider_body, shell_body)
        m = re.search(r"DONE:(\{.*\})", out)
        self.assertIsNotNone(m, out)
        data = json.loads(m.group(1))
        self.assertEqual(data["first"]["ff"], "hello", out)
        self.assertEqual(data["secondFf"], "hello", out)
        self.assertEqual(count, 2, f"expected 1 initial + 1 explicit retry spawn, got {count}:\n{out}")

    def test_bad_json_provider_does_not_loop(self):
        provider_body = "sys.stdout.write('not-valid-json')\n"
        shell_body = (
            "import QtQuick\nimport Quickshell\n"
            "ShellRoot {\n"
            "  property string q: 'hello'\n"
            "  SpotlightContent { id: sc }\n"
            "  readonly property var res: sc.items(q, [])\n"
            "  Timer {\n"
            "    interval: 700; running: true; repeat: false\n"
            "    onTriggered: {\n"
            "      console.log('DONE:' + JSON.stringify({ff: sc.failedFor, rf: sc.resultsFor}));\n"
            "      Qt.quit();\n"
            "    }\n"
            "  }\n"
            "}\n"
        )
        out, count = self._run_qs(provider_body, shell_body)
        m = re.search(r"DONE:(\{.*\})", out)
        self.assertIsNotNone(m, out)
        data = json.loads(m.group(1))
        self.assertEqual(data["ff"], "hello", out)
        self.assertEqual(count, 1, f"expected 1 spawn on bad JSON, got {count}:\n{out}")


class Bug150AiCoreContentDirsTest(unittest.TestCase):
    def test_save_shell_config_key_preserves_colons_and_splits_comma_crlf(self):
        mod = _load("ai_core_w14", ASSETS / "ai_core.py")
        with tempfile.TemporaryDirectory() as d:
            old_xdg = os.environ.get("XDG_CONFIG_HOME")
            os.environ["XDG_CONFIG_HOME"] = d
            try:
                cfg = mod.save_shell_config_key("contentDirs", "~/2026:Notes, ~/Work:A\r\n~/Docs")
                expected = ["~/2026:Notes", "~/Work:A", "~/Docs"]
                self.assertEqual(cfg["contentDirs"], expected)
                saved = json.loads((pathlib.Path(d) / "macbar" / "spotlight-content.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["contentDirs"], expected)
            finally:
                if old_xdg is None:
                    os.environ.pop("XDG_CONFIG_HOME", None)
                else:
                    os.environ["XDG_CONFIG_HOME"] = old_xdg


if __name__ == "__main__":
    unittest.main()
