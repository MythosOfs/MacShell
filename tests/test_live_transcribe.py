import array
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from strict_timing import STRICT_TIMING
from unittest import mock

ASSETS = os.path.join(os.path.dirname(__file__), "..", "MacShell", "assets")


def load(name):
    path = os.path.join(ASSETS, name)
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


lt = load("live-transcribe.py")


class AudioCommandTests(unittest.TestCase):
    def test_mic_uses_pw_record_16k_mono(self):
        cmd = lt.audio_command("mic", "/tmp/out.wav", recorder="pw-record")
        self.assertEqual(cmd[0], "pw-record")
        self.assertIn("16000", cmd)
        self.assertIn("s16", cmd)
        self.assertEqual(cmd[cmd.index("--channels") + 1], "1")
        self.assertEqual(cmd[-1], "/tmp/out.wav")

    def test_system_uses_parec_default_monitor(self):
        cmd = lt.audio_command("system", "/tmp/call.wav", recorder="parec",
                               monitor="alsa_output.usb.monitor")
        self.assertEqual(cmd[0], "parec")
        self.assertIn("--device=alsa_output.usb.monitor", cmd)
        self.assertIn("--file-format=wav", cmd)
        self.assertIn("--rate=16000", cmd)
        self.assertEqual(cmd[-1], "/tmp/call.wav")

    def test_explicit_device_wins(self):
        cmd = lt.audio_command("system", "/tmp/x.wav", device="my.monitor", recorder="parec",
                               monitor="other.monitor")
        self.assertIn("--device=my.monitor", cmd)
        self.assertNotIn("--device=other.monitor", cmd)

    def test_resolve_default_monitor_prefers_default_sink(self):
        sources = (
            "1\talsa_output.first.monitor\tPipeWire\ts16le 2ch\n"
            "2\talsa_output.usb.monitor\tPipeWire\ts16le 2ch\n"
            "3\talsa_input.mic\tPipeWire\ts16le 1ch\n"
        )
        self.assertEqual(lt.resolve_default_monitor(sources, "alsa_output.usb"),
                         "alsa_output.usb.monitor")
        self.assertEqual(lt.resolve_default_monitor(sources), "alsa_output.first.monitor")
        self.assertEqual(lt.resolve_default_monitor("", "x"), "")


class LaunchCommandTests(unittest.TestCase):
    def test_transcribe_cmd_uses_stage3_threads_and_cpu_backend(self):
        with mock.patch.dict(os.environ, {"MACSHELL_AI_CONFIG": "/nonexistent-ai-runtime-test"}):
            cmd = lt.build_transcribe_cmd("/bin/transcribe", "/m.gguf", "/tmp/a.wav", "de")
        self.assertEqual(cmd[cmd.index("--threads") + 1], str(lt.AI_RUNTIME.stt_threads(False)))
        self.assertEqual(cmd[cmd.index("--backend") + 1], "cpu")
        self.assertEqual(cmd[-1], "/tmp/a.wav")

    def test_nano_uses_nano_threads(self):
        with mock.patch.dict(os.environ, {"MACSHELL_AI_CONFIG": "/nonexistent-ai-runtime-test"}):
            cmd = lt.build_transcribe_cmd("/bin/transcribe", "/nano.gguf", "/tmp/a.wav", nano=True)
        self.assertEqual(cmd[cmd.index("--threads") + 1], str(lt.AI_RUNTIME.stt_threads(True)))

    def test_summary_cmd_uses_stage3_text_flags(self):
        with mock.patch.dict(os.environ, {"MACSHELL_AI_CONFIG": "/nonexistent-ai-runtime-test"}):
            cmd = lt.build_summary_cmd("/bin/llama-completion", "/m.gguf", "prompt")
        self.assertIn("-nr", cmd)
        self.assertEqual(cmd[cmd.index("-c") + 1], "4096")
        self.assertEqual(cmd[cmd.index("-t") + 1], str(lt.AI_RUNTIME.text_threads()))
        self.assertEqual(cmd[cmd.index("-tb") + 1], str(lt.AI_RUNTIME.batch_threads()))


class ParserTests(unittest.TestCase):
    def test_parse_text_and_realtime(self):
        out = (
            "timings: load=25 ms  mel=3 ms  encode=1059 ms  decode=146 ms\n"
            "text: Er griff auch alles an.\n"
            "  realtime:   9x (1209.6 ms for 11.2 s)\n"
        )
        parsed = lt.parse_transcribe_output(out)
        self.assertEqual(parsed["text"], "Er griff auch alles an.")
        self.assertAlmostEqual(parsed["realtime"], 9.0)

    def test_parse_uses_last_text_line(self):
        parsed = lt.parse_transcribe_output("text: first\ntext: second\n")
        self.assertEqual(parsed["text"], "second")

    def test_parse_without_text_raises(self):
        with self.assertRaises(RuntimeError):
            lt.parse_transcribe_output("only logs\n")

    def test_summary_prompt_contains_transcript(self):
        prompt = lt.summary_prompt("Bitte Logs prüfen.")
        self.assertIn("Bitte Logs prüfen.", prompt)
        self.assertIn("Action Items", prompt)

    def test_parse_summary_strips_banner_marker(self):
        self.assertEqual(lt.parse_summary_output("\n- Punkt eins\n- Punkt zwei\n[end of text]\n"),
                         "- Punkt eins\n- Punkt zwei")

    def test_parse_empty_summary_raises(self):
        with self.assertRaises(RuntimeError):
            lt.parse_summary_output("  \n[end of text]\n")


class TranscriptFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patch = mock.patch.object(lt, "TRANSCRIPT_DIR", Path(self.tmp.name))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_paths_are_timestamped_and_mode_tagged(self):
        p = lt.transcript_path(1765000000, "note")
        self.assertTrue(p.name.endswith("-note.md"))
        self.assertEqual(lt.transcript_path(1765000000, "dictation").name.endswith("-dictation.md"), True)

    def test_write_transcript_saves_markdown(self):
        path = lt.write_transcript("Hallo Welt", 1765000000, "note", "mic", "de")
        body = path.read_text(encoding="utf-8")
        self.assertIn("Hallo Welt", body)
        self.assertIn("source: mic", body)
        self.assertIn("language: de", body)

    def test_transcripts_of_the_same_second_are_all_kept(self):
        paths = [lt.write_transcript(t, 1765000000) for t in ("eins", "zwei", "drei")]
        self.assertEqual(len(set(paths)), 3)
        self.assertEqual([p.read_text(encoding="utf-8").split()[-1] for p in paths], ["eins", "zwei", "drei"])


class PasteTests(unittest.TestCase):
    def _dictate(self, wtype_rc, copied):
        with tempfile.TemporaryDirectory() as td:
            tool = Path(td) / "wtype"
            tool.write_text(f"#!/bin/sh\nexit {wtype_rc}\n")
            tool.chmod(0o755)
            with mock.patch.object(lt, "TRANSCRIPT_DIR", Path(td)), mock.patch.object(lt, "Recorder", FakeRecorder), \
                    mock.patch.object(lt, "availability", return_value={"available": True}), \
                    mock.patch.object(lt, "_which", lambda n: str(tool) if n == "wtype" else ""), \
                    mock.patch.object(lt, "copy_to_clipboard", return_value=copied), \
                    mock.patch.dict(os.environ, {"PATH": td + os.pathsep + os.environ["PATH"]}):
                daemon = lt.Daemon(transcribe=lambda *a, **k: {"text": "Diktat"}, streaming=False)
                daemon.start(mode="dictation", auto_paste=True)
                daemon.stop()
                return daemon.error

    def test_failed_typing_is_reported(self):
        self.assertEqual(self._dictate(0, True), "")
        self.assertEqual(self._dictate(1, True), "inserting the text failed, it is in the clipboard")
        self.assertEqual(self._dictate(1, False), "inserting the text failed")


def _tone(seconds, rms):
    half = array.array("h", [rms] * 40 + [-rms] * 40)
    return (half * int(seconds * 16000 / 80)).tobytes()


class QuietSpeechTests(unittest.TestCase):
    def _final_pcm(self, pcm):
        """What the hybrid final model is given for a recording: (pcm, wav_path)."""
        with tempfile.TemporaryDirectory() as td:
            wav = os.path.join(td, "rec.wav")
            lt.write_pcm_wav(wav, pcm, sample_rate=16000, channels=1)
            calls = []

            def run(path, model="", pcm=None, **_kw):
                calls.append((model, pcm, path))
                return {"text": "x"}

            st = lt.StreamingTranscriber(wav, td, run, model="q4", partial_model="nano", final_model="q4",
                                         hybrid=True, min_chunk_s=0.5, max_chunk_s=1.0)
            st._drain_ready_chunks()
            partials = len(calls)
            st.finalize()
            return calls[-1][1], partials

    def test_quiet_sentence_reaches_the_final_model(self):
        gap = b"\0\0" * 8000
        quiet = _tone(2.0, 150)
        for pcm in (_tone(2.0, 4000) + gap + quiet + gap + _tone(2.0, 4000), _tone(2.0, 4000) + gap + quiet):
            final, _ = self._final_pcm(pcm)
            self.assertGreaterEqual(final.count(_tone(0.005, 150)), 390)

    def test_recording_with_only_quiet_speech_is_transcribed_completely(self):
        final, partials = self._final_pcm(_tone(2.0, 150) + b"\0\0" * 8000 + _tone(2.0, 110))
        self.assertEqual((final, partials), (None, 0))   # None: the whole WAV

    def test_very_quiet_sentence_between_loud_ones_reaches_the_final_model(self):
        gap = _tone(0.5, 15)
        words = (_tone(0.2, 80) + _tone(0.1, 15)) * 7    # speech rises above the room, noise does not
        loud = _tone(2.0, 4000)
        for pcm in (loud + gap + words + gap + loud, loud + gap + words):
            final, _ = self._final_pcm(pcm)
            self.assertGreaterEqual(final.count(_tone(0.005, 80)), 270)

    def test_steady_noise_stays_out(self):
        rng = random.Random(1)
        noise = array.array("h", [round(rng.gauss(0, 100)) for _ in range(16000 * 6)]).tobytes()
        final, _ = self._final_pcm(_tone(2.0, 4000) + noise)
        self.assertLess(len(final), 32000 * 4)

    def test_silence_stays_out(self):
        final, partials = self._final_pcm(_tone(2.0, 4000) + b"\0\0" * 16000 * 6)
        self.assertLess(len(final), 32000 * 4)
        final, partials = self._final_pcm(b"\0\0" * 16000 * 4)
        self.assertEqual((final, partials), (None, 0))


WORKER = """
import importlib.util, sys, time
spec = importlib.util.spec_from_file_location("lt_core", sys.argv[1])
lt = importlib.util.module_from_spec(spec); spec.loader.exec_module(lt)
class Hung(lt.SttModelSession):
    def transcribe(self, *a, **k):
        time.sleep(60)
lt.worker_serve(sys.argv[2], 60, lt.SttWorker(Hung()))
"""


class HungWorkerTests(unittest.TestCase):
    def test_replacement_starts_only_after_the_hung_worker_is_gone(self):
        with tempfile.TemporaryDirectory() as td:
            sock = os.path.join(td, "stt.sock")
            core = os.path.join(ASSETS, "live_transcribe_core.py")
            proc = subprocess.Popen([sys.executable, "-c", WORKER, core, sock], start_new_session=True)
            self.addCleanup(proc.wait)
            self.addCleanup(proc.kill)
            client = lt.SttWorkerClient(socket_path=sock, idle_timeout=60)
            deadline = time.monotonic() + (10 if STRICT_TIMING else 30)
            while client.ping() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            alive = []

            def replacement(*_a, **_k):
                try:
                    proc.wait(0.5 if STRICT_TIMING else 10.0)
                    alive.append(False)
                except subprocess.TimeoutExpired:
                    alive.append(True)
                return {"text": "Ersatz"}

            wav = os.path.join(td, "rec.wav")
            lt.write_pcm_wav(wav, _tone(1.0, 4000), sample_rate=16000, channels=1)
            st = lt.StreamingTranscriber(wav, td, replacement, worker_client=client)
            real = lt.SttWorkerClient.request
            # the limit itself is 300 s; the socket wait is what gets shortened here
            with mock.patch.object(lt, "stt_timeout", return_value=0.3, create=True), \
                    mock.patch.object(lt.SttWorkerClient, "request",
                                      lambda self, p, timeout=5.0, raw=None: real(self, p, min(timeout, 0.5), raw)):
                self.assertEqual(st._call_stt(wav)["text"], "Ersatz")
            self.assertEqual(alive, [False])

    def test_limit_grows_with_the_recording(self):
        self.assertEqual(lt.stt_timeout(pcm=b"\0" * 32000), 300)
        with tempfile.NamedTemporaryFile() as f:
            os.truncate(f.name, 32000 * 3600)
            self.assertEqual(lt.stt_timeout(f.name), 7200)


class FakeRecorder:
    instances = []

    def __init__(self, source, device="", recorder="auto", monitor=""):
        self.tmpdir = tempfile.mkdtemp(prefix="lt-fake-")
        self.path = os.path.join(self.tmpdir, "recording.wav")
        Path(self.path).write_bytes(b"RIFF")
        self.started = False
        FakeRecorder.instances.append(self)

    def start(self):
        self.started = True

    def seconds(self):
        return 3

    def stop(self, timeout=10):
        return 0

    def cleanup(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)


class DaemonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        FakeRecorder.instances = []
        self.patches = [
            mock.patch.object(lt, "TRANSCRIPT_DIR", Path(self.tmp.name)),
            mock.patch.object(lt, "Recorder", FakeRecorder),
            mock.patch.object(lt, "availability", return_value={
                "available": True, "bin": "/bin/true", "model": "/tmp/model.gguf",
                "summaryAvailable": True, "summaryBin": "/bin/true",
                "summaryModel": "/tmp/summary.gguf", "nanoModel": "",
            }),
            mock.patch.object(lt, "copy_to_clipboard", return_value=True),
            mock.patch.object(lt, "paste_text", return_value=True),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_start_stop_transcribes_and_cleans_up(self):
        def fake_transcribe(path, model="", bin_path="", language="auto"):
            self.assertTrue(Path(path).exists())
            return {"text": "Bitte die Logs prüfen."}

        daemon = lt.Daemon(transcribe=fake_transcribe)
        started = daemon.start(source="mic", mode="note", language="de")
        self.assertEqual(started["state"], "recording")
        self.assertEqual(started["seconds"], 3)
        rec = FakeRecorder.instances[0]
        stopped = daemon.stop()
        self.assertEqual(stopped["state"], "idle")
        self.assertEqual(stopped["transcript"], "Bitte die Logs prüfen.")
        self.assertTrue(Path(stopped["file"]).exists())
        self.assertIn("Bitte die Logs prüfen.", Path(stopped["file"]).read_text(encoding="utf-8"))
        self.assertFalse(Path(rec.tmpdir).exists())

    # ── ask: one spoken question for Spotlight ──
    def ask(self, daemon, say="", close=False, **kw):
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        os.write(w, say.encode())
        if close:
            os.close(w)
        else:
            self.addCleanup(os.close, w)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = lt.ask_session("de", daemon=daemon, stdin_fd=r, **kw)
        return rc, [json.loads(line) for line in out.getvalue().splitlines()]

    def assert_no_trace(self):
        self.assertFalse(Path(FakeRecorder.instances[-1].tmpdir).exists(), "the recording must go")
        self.assertEqual(list(Path(self.tmp.name).rglob("*.*")), [], "a question leaves no transcript")

    def test_ask_stop_returns_the_text_and_keeps_nothing(self):
        rc, out = self.ask(lt.Daemon(transcribe=lambda path, **k: {"text": " schließe\nfirefox "}), "stop\n")
        self.assertEqual(rc, 0)
        self.assertEqual(out[0], {"type": "listening"})
        self.assertEqual(out[-1], {"type": "result", "text": "schließe firefox"})
        self.assert_no_trace()

    def test_ask_cancel_and_eof_transcribe_nothing(self):
        for say, close in (("cancel\n", False), ("", True)):
            transcribe = mock.Mock()
            rc, out = self.ask(lt.Daemon(transcribe=transcribe), say, close)
            self.assertEqual((rc, out), (0, [{"type": "listening"}]))
            transcribe.assert_not_called()
            self.assert_no_trace()

    def test_ask_stops_on_its_own_at_the_time_limit(self):
        rc, out = self.ask(lt.Daemon(transcribe=lambda path, **k: {"text": "hallo"}), max_seconds=0.05)
        self.assertEqual(rc, 0)
        self.assertEqual(out[-1], {"type": "result", "text": "hallo"})

    def test_ask_reports_a_failed_transcription_without_keeping_the_recording(self):
        def fail(path, **k):
            raise RuntimeError("engine broke")
        rc, out = self.ask(lt.Daemon(transcribe=fail), "stop\n")
        self.assertEqual(rc, 1)
        self.assertEqual(out[-1]["type"], "error")
        self.assertIn("engine broke", out[-1]["error"])
        self.assertNotIn("kept", out[-1]["error"])
        self.assert_no_trace()

    def test_ask_reports_a_missing_speech_model(self):
        with mock.patch.object(lt, "availability", return_value={"available": False, "bin": "/missing", "model": "/missing"}):
            rc, out = self.ask(lt.Daemon())
        self.assertEqual(rc, 1)
        self.assertEqual([m["type"] for m in out], ["error"])

    def test_stop_without_recording_is_not_a_crash(self):
        daemon = lt.Daemon()
        status = daemon.stop()
        self.assertEqual(status["state"], "idle")
        self.assertIn("not recording", status["error"])

    def test_missing_backend_reports_status_instead_of_crash(self):
        with mock.patch.object(lt, "availability", return_value={
            "available": False, "bin": "/missing/transcribe", "model": "/missing/model.gguf",
            "summaryAvailable": False, "summaryBin": "", "summaryModel": "", "nanoModel": "",
        }):
            daemon = lt.Daemon()
            status = daemon.start(source="mic")
        self.assertEqual(status["state"], "idle")
        self.assertIn("backend missing", status["error"])
        self.assertNotIn("/missing", status["error"])
        self.assertFalse(status["available"])

    def test_dictation_copies_transcript(self):
        daemon = lt.Daemon(transcribe=lambda *a, **k: {"text": "Diktat"})
        daemon.start(source="mic", mode="dictation")
        with mock.patch.object(lt, "copy_to_clipboard") as copy:
            daemon.stop()
            copy.assert_called_once_with("Diktat")

    def test_summary_pipeline_and_errors(self):
        daemon = lt.Daemon(summarize=lambda text: "- Punkt\n- Action: Logs prüfen")
        daemon.transcript = "Bitte Logs prüfen."
        out = daemon.summarize_last()
        self.assertEqual(out["summary"], "- Punkt\n- Action: Logs prüfen")
        self.assertEqual(out["state"], "idle")

        def boom(_text):
            raise RuntimeError("summary runner missing")

        daemon2 = lt.Daemon(summarize=boom)
        daemon2.transcript = "x"
        out2 = daemon2.summarize_last()
        self.assertEqual(out2["state"], "idle")
        self.assertIn("summary runner missing", out2["error"])

    def test_summary_during_a_recording_keeps_the_recorder(self):
        daemon = lt.Daemon(transcribe=lambda *a, **k: {"text": "Satz"}, summarize=lambda text: "S", streaming=False)
        daemon.start(source="mic")
        out = daemon.summarize_last("alter Text")
        self.assertEqual(out["state"], "recording")
        self.assertIn("stop the recording first", out["error"])
        self.assertEqual(daemon.start(source="mic")["state"], "recording")
        self.assertEqual(len(FakeRecorder.instances), 1)
        self.assertEqual(daemon.stop()["transcript"], "Satz")
        self.assertIsNone(daemon.recorder)

    def _late_summary(self, result):
        go, entered = threading.Event(), threading.Event()

        def slow(_text):
            entered.set()
            go.wait(5 if STRICT_TIMING else 30)
            if isinstance(result, Exception):
                raise result
            return result

        daemon = lt.Daemon(transcribe=lambda *a, **k: {"text": "neu"}, summarize=slow, streaming=False)
        daemon.transcript = "alt"
        worker = threading.Thread(target=daemon.summarize_last)
        worker.start()
        self.assertTrue(entered.wait(5 if STRICT_TIMING else 30))
        daemon.start(source="mic")
        daemon.stop()
        go.set()
        worker.join(5 if STRICT_TIMING else 30)
        return daemon.status()

    def test_late_summary_never_lands_on_the_next_recording(self):
        out = self._late_summary("Zusammenfassung vom alten Text")
        self.assertEqual((out["transcript"], out["summary"], out["state"]), ("neu", "", "idle"))
        self.assertEqual(self._late_summary(RuntimeError("kaputt"))["error"], "")


class RecorderCleanupTests(unittest.TestCase):
    def test_cleanup_removes_temp_dir(self):
        rec = lt.Recorder("mic")
        with tempfile.TemporaryDirectory() as tmp:
            rec.tmpdir = tmp
            self.assertTrue(os.path.isdir(tmp))
            rec.cleanup()
            self.assertFalse(os.path.exists(tmp))


def _test_wav():
    candidates = [
        os.environ.get("MACSHELL_TRANSCRIBE_TEST_WAV", ""),
        str(Path(lt.HOME) / "models" / "macshell-ai-bench" / "audio" / "de.wav"),
        str(Path(lt.HOME) / "models" / "macshell-ai-bench" / "tools" / "transcribe.cpp" / "samples" / "fleurs-de.wav"),
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    return ""


class RealTranscribeTests(unittest.TestCase):
    def test_real_cohere_model_one_short_wav(self):
        wav = _test_wav()
        if not wav:
            self.skipTest("no test WAV available")
        if not (Path(lt.TRANSCRIBE_BIN).exists() and Path(lt.TRANSCRIBE_MODEL).exists()):
            self.skipTest("transcribe.cpp or Cohere model not installed")
        result = lt.transcribe_audio(wav, language="de", timeout=180)
        self.assertTrue(result["text"].strip())
        self.assertGreater(len(result["text"].split()), 2)


if __name__ == "__main__":
    unittest.main()
