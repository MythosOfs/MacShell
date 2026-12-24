"""R3-Wave 2 regression suite:
- R3-BUG-004: MacBar video->video wallpaper switch resets wallPaused & restarts coverDelay
- R3-PERF-007: ExtraWidgets.qml uses sharedHub with screencast-filtered standalone fallback
- Allowlist reduction: 116 -> 95 (<= 95, 0 entries added, 21 removed)
- PathSvg.path mutation counterexamples: FileView/Socket/Loader stay strictly RED
- R3-PERF-003: qml_audit binary cache hit (0 compiler calls) & invalidation on source-hash change
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import test_repo_invariants as tri  # noqa: E402


def _extract_qml_block(src: str, anchor: str) -> str:
    idx = src.index(anchor)
    open_brace = src.index("{", idx + len(anchor))
    depth = 0
    for i in range(open_brace, len(src)):
        ch = src[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[open_brace + 1 : i]
    raise AssertionError(f"unbalanced braces after {anchor!r}")


class TestR3Wave2QmlSourceChecks(unittest.TestCase):
    def test_r3_bug004_video_to_video_resets_wallpaused_and_restarts_cover_delay(self) -> None:
        bar = (ROOT / "MacShell" / "MacBar.qml").read_text(encoding="utf-8")
        m = re.search(r"^\s*onWallpaperVideoChanged:\s*\{([^\n]+)\}", bar, re.MULTILINE)
        self.assertIsNotNone(m, "MacBar.qml missing block onWallpaperVideoChanged handler")
        handler_body = m.group(1)
        self.assertIn("glassProxyEnsure()", handler_body)
        self.assertIn("wallPaused = ({})", handler_body)
        self.assertIn("if (videoWall) coverDelay.restart()", handler_body)

        apply_body = _extract_qml_block(bar, "function applyCoverageResult(res)")
        js = f"""
const assert = require("node:assert/strict");
const execs = [];
let proxyCalls = 0, delayRestarts = 0;
const Quickshell = {{ execDetached(cmd) {{ execs.push(cmd); }} }};
const root = {{
    screenFullscreen: {{}},
    screenCovered: {{ "DP-1": true }},
    wallPaused: {{ "DP-1": true }},
    videoWall: true,
    wallPauseScript: "/bin/wallpause",
    glassProxyEnsure() {{ proxyCalls++; }},
}};
const coverDelay = {{ restart() {{ delayRestarts++; }} }};
const onWallpaperVideoChanged = new Function("root", "coverDelay",
    "with (root) {{ " + {json.dumps(handler_body)} + " }}");
const applyCoverageResult = new Function("res", "root", "Quickshell", {json.dumps(apply_body)});

// Video A -> Video B while DP-1 is already covered (videoWall stays true)
onWallpaperVideoChanged(root, coverDelay);
assert.equal(proxyCalls, 1);
assert.deepEqual(root.wallPaused, {{}}, "wallPaused must reset on video->video switch");
assert.equal(delayRestarts, 1, "coverDelay must restart when videoWall is true");

// Subsequent coverage check must re-send pause for Video B
applyCoverageResult({{ covered: {{ "DP-1": true }}, fullscreen: {{}} }}, root, Quickshell);
assert.deepEqual(execs, [["/bin/wallpause", "DP-1", "pause"]]);
assert.deepEqual(root.wallPaused, {{ "DP-1": true }});

// Switching to a still image (videoWall = false) resets wallPaused without restarting coverDelay
root.videoWall = false;
onWallpaperVideoChanged(root, coverDelay);
assert.deepEqual(root.wallPaused, {{}});
assert.equal(delayRestarts, 1, "coverDelay must not restart when videoWall is false");
"""
        proc = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, f"node R3-BUG-004 check failed:\n{proc.stderr}\n{proc.stdout}")

    def test_r3_perf007_extrawidgets_uses_shared_hub_with_screencast_filtered_fallback(self) -> None:
        ew = (ROOT / "MacShell" / "ExtraWidgets.qml").read_text(encoding="utf-8")
        self.assertIn("readonly property bool hasHyprHub: !!(hub && hub.hyprRawEvent)", ew)
        self.assertIn("target: root.hasHyprHub ? root.hub : null", ew)
        self.assertIn("function onHyprRawEvent(name, data)", ew)
        self.assertIn("target: root.hasHyprHub ? null : Hyprland", ew)
        self.assertNotRegex(ew, r"Connections\s*\{\s*target:\s*Hyprland\b")

        handle_body = _extract_qml_block(ew, "function handleTypingHyprEvent(name)")
        fallback_start = ew.index("target: root.hasHyprHub ? null : Hyprland")
        fallback_raw = _extract_qml_block(ew[fallback_start:], "function onRawEvent(event)")
        sc_pos = fallback_raw.find("screencast")
        call_pos = fallback_raw.find("handleTypingHyprEvent")
        self.assertTrue(0 <= sc_pos < call_pos, "standalone fallback must drop screencast/screencastv2 first")

        js = f"""
const assert = require("node:assert/strict");
let cancels = 0;
const root = {{
    typing: true,
    cancelTyping() {{ cancels++; this.typing = false; }},
    handleTypingHyprEvent: null,
}};
const handleFn = new Function("name", "root", {json.dumps(handle_body)});
root.handleTypingHyprEvent = (name) => handleFn(name, root);
const fallbackRaw = new Function("event", "root", {json.dumps(fallback_raw)});

// Screencast events are filtered out before waking typing handler
fallbackRaw({{ name: "screencast" }}, root);
fallbackRaw({{ name: "screencastv2" }}, root);
fallbackRaw({{ name: "activewindow" }}, root);
assert.equal(cancels, 0);
assert.equal(root.typing, true);

// Workspace/window focus change cancels typing
for (const ev of ["workspacev2", "activewindowv2", "activespecialv2"]) {{
    root.typing = true;
    cancels = 0;
    fallbackRaw({{ name: ev }}, root);
    assert.equal(cancels, 1, ev + " must cancel typing");
    // Already not typing -> no-op
    fallbackRaw({{ name: ev }}, root);
    assert.equal(cancels, 1);
}}
"""
        proc = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, f"node R3-PERF-007 check failed:\n{proc.stderr}\n{proc.stdout}")

    def test_allowlist_reduced_to_at_most_95_with_zero_additions(self) -> None:
        entries = json.loads(tri.ALLOWLIST_PATH.read_text(encoding="utf-8"))
        self.assertLessEqual(len(entries), 72, f"expected <= 72 allowlist entries, got {len(entries)}")
        self.assertEqual(len(entries), tri.EXPECTED_ALLOWLIST_COUNT)
        lines, counts = tri.load_and_validate_allowlist(tri.ALLOWLIST_PATH, check_pinned_integrity=True)
        self.assertEqual(len(lines), len(entries))
        self.assertEqual(len(counts), len(entries))

        # Verify PathSvg.path entries are completely gone
        for e in entries:
            self.assertFalse(
                e["object_type"] == "PathSvg" and e["property"] == "path",
                f"unexpected PathSvg.path allowlist entry still present: {e}",
            )

        # If base commit f8249c405b15597105448e89923b6c5e045b9a96 is in git, verify net removal >= 21, total <= 75,
        # and only the 3 R5-Wave 3 internal wrapper property renames (source -> iconUrl/mediaUrl) differ in hash.
        self.assertLessEqual(len(entries), 72, f"expected <= 72 allowlist entries after R6-Wave 5, got {len(entries)}")
        base_rev = "f8249c405b15597105448e89923b6c5e045b9a96:tests/qml_ast_allowlist.json"
        g = subprocess.run(["git", "show", base_rev], cwd=ROOT, capture_output=True, text=True, timeout=15)
        if g.returncode == 0:
            base_entries = json.loads(g.stdout)
            key_of = lambda e: (
                e["file"], e["object_type"], e["enclosing_scope"], e["scope_sha256"],
                e["target_type"], e["kind"], e["property"], e["expr_sha256"], e["rhs_deps_sha256"],
            )
            allowed_changes = {
                ("MacShell/DesktopIcon.qml", "Image", "source"),
                ("MacShell/GifWidget.qml", "AnimatedImage", "source"),
                ("MacShell/ImageWidget.qml", "Image", "source"),
                ("MacShell/MacBarScreen.qml", "Image", "source"),
                ("MacShell/SettingsPaneDock.qml", "Image", "source"),
                ("MacShell/SettingsControls.qml", "Image", "source"),
            }
            base_keys = {key_of(e) for e in base_entries}
            cur_keys = {key_of(e) for e in entries}
            # an entry that moved with its code into another file: every hash must still be the reviewed one
            moved_from = {"MacShell/BarTray.qml": "MacShell/MacBar.qml"}
            added = {k for k in cur_keys - base_keys if (moved_from.get(k[0]), *k[1:]) not in base_keys}
            # item 725: the entry stub loads its own ShellMain.qml by file: URL (Qt's QML disk cache); exactly this expression
            entry_stub = {k for k in added if (k[0], k[1], k[6], k[7]) == (
                "MacShell/shell.qml", "Loader", "source", "875bd0659b57e2b2657d9d86aa423ec20691483e0074b1ad1141a0c1e5a9dd8d")}
            self.assertLessEqual(len(entry_stub), 1)
            added -= entry_stub
            # item 879: MacBar.qml's status socket (path: root.txSockPath) moved into the lazy backend; exactly this expression, one for one
            tx_socket = {k for k in added if (k[0], k[1], k[6], k[7]) == (
                "MacShell/MacBarTranscribeBackend.qml", "Socket", "path", "db10117fbb9ebd5a11675d6c9c85197368ed191039baabd326ef72590afaf61a")}
            self.assertLessEqual(len(tx_socket), 1)
            if tx_socket:
                self.assertFalse([k for k in cur_keys if k[:2] == ("MacShell/MacBar.qml", "Socket")])
            added -= tx_socket
            unexpected = {k for k in added if (k[0], k[1], k[6]) not in allowed_changes}
            removed = base_keys - cur_keys
            self.assertEqual(unexpected, set(), f"allowlist has unexpected additions: {unexpected}")
            self.assertLessEqual(len(added), len(allowed_changes), f"unexpected extra changes: {added}")
            self.assertGreaterEqual(len(base_entries) - len(entries), 21, f"expected >= 21 removed (116-> <=75), removed={len(removed)}")


class TestR3Wave2QmlAuditBinary(unittest.TestCase):
    def test_pathsvg_path_mutation_counterexamples_stay_red(self) -> None:
        with tempfile.TemporaryDirectory(prefix="r3-w2-pathsvg-") as td_s:
            td = Path(td_s)
            bin_path = tri._compile_qml_audit(td)
            sinks_tsv = tri._write_sinks_tsv(td, tri.derive_qml_sinks_inventory())
            empty_tsv = td / "empty.tsv"
            empty_tsv.write_text("", encoding="utf-8")
            mod_root = td / "MacShell"
            mod_root.mkdir(parents=True)

            def audit(name: str, src: str) -> subprocess.CompletedProcess[str]:
                p = mod_root / name
                p.write_text(src, encoding="utf-8")
                return subprocess.run(
                    [
                        str(bin_path), "--ast", str(mod_root.resolve()), "MacLock",
                        str(td.resolve()), str(sinks_tsv), str(empty_tsv), str(p.resolve()),
                    ],
                    capture_output=True, text=True, timeout=30,
                )

            ok = audit(
                "ok_pathsvg.qml",
                'import QtQuick\nimport QtQuick.Shapes\nItem { property string d: "M 0 0 L 5 5"; Shape { ShapePath { PathSvg { path: d } } } }\n',
            )
            self.assertEqual(ok.returncode, 0, f"PathSvg.path positive control failed:\n{ok.stdout}\n{ok.stderr}")

            red_cases = [
                ("bad_fileview.qml", 'import QtQuick\nimport Quickshell.Io\nItem { property string p: "/etc/passwd"; FileView { path: p } }\n'),
                ("bad_socket.qml", 'import QtQuick\nimport Quickshell.Io\nItem { property string p: "/tmp/a.sock"; Socket { path: p } }\n'),
                ("bad_loader.qml", 'import QtQuick\nItem { property string u: "../MacLock/shell.qml"; Loader { source: u } }\n'),
                ("bad_pathsvg_qml_lit.qml", 'import QtQuick\nimport QtQuick.Shapes\nShape { ShapePath { PathSvg { path: "../MacLock/shell.qml" } } }\n'),
                ("bad_pathsvg_resolved.qml", 'import QtQuick\nimport QtQuick.Shapes\nShape { ShapePath { PathSvg { path: Qt.resolvedUrl("../MacLock/shell.qml") } } }\n'),
            ]
            for name, src in red_cases:
                with self.subTest(case=name):
                    r = audit(name, src)
                    self.assertEqual(r.returncode, 1, f"{name} was falsely GREEN!\nstdout={r.stdout}\nstderr={r.stderr}")
                    self.assertIn("VIOLATION\t", r.stdout)

    def test_qml_audit_binary_cache_hit_and_source_hash_invalidation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="r3-w2-cache-") as td_s:
            root_td = Path(td_s)
            cache_dir = root_td / "cache"
            td1 = root_td / "build1"
            td2 = root_td / "build2"
            td3 = root_td / "build3"
            for d in (td1, td2, td3):
                d.mkdir()

            # Prime toolchain metadata once so subprocess spy checks only compile/moc calls
            key1 = tri._qml_audit_cache_key()
            nocache = os.environ.get("MACSHELL_CHECK_NOCACHE", "").strip() == "1"
            if not nocache:
                # Reuse the shared persistent qml_audit binary instead of recompiling 2k lines of Qt6 C++ every run.
                shared_bin = tri._compile_qml_audit(td1)
                cache_dir.mkdir(parents=True, exist_ok=True)
                seeded = cache_dir / f"qml_audit-{key1}.bin"
                try:
                    os.link(shared_bin, seeded)
                except OSError:
                    shutil.copy2(shared_bin, seeded)
            bin1 = tri._compile_qml_audit(td1, cache_dir=cache_dir)
            self.assertTrue(bin1.is_file())
            self.assertEqual(bin1, cache_dir / f"qml_audit-{key1}.bin")
            self.assertEqual(list(cache_dir.glob("*.tmp")), [], "atomic rename must leave no .tmp files")
            ino1 = bin1.stat().st_ino

            # Warm cache hit must NOT invoke g++ or moc
            real_run = subprocess.run

            def forbid_compile(cmd, *args, **kwargs):
                if cmd and cmd[0] in ("g++", "/usr/lib/qt6/moc"):
                    raise AssertionError(f"cache hit unexpectedly invoked compiler: {cmd[:4]}")
                return real_run(cmd, *args, **kwargs)

            with mock.patch.object(tri.subprocess, "run", side_effect=forbid_compile):
                bin2 = tri._compile_qml_audit(td2, cache_dir=cache_dir)
            self.assertEqual(bin2, bin1)
            self.assertEqual(bin2.stat().st_ino, ino1)

            # Mutated QML_AUDIT_CPP must produce a different hash; compiling a distinct probe triggers a fresh g++ build
            mutated_full_cpp = tri.QML_AUDIT_CPP + "\n// r3-wave2 cache invalidation probe\n"
            self.assertNotEqual(tri._qml_audit_cache_key(cpp_src=mutated_full_cpp), key1)
            probe_cpp = '#include "stub_wlr.h"\nint main() { return 0; }\n'
            key2 = tri._qml_audit_cache_key(cpp_src=probe_cpp)
            self.assertNotEqual(key2, key1)
            compile_calls: list[str] = []

            def track_compile(cmd, *args, **kwargs):
                if cmd and cmd[0] == "g++":
                    compile_calls.append(cmd[0])
                return real_run(cmd, *args, **kwargs)

            with mock.patch.object(tri.subprocess, "run", side_effect=track_compile):
                bin3 = tri._compile_qml_audit(td3, cache_dir=cache_dir, cpp_src=probe_cpp)
            self.assertEqual(compile_calls, ["g++"], "source hash change must trigger fresh g++ compile")
            self.assertEqual(bin3, cache_dir / f"qml_audit-{key2}.bin")
            self.assertNotEqual(bin3, bin1)
            self.assertTrue(bin3.is_file())
            self.assertEqual(list(cache_dir.glob("*.tmp")), [])
            self.assertEqual(real_run([str(bin3)], capture_output=True, timeout=15).returncode, 0)


if __name__ == "__main__":
    unittest.main()
