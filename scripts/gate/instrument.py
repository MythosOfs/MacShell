"""Sandbox copy only, never the repo: make DockGlass.qml (argv[1]) log every FBO on/off edge for fbo_sample.py."""
import sys

if len(sys.argv) != 2:
    sys.exit("usage: instrument.py DOCKGLASS_QML")
path = sys.argv[1]
try:
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
except OSError as e:
    sys.exit(f"instrument.py: {e}")
anchor = "Timer { id: fboBurst;"
if src.count(anchor) != 1:
    sys.exit(f"instrument.py: {anchor!r} not found once in {path}")
try:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src.replace(anchor, 'Connections { target: dg; function onFboLiveChanged() { console.log("FBOLIVE " + '
                                    '(dg.fboLive ? 1 : 0) + " " + Date.now()); } }\n    ' + anchor))
except OSError as e:
    sys.exit(f"instrument.py: {e}")
