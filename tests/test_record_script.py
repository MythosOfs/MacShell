"""Black-box tests for MacShell/assets/record.sh: the wf-recorder command line it builds for each audio choice
and the temporary PipeWire mix (microphone + system audio) it sets up and always removes again.
pactl and wf-recorder are stubs on PATH that log what they were asked to do."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "MacShell" / "assets" / "record.sh"

PACTL = r"""#!/bin/sh
st="$STUB_DIR/modules"; touch "$st"
echo "pactl $*" >> "$STUB_DIR/calls"
case "$1 $2 $3" in
"list short sources") printf '1\talsa_input.usb-mic\tPipeWire\ts16le 1ch 48000Hz\tRUNNING\n2\tzero2-eq-sink.monitor\tPipeWire\tfloat32le\tIDLE\n' ;;
"list short modules") cat "$st" ;;
esac
case "$1" in
get-default-sink) [ -n "$NO_SINK" ] || echo zero2-eq-sink ;;
load-module)
    [ -n "$FAIL_LOOPBACK" ] && [ "$2" = module-loopback ] && exit 1
    n=$(( $(wc -l < "$st") + 500 )); shift; printf '%s\t%s\n' "$n" "$*" >> "$st"; echo "$n" ;;
unload-module) grep -v "^$2	" "$st" > "$st.n"; mv "$st.n" "$st" ;;
esac
exit 0
"""
WF = r"""#!/bin/sh
case "$*" in *--help*) echo "  -r, --framerate"; exit 0 ;; esac
for a in "$@"; do printf '%s\n' "$a"; done > "$STUB_DIR/wf-args"
"""


class RecordScriptTest(unittest.TestCase):
    def run_rec(self, *args, **env):
        self.td = Path(tempfile.mkdtemp(prefix="rec-test-"))
        b = self.td / "bin"; b.mkdir()
        for name, body in (("pactl", PACTL), ("wf-recorder", WF)):
            (b / name).write_text(body); (b / name).chmod(0o755)
        e = {"PATH": f"{b}:/usr/bin:/bin", "STUB_DIR": str(self.td), "XDG_RUNTIME_DIR": str(self.td), **env}
        r = subprocess.run(["sh", str(SCRIPT), *args], env=e, capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def wf_args(self):
        return (self.td / "wf-args").read_text().splitlines()

    def modules(self):
        p = self.td / "modules"
        return p.read_text() if p.exists() else ""

    def log(self):
        return (self.td / "macbar-recorder.log").read_text()

    def audio(self):
        return [a for a in self.wf_args() if a.startswith("--audio")]

    def rec(self, mic, sys, **env):
        return self.run_rec(str(self.td_out() / "r.mp4"), "DP-1", mic, sys, **env)

    def td_out(self):
        return Path(tempfile.mkdtemp(prefix="rec-out-"))

    def test_no_audio(self):
        self.rec("", "0")
        a = self.wf_args()
        self.assertEqual(self.audio(), [])
        self.assertIn("-o", a); self.assertEqual(a[a.index("-o") + 1], "DP-1")
        self.assertIn("-r", a)

    def test_microphone_only(self):
        self.rec("alsa_input.usb-mic", "0")
        self.assertEqual(self.audio(), ["--audio=alsa_input.usb-mic"])
        self.assertEqual(self.modules(), "")

    def test_system_audio_only_records_the_default_sink_monitor(self):
        self.rec("", "1")
        self.assertEqual(self.audio(), ["--audio=zero2-eq-sink.monitor"])
        self.assertEqual(self.modules(), "")

    def test_microphone_and_system_audio_go_through_one_mix(self):
        self.rec("alsa_input.usb-mic", "1")
        self.assertEqual(self.audio(), ["--audio=macbar_rec_mix.monitor"])
        m = self.modules()
        self.assertIn("module-null-sink sink_name=macbar_rec_mix", m)
        self.assertIn("source=alsa_input.usb-mic sink=macbar_rec_mix", m)
        self.assertIn("source=zero2-eq-sink.monitor sink=macbar_rec_mix", m)
        # --cleanup (run by MacBar after the recording) removes all of it
        st = self.td
        subprocess.run(["sh", str(SCRIPT), "--cleanup"], env={"PATH": f"{st / 'bin'}:/usr/bin:/bin", "STUB_DIR": str(st)}, check=True, timeout=20)
        self.assertEqual(self.modules(), "")

    def test_unplugged_microphone_is_dropped_with_a_warning(self):
        self.rec("alsa_input.gone", "0")
        self.assertEqual(self.audio(), [])
        self.assertIn("microphone alsa_input.gone is not connected: recording without it", self.log())

    def test_unplugged_microphone_with_system_audio_records_system_audio(self):
        self.rec("alsa_input.gone", "1")
        self.assertEqual(self.audio(), ["--audio=zero2-eq-sink.monitor"])
        self.assertEqual(self.modules(), "")

    def test_no_default_sink(self):
        self.rec("", "1", NO_SINK="1")
        self.assertEqual(self.audio(), [])
        self.assertIn("no default output", self.log())

    def test_failed_mix_falls_back_to_the_microphone_and_leaves_nothing_loaded(self):
        self.rec("alsa_input.usb-mic", "1", FAIL_LOOPBACK="1")
        self.assertEqual(self.audio(), ["--audio=alsa_input.usb-mic"])
        self.assertEqual(self.modules(), "")
        self.assertIn("microphone only", self.log())


if __name__ == "__main__":
    unittest.main()
