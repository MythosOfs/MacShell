#!/usr/bin/env python3
"""Local live transcription and audio summaries for MacShell.

Records the microphone or a PipeWire/PulseAudio monitor with pw-record/parec,
transcribes after stop with transcribe.cpp (Cohere Transcribe 2.0 Q4 by
default, Nano as the speed option) and optionally summarizes the transcript with
the Stage-2 text winner. The Stage-3 CPU flags (--threads 10 for transcribe,
-nr and -t/-tb for the summarizer) come from ai_runtime.py. A small Unix-socket
daemon keeps the recording state so the QML bar can toggle it without holding a
process open.

All paths and flags are configurable through environment variables and
~/.config/macbar/ai-runtime.json; nothing depends on a specific user name or
checkout layout.
"""

from __future__ import annotations

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
_MODS = {}


def _load(stem):
    """Load a sibling module (ai_runtime, ai_core) once, without writing bytecode."""
    mod = _MODS.get(stem)
    if mod is None:
        util = __import__("importlib.util", fromlist=["*"])
        spec = util.spec_from_file_location("macshell_" + stem, os.path.join(HERE, stem + ".py"))
        if spec is None or spec.loader is None:
            raise RuntimeError(stem + ".py not found next to live-transcribe.py")
        mod = util.module_from_spec(spec)
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = old
        _MODS[stem] = mod
    return mod


AI_RUNTIME = _load("ai_runtime")

HOME = os.environ.get("HOME", os.path.expanduser("~"))
# Never a shared /tmp directory: without XDG_RUNTIME_DIR another user could own it, and with it the socket and lock.
# (ai_core is only loaded for that fallback and by the daemon: `status` runs once a second while recording.)
RUNTIME_DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or _load("ai_core").runtime_dir(), "macshell")
DATA_HOME = os.environ.get("XDG_DATA_HOME", os.path.join(HOME, ".local", "share"))
TRANSCRIPT_DIR = os.environ.get("MACSHELL_TRANSCRIBE_DIR", os.path.join(DATA_HOME, "macshell", "transcripts"))
SOCKET_PATH = os.environ.get("MACSHELL_TRANSCRIBE_SOCKET", os.path.join(RUNTIME_DIR, "live-transcribe.sock"))
LOCK_PATH = os.path.splitext(SOCKET_PATH)[0] + ".lock"
_L = {}


def _lazy(name):
    mod = _L.get(name)
    if mod is None:
        mod = __import__(name, fromlist=["*"])
        _L[name] = mod
    return mod


def _Path(*a, **k):
    return _lazy("pathlib").Path(*a, **k)


def _re():
    return _lazy("re")


def _subprocess():
    return _lazy("subprocess")


def _shutil():
    return _lazy("shutil")


def _json():
    return _lazy("json")


def _socket():
    return _lazy("socket")


def _signal():
    return _lazy("signal")


def _threading():
    return _lazy("threading")


def _tempfile():
    return _lazy("tempfile")


SAMPLE_RATE = 16000
SAMPLE_FORMAT = "s16"


def _which(name: str) -> str:
    """Full path of a command on PATH, or ''. `status` runs once a second while recording and looks up three
    commands at import: a plain PATH scan instead of the shutil import (6 ms of its 27 ms)."""
    for d in (os.environ.get("PATH") or os.defpath).split(os.pathsep):
        p = os.path.join(d, name)
        if d and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return ""


def _first_existing(*candidates: str) -> str:
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return ""


def _env_or(name: str, default: str) -> str:
    value = os.environ.get(name, "")
    return value if value else default


TRANSCRIBE_BIN = _env_or(
    "MACSHELL_TRANSCRIBE_BIN",
    _first_existing(
        os.path.join(HOME, "models", "macshell-ai-bench", "tools", "transcribe.cpp", "build", "bin", "transcribe-cli"),
        _which("transcribe-cli"),
    ),
)
TRANSCRIBE_MODEL = _env_or(
    "MACSHELL_TRANSCRIBE_MODEL",
    os.path.join(HOME, "models", AI_RUNTIME.DEFAULT_MODELS["stt"]),
)
TRANSCRIBE_NANO_MODEL = _env_or(
    "MACSHELL_TRANSCRIBE_NANO_MODEL",
    os.path.join(HOME, "models", AI_RUNTIME.DEFAULT_MODELS["stt_speed"]),
)
SUMMARY_BIN = _env_or(
    "MACSHELL_SUMMARY_BIN",
    _first_existing(
        _which("llama-completion"),
        os.path.join(HOME, "models", "macshell-ai-bench", "tools", "llama.cpp", "build", "bin", "llama-completion"),
        os.path.join(HOME, "models", "qwen4-35b-a3b", "hill-climb", "upstream-master", "llama-b12977", "llama-completion"),
        os.path.join(HOME, "models", "macshell-ai-bench", "tools", "llama.cpp", "build", "bin", "llama-cli"),
        _which("llama-cli"),
    ),
)
SUMMARY_MODEL = _env_or(
    "MACSHELL_SUMMARY_MODEL",
    os.path.join(HOME, "models", AI_RUNTIME.DEFAULT_MODELS["text"]),
)

DEFAULT_SUMMARY_PROMPT = (
    "Fasse das folgende Transkript in 3 bis 6 knappen Stichpunkten zusammen. "
    "Nenne danach konkrete Action Items, falls welche vorkommen. "
    "Antworte in der Sprache des Transkripts (Deutsch oder Englisch), ohne Einleitung.\n\n"
    "Transkript:\n{text}\n"
)


def _text(err: BaseException | str) -> str:
    return str(err).strip()


def resolve_default_monitor(pactl_sources: str, default_sink: str = "") -> str:
    """Find the monitor source for the default sink in `pactl list short sources` output."""
    monitors: list[str] = []
    lines = str(pactl_sources or "").splitlines()
    for line in lines:
        parts = line.split("\t")
        name = parts[1] if len(parts) > 1 else ""
        if name.endswith(".monitor"):
            monitors.append(name)
    if default_sink:
        wanted = default_sink + ".monitor"
        for name in monitors:
            if name == wanted:
                return name
    return monitors[0] if monitors else ""


def system_monitor() -> str:
    """Resolve the default monitor source from the running sound server."""
    try:
        sink = _subprocess().run(
            ["pactl", "get-default-sink"], capture_output=True, text=True, timeout=5
        ).stdout.strip()
        sources = _subprocess().run(
            ["pactl", "list", "short", "sources"], capture_output=True, text=True, timeout=5
        ).stdout
        return resolve_default_monitor(sources, sink)
    except (OSError, _subprocess().SubprocessError):
        return ""


def audio_command(
    source: str,
    out_path: str,
    device: str = "",
    recorder: str = "auto",
    monitor: str = "",
) -> list[str]:
    """Build a 16 kHz mono WAV recording command.

    `source` is "mic" or "system". `recorder` is "auto", "pw-record" or "parec".
    """
    target = "system" if str(source).lower() in ("system", "monitor", "call") else "mic"
    dev = device or (monitor if target == "system" else "")
    rec = recorder
    if rec == "auto":
        if target == "system" and _which("parec"):
            rec = "parec"
        elif _which("pw-record"):
            rec = "pw-record"
        elif _which("parec"):
            rec = "parec"
        else:
            rec = "pw-record"
    if rec == "parec":
        cmd = [
            "parec",
            "--format=" + SAMPLE_FORMAT + "le",
            "--rate=" + str(SAMPLE_RATE),
            "--channels=1",
            "--file-format=wav",
        ]
        if dev:
            cmd.append("--device=" + dev)
        cmd.append(out_path)
        return cmd
    cmd = [
        "pw-record",
        "--rate",
        str(SAMPLE_RATE),
        "--channels",
        "1",
        "--format",
        SAMPLE_FORMAT,
    ]
    if dev:
        cmd.extend(["--target", dev])
    cmd.append(out_path)
    return cmd


def parse_transcribe_output(stdout: str) -> dict[str, Any]:
    """Parse transcribe-cli stdout. The CLI prints one `text:` line for the result."""
    text = ""
    for match in _re().finditer(r"^text:\s*(.*)$", str(stdout or ""), _re().MULTILINE):
        text = match.group(1).strip()
    realtime = None
    m = _re().search(r"realtime:\s*([\d.]+)x", str(stdout or ""))
    if m:
        try:
            realtime = float(m.group(1))
        except ValueError:
            realtime = None
    if not text:
        raise RuntimeError("transcribe.cpp returned no transcript")
    return {"text": text, "realtime": realtime}


def build_transcribe_cmd(binary: str, weights: str, wav_path: str, language: str = "auto",
                         nano: bool = False, threads: int | None = None) -> list[str]:
    """transcribe-cli command with the Stage-3 CPU backend and thread count."""
    cmd = [binary, "-m", weights, "-q", "--timestamps", "none"]
    if language and str(language).lower() != "auto":
        cmd.extend(["-l", str(language)])
    cmd.extend(AI_RUNTIME.stt_flags(nano=nano, threads=threads))
    cmd.append(str(wav_path))
    return cmd


def transcribe_audio(
    wav_path: str,
    model: str = "",
    bin_path: str = "",
    language: str = "auto",
    timeout: float = 300.0,
    threads: int | None = None,
    nano: bool | None = None,
) -> dict[str, Any]:
    """Run transcribe.cpp on a WAV file and return its parsed result."""
    binary = bin_path or TRANSCRIBE_BIN
    weights = model or TRANSCRIBE_MODEL
    if not binary or not os.path.exists(binary):
        raise RuntimeError(
            "transcribe.cpp not found. Set MACSHELL_TRANSCRIBE_BIN or install transcribe-cli."
        )
    if not weights or not os.path.exists(weights):
        raise RuntimeError(
            "Cohere Transcribe model not found. Set MACSHELL_TRANSCRIBE_MODEL to a GGUF file."
        )
    is_nano = (str(weights) == str(TRANSCRIBE_NANO_MODEL)) if nano is None else bool(nano)
    cmd = build_transcribe_cmd(binary, weights, wav_path, language, nano=is_nano, threads=threads)
    try:
        proc = _subprocess().run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as err:
        raise RuntimeError(f"transcribe.cpp could not start: {err}") from err
    except _subprocess().TimeoutExpired as err:
        raise RuntimeError("transcription timed out") from err
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError(detail[-1] if detail else f"transcribe.cpp exited with {proc.returncode}")
    return parse_transcribe_output(proc.stdout)


def summary_prompt(transcript: str, template: str = DEFAULT_SUMMARY_PROMPT) -> str:
    return template.replace("{text}", str(transcript or "").strip())


def parse_summary_output(stdout: str) -> str:
    """Keep only the model answer; llama.cpp tools may append banners or end markers."""
    text = str(stdout or "")
    text = text.replace("[end of text]", "")
    lines = [ln.rstrip() for ln in text.splitlines()]
    while lines and lines[0].strip() == "":
        lines.pop(0)
    while lines and lines[-1].strip() == "":
        lines.pop()
    result = "\n".join(lines).strip()
    if not result:
        raise RuntimeError("summary model returned no text")
    return result


def build_summary_cmd(binary: str, model: str, prompt: str, threads: int | None = None,
                      batch: int | None = None, ctx: int | None = None) -> list[str]:
    """llama-completion command with the Stage-3 text flags (-nr, -t/-tb, -c 4096)."""
    return [
        binary,
        "-m", model,
        "-p", prompt,
        "-n", "320",
        "--temp", "0",
        "--single-turn",
        "--no-display-prompt",
        *AI_RUNTIME.text_completion_flags(threads=threads, batch=batch, ctx=ctx),
    ]


def summarize_text(text: str, timeout: float = 240.0, threads: int | None = None,
                   batch: int | None = None) -> str:
    """Summarize a transcript with the local llama.cpp model (CPU-only)."""
    if not SUMMARY_BIN or not os.path.exists(SUMMARY_BIN):
        raise RuntimeError(
            "Summary model runner not found. Set MACSHELL_SUMMARY_BIN to llama-completion."
        )
    if not SUMMARY_MODEL or not os.path.exists(SUMMARY_MODEL):
        raise RuntimeError(
            "Summary model not found. Set MACSHELL_SUMMARY_MODEL to a GGUF file."
        )
    if not str(text or "").strip():
        raise RuntimeError("nothing to summarize")
    cmd = build_summary_cmd(SUMMARY_BIN, SUMMARY_MODEL, summary_prompt(text), threads=threads, batch=batch)
    try:
        proc = _subprocess().run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as err:
        raise RuntimeError(f"summary runner could not start: {err}") from err
    except _subprocess().TimeoutExpired as err:
        raise RuntimeError("summary timed out") from err
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError(detail[-1] if detail else f"summary runner exited with {proc.returncode}")
    return parse_summary_output(proc.stdout)


def transcript_path(when: float | None = None, mode: str = "note") -> Path:
    ts = time.localtime(when if when is not None else time.time())
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S", ts)
    kind = "dictation" if str(mode).lower() == "dictation" else "note"
    return _Path(TRANSCRIPT_DIR) / f"{stamp}-{kind}.md"


def write_transcript(text: str, when: float | None = None, mode: str = "note",
                     source: str = "mic", language: str = "auto") -> Path:
    path = transcript_path(when, mode)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        f"# Transcription\n\n"
        f"- date: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(when if when is not None else time.time()))}\n"
        f"- source: {source}\n"
        f"- mode: {mode}\n"
        f"- language: {language}\n\n"
    )
    path.write_text(header + text.strip() + "\n", encoding="utf-8")
    return path


def copy_to_clipboard(text: str) -> bool:
    if not str(text or "").strip() or not _which("wl-copy"):
        return False
    try:
        _subprocess().run(["wl-copy", text], check=False, timeout=5)
        return True
    except (OSError, _subprocess().SubprocessError):
        return False


def paste_text(text: str) -> bool:
    """Type the text into the focused window (dictation auto-paste)."""
    if not str(text or "").strip():
        return False
    try:
        if _which("wtype"):
            _subprocess().run(["wtype", "--", text], check=False, timeout=30)
            return True
        if _which("ydotool"):
            _subprocess().run(["ydotool", "type", "--file", "-"], input=text,
                           text=True, check=False, timeout=30)
            return True
    except (OSError, _subprocess().SubprocessError):
        return False
    return False


def availability() -> dict[str, Any]:
    return {
        "available": bool(TRANSCRIBE_BIN and os.path.exists(TRANSCRIBE_BIN)
                          and TRANSCRIBE_MODEL and os.path.exists(TRANSCRIBE_MODEL)),
        "bin": TRANSCRIBE_BIN,
        "model": TRANSCRIBE_MODEL,
        "nanoModel": TRANSCRIBE_NANO_MODEL,
        "summaryAvailable": bool(SUMMARY_BIN and os.path.exists(SUMMARY_BIN)
                                 and SUMMARY_MODEL and os.path.exists(SUMMARY_MODEL)),
        "summaryBin": SUMMARY_BIN,
        "summaryModel": SUMMARY_MODEL,
    }


class Recorder:
    """One running pw-record/parec process and its temporary WAV file."""

    def __init__(self, source: str, device: str = "", recorder: str = "auto",
                 monitor: str | None = None) -> None:
        self.tmpdir = _tempfile().mkdtemp(prefix="macshell-transcribe-")
        self.path = str(_Path(self.tmpdir) / "recording.wav")
        # None = resolve here. A resolved "" (no monitor found) is kept: resolving again ran pactl twice more.
        self.monitor = (system_monitor() if source == "system" else "") if monitor is None else monitor
        self.cmd = audio_command(source, self.path, device, recorder, self.monitor)
        self.proc: _subprocess().Popen[bytes] | None = None
        self.started_at = 0.0

    def start(self) -> None:
        self.proc = _subprocess().Popen(
            self.cmd,
            stdout=_subprocess().DEVNULL,
            stderr=_subprocess().DEVNULL,           # a pipe nobody reads blocks the recorder once 64 KiB queue up
        )
        self.started_at = time.monotonic()

    def seconds(self) -> int:
        if self.started_at <= 0:
            return 0
        return max(0, int(time.monotonic() - self.started_at))

    def stop(self, timeout: float = 10.0) -> int:
        if not self.proc:
            return 0
        if self.proc.poll() is None:
            try:
                self.proc.send_signal(_signal().SIGINT)
            except OSError:
                pass
        try:
            return self.proc.wait(timeout=timeout)
        except _subprocess().TimeoutExpired:
            try:
                self.proc.kill()
            except OSError:
                pass
            return self.proc.wait(timeout=5)

    def cleanup(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.kill()
            except OSError:
                pass
        _shutil().rmtree(self.tmpdir, ignore_errors=True)


class Daemon:
    """Socket daemon state, separated from the socket loop so it is testable."""

    def __init__(self, transcribe=transcribe_audio, summarize=summarize_text) -> None:
        self.transcribe = transcribe
        self.summarize = summarize
        self.lock = _threading().RLock()
        self.state = "idle"
        self.recorder: Recorder | None = None
        self.seconds = 0
        self.transcript = ""
        self.summary = ""
        self.last_path = ""
        self.error = ""
        self.source = "mic"
        self.mode = "note"
        self.language = "auto"
        self.nano = False
        self.auto_paste = False
        self.device = ""
        self.started_at = 0.0

    def status(self) -> dict[str, Any]:
        with self.lock:
            secs = self.seconds
            if self.state == "recording" and self.recorder:
                secs = self.recorder.seconds()
            out = {
                "ok": True,
                "state": self.state,
                "recording": self.state == "recording",
                "seconds": secs,
                "transcript": self.transcript,
                "summary": self.summary,
                "file": self.last_path,
                "source": self.source,
                "mode": self.mode,
                "language": self.language,
                "nano": self.nano,
                "autoPaste": self.auto_paste,
                "error": self.error,
                "dir": str(TRANSCRIPT_DIR),
            }
            out.update(availability())
            return out

    def start(self, source: str = "mic", mode: str = "note", language: str = "auto",
              device: str = "", auto_paste: bool = False, nano: bool = False) -> dict[str, Any]:
        system = source in ("system", "monitor", "call")
        # Two pactl calls (up to 5 s each) run before the lock, so a status query never waits for the sound server.
        monitor = system_monitor() if system and self.state not in ("recording", "transcribing") else ""
        with self.lock:
            if self.state in ("recording", "transcribing"):
                return self.status()
            avail = availability()
            if not avail["available"]:
                self.error = (
                    "Transcription backend missing: "
                    f"{avail['bin'] or 'transcribe.cpp'} / {avail['model'] or 'Cohere model'}"
                )
                self.state = "idle"
                return self.status()
            self.source = "system" if system else "mic"
            self.mode = "dictation" if mode == "dictation" else "note"
            self.language = language or "auto"
            self.device = device or ""
            self.auto_paste = bool(auto_paste)
            self.nano = bool(nano)
            self.transcript = ""
            self.summary = ""
            self.error = ""
            self.seconds = 0
            rec = Recorder(self.source, self.device, monitor=monitor)
            try:
                rec.start()
            except OSError as err:
                rec.cleanup()
                self.error = f"could not start recorder: {_text(err)}"
                self.state = "idle"
                return self.status()
            self.recorder = rec
            self.state = "recording"
            self.started_at = time.monotonic()
            return self.status()

    def stop(self, background: bool = False) -> dict[str, Any]:
        """background: answer at once with state "transcribing" and transcribe in a worker thread; the caller
        polls status for the result. The socket loop uses it so status keeps answering during a long transcription."""
        with self.lock:
            if self.state != "recording" or not self.recorder:
                if self.state != "transcribing":
                    self.error = "not recording"
                return self.status()
            rec = self.recorder
            self.seconds = rec.seconds()
            code = rec.stop()
            self.recorder = None
            self.state = "transcribing"
            self.error = "" if code == 0 else f"recorder exited with {code}"
        if background:
            _threading().Thread(target=self._transcribe, args=(rec,), daemon=True).start()
        else:
            self._transcribe(rec)
        return self.status()

    def _transcribe(self, rec: Recorder) -> None:
        model = TRANSCRIBE_NANO_MODEL if self.nano else TRANSCRIBE_MODEL
        try:
            result = self.transcribe(rec.path, model=model, bin_path=TRANSCRIBE_BIN,
                                     language=self.language)
            text = result.get("text", result if isinstance(result, str) else "")
            if not str(text).strip():
                raise RuntimeError("empty transcript")
            with self.lock:
                self.transcript = str(text).strip()
                self.last_path = str(write_transcript(
                    self.transcript, mode=self.mode, source=self.source, language=self.language
                ))
                if self.mode == "dictation":
                    copy_to_clipboard(self.transcript)
                    if self.auto_paste:
                        paste_text(self.transcript)
        except Exception as err:  # noqa: BLE001 - status reports backend problems, never crashes
            with self.lock:
                self.error = _text(err)
        finally:
            rec.cleanup()
            with self.lock:
                self.state = "idle"

    def toggle(self, background: bool = False, **kwargs: Any) -> dict[str, Any]:
        with self.lock:
            if self.state == "recording":
                return self.stop(background)
        return self.start(**kwargs)

    def summarize_last(self, text: str = "", background: bool = False) -> dict[str, Any]:
        with self.lock:
            if self.state in ("transcribing", "summarizing"):
                return self.status()            # a background job owns the state; it would be reset under it
            body = str(text or self.transcript or "").strip()
            if not body:
                self.error = "no transcript to summarize"
                return self.status()
            self.state = "summarizing"
            self.error = ""
        if background:
            _threading().Thread(target=self._summarize, args=(body,), daemon=True).start()
        else:
            self._summarize(body)
        return self.status()

    def _summarize(self, body: str) -> None:
        try:
            result = self.summarize(body)
            with self.lock:
                self.summary = str(result).strip()
        except Exception as err:  # noqa: BLE001
            with self.lock:
                self.error = _text(err)
        finally:
            with self.lock:
                if self.state == "summarizing":     # a recording started meanwhile keeps its state
                    self.state = "idle"

    def list_transcripts(self, limit: int = 12) -> list[dict[str, Any]]:
        tdir = _Path(TRANSCRIPT_DIR)
        if not tdir.exists():
            return []
        files = sorted(tdir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        out = []
        for path in files[:limit]:
            try:
                out.append({"path": str(path), "name": path.name,
                            "mtime": path.stat().st_mtime})
            except OSError:
                continue
        return out

    def cleanup(self) -> None:
        with self.lock:
            if self.recorder:
                self.recorder.cleanup()
                self.recorder = None
            self.state = "idle"


def _recv_line(sock: _socket().socket, limit: int = 1 << 20) -> str:
    chunks: list[bytes] = []
    total = 0
    while total < limit:
        part = sock.recv(65536)
        if not part:
            break
        chunks.append(part)
        total += len(part)
        if b"\n" in part:
            break
    return b"".join(chunks).decode("utf-8", "replace").strip()


def request(payload: dict[str, Any], timeout: float = 5.0) -> dict[str, Any] | None:
    """Send one request to a running daemon; None when it is not running."""
    if not os.path.exists(SOCKET_PATH):
        return None
    try:
        with _socket().socket(_socket().AF_UNIX, _socket().SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(SOCKET_PATH))
            sock.sendall((_json().dumps(payload) + "\n").encode())
            raw = _recv_line(sock)
        if not raw:
            return None
        data = _json().loads(raw)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _await_idle(resp: dict[str, Any] | None, timeout: float = 300.0) -> dict[str, Any] | None:
    """The daemon answers stop/summary at once and works in the background; the CLI still prints the result."""
    end = time.monotonic() + timeout
    while resp and resp.get("state") in ("transcribing", "summarizing") and time.monotonic() < end:
        time.sleep(0.25)
        nxt = request({"cmd": "status"})
        if nxt is None:                 # the daemon went away: report its last answer
            break
        resp = nxt
    return resp


def _spawn_daemon() -> bool:
    try:
        _subprocess().Popen(
            [sys.executable, "-S", "-I", "-B", str(_Path(__file__).resolve()), "serve"],
            stdout=_subprocess().DEVNULL,
            stderr=_subprocess().DEVNULL,
            stdin=_subprocess().DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError:
        return False
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline:
        if request({"cmd": "status"}, timeout=0.3) is not None:
            return True
        time.sleep(0.05)
    return False


def ensure_daemon() -> bool:
    if request({"cmd": "status"}, timeout=0.3) is not None:
        return True
    return _spawn_daemon()


def _handle(daemon: Daemon, req: dict[str, Any]) -> dict[str, Any]:
    cmd = str(req.get("cmd", ""))
    if cmd == "status":
        return daemon.status()
    if cmd == "start":
        return daemon.start(
            source=str(req.get("source", "mic")),
            mode=str(req.get("mode", "note")),
            language=str(req.get("language", "auto")),
            device=str(req.get("device", "")),
            auto_paste=bool(req.get("autoPaste", False)),
            nano=bool(req.get("nano", False)),
        )
    if cmd == "stop":
        return daemon.stop(background=True)
    if cmd == "toggle":
        return daemon.toggle(
            background=True,
            source=str(req.get("source", "mic")),
            mode=str(req.get("mode", "note")),
            language=str(req.get("language", "auto")),
            device=str(req.get("device", "")),
            auto_paste=bool(req.get("autoPaste", False)),
            nano=bool(req.get("nano", False)),
        )
    if cmd == "summary":
        return daemon.summarize_last(str(req.get("text", "")), background=True)
    if cmd == "list":
        return {"ok": True, "items": daemon.list_transcripts()}
    if cmd == "copy":
        return {"ok": copy_to_clipboard(str(req.get("text", "")))}
    if cmd == "paste":
        return {"ok": paste_text(str(req.get("text", "")))}
    if cmd == "shutdown":
        return {"ok": True, "state": "shutdown"}
    return {"ok": False, "error": f"unknown command: {cmd}"}


def serve() -> int:
    if os.path.dirname(SOCKET_PATH) == RUNTIME_DIR:
        _load("ai_core").ensure_runtime_dir(RUNTIME_DIR)  # 0700, ours, not a symlink
    else:
        _Path(SOCKET_PATH).parent.mkdir(parents=True, exist_ok=True)      # MACSHELL_TRANSCRIBE_SOCKET override
    fcntl = _lazy("fcntl")
    lock_file = os.fdopen(_load("ai_core").open_secure_file(LOCK_PATH, os.O_WRONLY | os.O_CREAT, 0o600), "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock_file.close()
        return 0  # another daemon already owns the socket
    try:
        if _Path(SOCKET_PATH).exists():
            _Path(SOCKET_PATH).unlink()
    except OSError:
        pass

    daemon = Daemon()
    stop_event = _threading().Event()
    server = _socket().socket(_socket().AF_UNIX, _socket().SOCK_STREAM)
    server.settimeout(0.5)

    def cleanup() -> None:
        daemon.cleanup()
        try:
            server.close()
        except OSError:
            pass
        try:
            _Path(SOCKET_PATH).unlink()
        except OSError:
            pass

    _lazy("atexit").register(cleanup)

    def on_signal(_signum: int, _frame: Any) -> None:
        stop_event.set()

    _signal().signal(_signal().SIGTERM, on_signal)
    _signal().signal(_signal().SIGINT, on_signal)

    old_umask = os.umask(0o177)                           # the socket is 0600 from the moment it exists
    try:
        server.bind(str(SOCKET_PATH))
    finally:
        os.umask(old_umask)
    server.listen(8)
    try:
        while not stop_event.is_set():
            try:
                conn, _ = server.accept()
            except _socket().timeout:
                continue
            except OSError:
                break
            with conn:
                try:
                    raw = _recv_line(conn)
                    req = _json().loads(raw) if raw else {}
                    if not isinstance(req, dict):
                        req = {}
                    resp = _handle(daemon, req)
                    conn.sendall((_json().dumps(resp, ensure_ascii=False) + "\n").encode())
                    if req.get("cmd") == "shutdown":
                        stop_event.set()
                except (OSError, ValueError, _json().JSONDecodeError) as err:
                    try:
                        conn.sendall((_json().dumps({"ok": False, "error": str(err)}) + "\n").encode())
                    except OSError:
                        pass
    finally:
        daemon.cleanup()
        try:
            server.close()
        except OSError:
            pass
        try:
            _Path(SOCKET_PATH).unlink()
        except OSError:
            pass
        lock_file.close()
    return 0


def _print(payload: dict[str, Any]) -> None:
    print(_json().dumps(payload, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw:
        sys.stderr.write("usage: live-transcribe.py <start|toggle|stop|status|list|summary|copy|paste|serve|shutdown>\n")
        return 2
    class _Args:
        pass
    args = _Args()
    args.cmd = raw[0]
    args.source = "mic"
    args.mode = "note"
    args.language = "auto"
    args.device = ""
    args.auto_paste = False
    args.nano = False
    args.text = ""
    if args.cmd in ("start", "toggle"):
        i = 1
        while i < len(raw):
            tok = raw[i]
            if tok in ("--source", "--mode", "--language", "--device") and i + 1 < len(raw):
                val = raw[i + 1]
                if tok == "--source" and val not in ("mic", "system"):
                    sys.stderr.write("invalid --source\n")
                    return 2
                if tok == "--mode" and val not in ("note", "dictation"):
                    sys.stderr.write("invalid --mode\n")
                    return 2
                setattr(args, tok[2:], val)
                i += 2
                continue
            if tok == "--auto-paste":
                args.auto_paste = True
            elif tok == "--nano":
                args.nano = True
            else:
                sys.stderr.write(f"unknown option: {tok}\n")
                return 2
            i += 1
    elif args.cmd == "summary":
        if len(raw) >= 3 and raw[1] == "--text":
            args.text = raw[2]
    elif args.cmd in ("copy", "paste"):
        if len(raw) >= 2:
            args.text_pos = raw[1]
    elif args.cmd not in ("stop", "status", "list", "serve", "shutdown"):
        sys.stderr.write(f"unknown command: {args.cmd}\n")
        return 2

    if args.cmd == "serve":
        return serve()

    if args.cmd == "status":
        resp = request({"cmd": "status"})
        if resp is None:
            idle = Daemon().status()
            idle.update({"ok": True, "running": False})
            _print(idle)
        else:
            resp["running"] = True
            _print(resp)
        return 0

    if args.cmd == "start":
        if not ensure_daemon():
            _print({"ok": False, "error": "could not start transcription daemon"})
            return 1
        resp = request({
            "cmd": "start", "source": args.source, "mode": args.mode,
            "language": args.language, "device": args.device,
            "autoPaste": args.auto_paste, "nano": args.nano,
        }, timeout=8)
        _print(resp or {"ok": False, "error": "daemon did not answer"})
        return 0 if resp and resp.get("ok") else 1

    if args.cmd == "toggle":
        if not ensure_daemon():
            _print({"ok": False, "error": "could not start transcription daemon"})
            return 1
        resp = request({
            "cmd": "toggle", "source": args.source, "mode": args.mode,
            "language": args.language, "device": args.device,
            "autoPaste": args.auto_paste, "nano": args.nano,
        }, timeout=8)
        resp = _await_idle(resp)
        _print(resp or {"ok": False, "error": "daemon did not answer"})
        return 0 if resp and resp.get("ok") else 1

    if args.cmd == "stop":
        resp = _await_idle(request({"cmd": "stop"}, timeout=15))
        if resp is None:
            _print({"ok": False, "error": "not recording"})
            return 1
        _print(resp)
        return 0 if resp.get("ok") else 1

    if args.cmd == "summary":
        if args.text:
            try:
                _print({"ok": True, "summary": summarize_text(args.text)})
                return 0
            except Exception as err:  # noqa: BLE001
                _print({"ok": False, "error": _text(err)})
                return 1
        resp = _await_idle(request({"cmd": "summary"}, timeout=8))
        if resp is None:
            _print({"ok": False, "error": "transcription daemon is not running"})
            return 1
        _print(resp)
        return 0 if resp.get("ok") else 1

    if args.cmd == "list":
        resp = request({"cmd": "list"}, timeout=5)
        if resp is None:
            _print({"ok": True, "items": Daemon().list_transcripts()})
        else:
            _print(resp)
        return 0

    if args.cmd == "copy":
        text = getattr(args, "text_pos", None) if getattr(args, "text_pos", None) is not None else sys.stdin.read()
        _print({"ok": copy_to_clipboard(text)})
        return 0

    if args.cmd == "paste":
        text = getattr(args, "text_pos", None) if getattr(args, "text_pos", None) is not None else sys.stdin.read()
        _print({"ok": paste_text(text)})
        return 0

    if args.cmd == "shutdown":
        _print(request({"cmd": "shutdown"}, timeout=3) or {"ok": True, "state": "not running"})
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
