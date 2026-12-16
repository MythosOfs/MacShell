#!/usr/bin/env python3
"""Headless QML runtime smoke for MacShell through a stubbed Quickshell module."""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "qml_runtime"
HARNESS = r"""
import QtQuick
import "__MACSHELL__"
Window {
    visible: true
    width: 100
    height: 100
    MacDock { id: dock; anchors.fill: parent }
    Timer { interval: 200; running: true; onTriggered: { dock.settingsReady = true; dock.glassState = "ready"; arm.start(); } }
    Timer {
        id: arm
        interval: 250
        running: false
        onTriggered: {
            var seen = 0, timers = 0, dockFns = 0, foundTimers = [], foundModels = [];
            function walk(o, d) {
                if (!o || d > 14 || seen > 8000) return;
                seen++;
                try {
                    if (o.interval !== undefined && typeof o.triggered === "function" && o.triggered !== undefined && typeof o.running === "boolean") {
                        timers++;
                        foundTimers.push(o);
                    }
                    if (typeof o.append === "function" && typeof o.remove === "function" && typeof o.get === "function" && o.count !== undefined) {
                        foundModels.push(o);
                    }
                    if (typeof o.dockItemAt === "function") {
                        dockFns++;
                        try { o.dockItemAt(0); } catch (e) { console.log("DOCK_THROW", e); }
                    }
                } catch (e) {}
                var lists = [];
                try { if (o.children) lists.push(o.children); } catch (e) {}
                try { if (o.resources) lists.push(o.resources); } catch (e) {}
                try { if (o.items) lists.push(o.items); } catch (e) {}
                for (var li = 0; li < lists.length; li++) {
                    var L = lists[li];
                    for (var i = 0; i < L.length; i++) {
                        try { walk(L[i], d + 1); } catch (e) {}
                    }
                }
            }
            walk(dock, 0);
            for (var mi = 0; mi < foundModels.length; mi++) {
                try {
                    foundModels[mi].append({ gone: true, addr: "0xsmoke", wx: 0, wy: 0, ww: 1, wh: 1, wz: 0, name: "smoke", key: "smoke", title: "smoke", appId: "smoke" });
                } catch (e) {}
            }
            for (var ti = 0; ti < foundTimers.length; ti++) {
                try { foundTimers[ti].triggered(); } catch (e) { console.log("TIMER_THROW", e); }
            }
            console.log("SMOKE_DONE", seen, timers, dockFns);
            Qt.quit();
        }
    }
}
"""
ANCHORS = re.compile(r"anchors\s*\{[^{}]*\}")
FAULT = re.compile(
    r"\b(?:ReferenceError|TypeError|RangeError|SyntaxError)\b"
    r"|Maximum call stack size exceeded"
    r"|is not defined"
    r"|is not a function"
    r"|Cannot read property"
    r"|Unable to assign"
    r"|Binding loop detected"
    r"|QQmlApplicationEngine failed"
    r"|Failed to load configuration"
)


def prepare_tree(work: Path) -> Path:
    rt = work / "rt"
    shutil.copytree(ROOT / "MacShell", rt / "MacShell", symlinks=True)
    shutil.copytree(ROOT / "shared", rt / "shared", symlinks=True)
    for path in rt.rglob("*.qml"):
        src = path.read_text(encoding="utf-8")
        lines = []
        for line in src.splitlines(keepends=True):
            if line.lstrip().startswith("WlrLayershell."):
                line = "//" + line
            lines.append(line)
        src = "".join(lines)

        def strip_anchors(match: re.Match[str]) -> str:
            body = match.group(0)
            if "parent" in body or "Center" in body or "Margin" in body:
                return body
            return ""

        src = ANCHORS.sub(strip_anchors, src)
        src = src.replace(
            "required property var modelData",
            'property var modelData: ({name:"DP-1",width:1920,height:1080,x:0,y:0})',
        )
        path.write_text(src, encoding="utf-8")
    return rt / "MacShell"


def make_env(work: Path) -> dict[str, str]:
    home = work / "home"
    for rel in ("home", "cfg", "state", "cache", "data", "run"):
        d = work / rel
        d.mkdir(parents=True, exist_ok=True)
    os.chmod(work / "run", 0o700)
    env = dict(os.environ)
    for name in ("WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "QS_DMABUF_ALLOW_IMPLICIT", "QS_IPC_SOCKET_NAME"):
        env.pop(name, None)
    env.update({
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(work / "cfg"),
        "XDG_STATE_HOME": str(work / "state"),
        "XDG_CACHE_HOME": str(work / "cache"),
        "XDG_DATA_HOME": str(work / "data"),
        "XDG_RUNTIME_DIR": str(work / "run"),
        "QT_QPA_PLATFORM": "offscreen",
        "QT_FORCE_STDERR_LOGGING": "1",
        "QT_QUICK_BACKEND": "software",
    })
    return env


def run_smoke(qml_bin: str, tmp_parent: Path | None) -> int:
    if tmp_parent is None:
        with tempfile.TemporaryDirectory(prefix="macshell-qml-smoke-") as d:
            return run_smoke(qml_bin, Path(d))
    work = tmp_parent / "qml-smoke"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    try:
        macshell = prepare_tree(work)
        harness = work / "harness.qml"
        harness.write_text(HARNESS.replace("__MACSHELL__", macshell.as_uri()), encoding="utf-8")
        try:
            proc = subprocess.run(
                [qml_bin, "-I", str(FIXTURES), str(harness)],
                env=make_env(work),
                capture_output=True,
                text=True,
                timeout=20,
            )
            output = proc.stdout + proc.stderr
            rc = proc.returncode
        except subprocess.TimeoutExpired as exc:
            out = exc.output or b""
            err = exc.stderr or b""
            if isinstance(out, bytes):
                out = out.decode("utf-8", "replace")
            if isinstance(err, bytes):
                err = err.decode("utf-8", "replace")
            print("FAILED: qml runtime smoke timed out")
            print(out + err)
            return 1
        faults = [line for line in output.splitlines() if FAULT.search(line)]
        if rc != 0 or "SMOKE_DONE" not in output or faults:
            print(f"FAILED: qml runtime smoke (exit {rc})")
            print(output)
            return 1
        done = next(line for line in output.splitlines() if "SMOKE_DONE" in line)
        print(f"ok: {done.split('SMOKE_DONE', 1)[1].strip()} objects/timers/dockItemAt exercised")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--qml", default=shutil.which("qml6") or "/usr/lib/qt6/bin/qml")
    parser.add_argument("--tmp")
    args = parser.parse_args()
    tmp = Path(args.tmp) if args.tmp else None
    if tmp is not None:
        tmp.mkdir(parents=True, exist_ok=True)
    return run_smoke(args.qml, tmp)


if __name__ == "__main__":
    sys.exit(main())
