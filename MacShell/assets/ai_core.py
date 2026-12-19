"""Shared low-level runtime, IPC and HTTP helpers for the MacShell AI helpers.

Only os/sys/time are imported eagerly; every heavier stdlib module (json, socket, http.client,
urllib.parse, tempfile, shutil, secrets, ctypes, pathlib, fcntl, subprocess) is loaded on first
use. The hot CLI/client paths therefore pay for the Python interpreter and nothing else.
"""

from __future__ import annotations

import os
import sys
import time

_MODS: dict = {}


def lazy(name: str):
    mod = _MODS.get(name)
    if mod is None:
        mod = __import__(name, fromlist=["*"])
        _MODS[name] = mod
    return mod


def load_runtime(here: str, script: str = "shell-ai.py"):
    """Load ai_runtime.py next to the calling script without writing bytecode."""
    util = lazy("importlib.util")
    path = os.path.join(str(here), "ai_runtime.py")
    spec = util.spec_from_file_location("macshell_ai_runtime", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"ai_runtime.py not found next to {script}")
    mod = util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


def home() -> str:
    return os.environ.get("HOME") or os.path.expanduser("~")


def config_home() -> str:
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(home(), ".config")


def runtime_dir() -> str:
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg:
        return xdg
    run_user = f"/run/user/{os.getuid()}"
    try:
        st = os.lstat(run_user)
        stat = lazy("stat")
        if stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and (stat.S_IMODE(st.st_mode) & 0o077) == 0:
            return run_user
    except OSError:
        pass
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(home(), ".local", "state")
    return os.path.join(state, "macshell", "run")


def ensure_runtime_dir(path=None) -> str:
    rd = os.fspath(path) if path is not None else runtime_dir()
    stat = lazy("stat")
    uid = os.getuid()
    try:
        os.lstat(rd)
    except FileNotFoundError:
        parent = os.path.dirname(rd.rstrip("/")) or "/"
        os.makedirs(parent, exist_ok=True)
        try:
            os.mkdir(rd, 0o700)
        except FileExistsError:
            pass
    try:
        fd = os.open(rd, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as e:
        raise PermissionError(f"runtime directory is not a real directory: {rd}") from e
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise PermissionError(f"runtime directory is not a real directory: {rd}")
        if st.st_uid != uid:
            raise PermissionError(f"runtime directory not owned by uid {uid}: {rd}")
        if stat.S_IMODE(st.st_mode) & 0o077:
            os.fchmod(fd, 0o700)
            st = os.fstat(fd)
            if st.st_uid != uid or (stat.S_IMODE(st.st_mode) & 0o077):
                raise PermissionError(f"runtime directory permissions are not 0700: {rd}")
    finally:
        os.close(fd)
    return rd


def open_secure_file(path, flags: int, mode: int = 0o600) -> int:
    stat = lazy("stat")
    fd = os.open(os.fspath(path), flags | os.O_NOFOLLOW, mode)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            raise PermissionError(f"insecure runtime file: {path}")
        if stat.S_IMODE(st.st_mode) != mode:
            os.fchmod(fd, mode)
        return fd
    except Exception:
        os.close(fd)
        raise


def request_read_deadline(default: float = 5.0) -> float:
    """Monotone per-request read deadline; MACSHELL_REQUEST_READ_DEADLINE allows a fast unit-test override."""
    raw = os.environ.get("MACSHELL_REQUEST_READ_DEADLINE")
    if raw:
        try:
            value = float(raw)
        except ValueError:
            value = default
        if value == value and 0.05 <= value <= 60.0:
            return value
    return default


def bind_unix_listener(sock_path, backlog: int = 64, mode: int = 0o600):
    """Atomic bind: bind(tmp) -> chmod(0600) -> listen(64) -> replace(sock), returning (srv, bound_inode)."""
    socket = lazy("socket")
    path = os.fspath(sock_path)
    tmp = path + ".tmp"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        old = os.umask(0o177)
        try:
            srv.bind(tmp)
        finally:
            os.umask(old)
        os.chmod(tmp, mode)
        srv.listen(backlog)
        os.replace(tmp, path)
    except BaseException:
        try:
            srv.close()
        except OSError:
            pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        bound_inode = os.stat(path).st_ino
    except OSError:
        bound_inode = None
    return srv, bound_inode


def socket_matches(path, bound_inode) -> bool:
    """True while `path` is still this daemon's socket inode (stale-socket / replacement check)."""
    try:
        st = os.lstat(os.fspath(path))
    except OSError:
        return False
    stat = lazy("stat")
    return bool(stat.S_ISSOCK(st.st_mode) and bound_inode is not None and st.st_ino == bound_inode)


def inotify_watch_dir(path) -> int:
    """Watch a directory for socket unlink/replace events; returns a non-blocking fd or -1 when unavailable.

    Selecting on this fd keeps stale-socket detection event-driven: 0 idle wakeups, immediate orphan exit.
    """
    try:
        ctypes = lazy("ctypes")
        libc = ctypes.CDLL(None, use_errno=True)
        fd = libc.inotify_init1(0o2000000 | 0o4000)        # IN_CLOEXEC | IN_NONBLOCK
        if fd < 0:
            return -1
        IN_ATTRIB, IN_MOVED_FROM, IN_MOVED_TO, IN_CREATE, IN_DELETE = 0x4, 0x40, 0x80, 0x100, 0x200
        mask = IN_ATTRIB | IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE | IN_DELETE
        wd = libc.inotify_add_watch(fd, os.fsencode(os.fspath(path)), mask)
        if wd < 0:
            os.close(fd)
            return -1
        return fd
    except Exception:
        return -1


def drain_inotify(fd: int) -> None:
    if fd < 0:
        return
    while True:
        try:
            data = os.read(fd, 4096)
        except (BlockingIOError, OSError):
            return
        if not data:
            return


def unlink_if_same_inode(path, bound_inode) -> None:
    """Unlink only our own socket: a replacement daemon's socket must survive a late cleanup."""
    try:
        st = os.lstat(os.fspath(path))
    except OSError:
        return
    if bound_inode is not None and st.st_ino == bound_inode:
        try:
            os.unlink(os.fspath(path))
        except OSError:
            pass


def set_pdeathsig() -> None:
    try:
        ctypes = lazy("ctypes")
        signal = lazy("signal")
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM)
    except OSError:
        pass


def exit_on_signal(*_args) -> None:
    raise SystemExit(0)


def free_port() -> int:
    socket = lazy("socket")
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def endpoint_ok(url: str):
    try:
        parts = lazy("urllib.parse").urlsplit(url)
        port = parts.port or 80
    except ValueError:
        return None
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        return None
    return ("127.0.0.1" if parts.hostname == "localhost" else parts.hostname, port)


def json_load(path, default=None):
    try:
        with open(os.fspath(path), "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return default
    try:
        return lazy("json").loads(text)
    except ValueError:
        return default


def atomic_write_private(path, raw: dict, json_mod=None) -> None:
    path = os.fspath(path)
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    tempfile = lazy("tempfile")
    json = json_mod or lazy("json")
    fd, tmp_name = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(raw, indent=2, allow_nan=False))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def locked_update_json(path, mutate) -> dict:
    """Serialise a read-modify-write of a private JSON file; returns the stored dict."""
    path = os.fspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fcntl = lazy("fcntl")
    lock_fd = open_secure_file(path + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    lock = os.fdopen(lock_fd, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        raw = json_load(path)
        if not isinstance(raw, dict):
            raw = {}
        mutate(raw)
        atomic_write_private(path, raw)
    finally:
        try:
            fcntl.flock(lock, fcntl.LOCK_UN)
        except OSError:
            pass
        lock.close()
    return raw


def http_json(host: str, port: int, method: str, path: str, body: dict | None, key: str,
              timeout: float) -> tuple[int, dict]:
    json = lazy("json")
    http_client = lazy("http.client")
    conn = http_client.HTTPConnection(host, port, timeout=timeout)
    try:
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = "Bearer " + key
        conn.request(method, path, json.dumps(body, allow_nan=False) if body is not None else None, headers)
        r = conn.getresponse()
        data = r.read(256 * 1024)
        try:
            return r.status, json.loads(data or b"{}")
        except (ValueError, RecursionError):
            return r.status, {}
    finally:
        conn.close()


def socket_request(sock_path: str, payload: bytes, timeout: float) -> bytes:
    """Send one NDJSON request and read its reply line with a monotone deadline and a 4 MiB hard cap."""
    socket = lazy("socket")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    deadline = time.monotonic() + max(0.0, float(timeout))
    try:
        s.settimeout(max(0.05, deadline - time.monotonic()))
        s.connect(sock_path)
        s.sendall(payload)
        buf = b""
        while b"\n" not in buf:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("socket_request timed out")
            s.settimeout(max(0.05, remaining))
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
            if len(buf) > NDJSON_MAX_LINE:
                raise ValueError("NDJSON reply exceeds the 4 MiB cap")
        return buf
    finally:
        s.close()


def request_unix(sock_path: str, req: dict, timeout: float):
    json = lazy("json")
    buf = socket_request(sock_path, json.dumps(req, separators=(",", ":"), allow_nan=False).encode() + b"\n", timeout)
    try:
        return json.loads(buf.split(b"\n", 1)[0] or b"null")
    except RecursionError as e:
        raise ValueError("nested JSON reply") from e


def open_unix(sock_path: str, req: dict, timeout: float):
    """Connect and send one request line; the caller reads the reply lines and closes the socket."""
    socket = lazy("socket")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    deadline = time.monotonic() + max(0.0, float(timeout))
    try:
        s.settimeout(max(0.05, deadline - time.monotonic()))
        s.connect(sock_path)
        s.sendall(lazy("json").dumps(req, separators=(",", ":"), allow_nan=False).encode() + b"\n")
    except BaseException:
        s.close()
        raise
    return s


_DAEMONS: list = []


def spawn_daemon(argv: list[str], preexec=None) -> None:
    """Start a detached helper daemon. A persistent client keeps the handles and reaps daemons that idled out."""
    _DAEMONS[:] = [p for p in _DAEMONS if p.poll() is None]
    subprocess = lazy("subprocess")
    _DAEMONS.append(subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True, preexec_fn=preexec))


def with_daemon(call, spawn, wait: float = 3.0):
    """Run call(); when no daemon listens yet, spawn() one and retry until it accepts."""
    try:
        return call()
    except (ConnectionRefusedError, FileNotFoundError):
        pass
    spawn()
    end = time.monotonic() + wait
    delay = 0.002
    while time.monotonic() < end:
        try:
            return call()
        except (ConnectionRefusedError, FileNotFoundError):
            time.sleep(delay)
            if delay < 0.02:
                delay *= 2
    raise ConnectionRefusedError("daemon did not start")


def terminate_group(proc) -> None:
    """SIGTERM a model server's process group, SIGKILL it when it does not exit. Safe on None and exited."""
    if proc is None or proc.poll() is not None:
        return
    signal = lazy("signal")
    subprocess = lazy("subprocess")
    for sig, grace, direct in ((signal.SIGTERM, 10, proc.terminate), (signal.SIGKILL, 5, proc.kill)):
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            direct()
        try:
            proc.wait(grace)
            return
        except subprocess.TimeoutExpired:
            pass


class _WatchEvent:
    """Event with synchronous watcher callbacks: cancels wake blocked HTTP guards without polling."""

    def __init__(self) -> None:
        threading = lazy("threading")
        self._ev = threading.Event()
        self._lock = threading.Lock()
        self._watchers: set = set()

    def is_set(self) -> bool:
        return self._ev.is_set()

    def wait(self, timeout=None):
        return self._ev.wait(timeout)

    def set(self) -> None:
        self._ev.set()
        with self._lock:
            watchers = list(self._watchers)
        for cb in watchers:
            try:
                cb()
            except Exception:
                pass

    def clear(self) -> None:
        self._ev.clear()

    def add_watcher(self, cb) -> None:
        with self._lock:
            if not self._ev.is_set():
                self._watchers.add(cb)

    def remove_watcher(self, cb) -> None:
        with self._lock:
            self._watchers.discard(cb)


class CancelGate:
    """Decides which queued generation may still run.

    A cancel, or a request that supersedes the ones before it, outdates every ticket handed out earlier and stops
    the running generation through `event`. Clearing the event and checking the ticket happen under one lock, so
    a cancel that arrives while a job is being picked up is never lost.
    """

    def __init__(self) -> None:
        threading = lazy("threading")
        self._lock = threading.Lock()
        self._seq = 0
        self.event = _WatchEvent()

    def ticket(self) -> int:
        return self._seq

    def supersede(self) -> int:
        with self._lock:
            self._seq += 1
            self.event.set()
            return self._seq

    def begin(self, ticket: int) -> bool:
        with self._lock:
            if ticket != self._seq:
                return False
            self.event.clear()
            return True


def _load_ndjson_client():
    util = lazy("importlib.util")
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ndjson_client.py")
    spec = util.spec_from_file_location("macshell_ndjson_client", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("ndjson_client.py not found next to ai_core.py")
    mod = util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


_NDJSON_CLIENT = _load_ndjson_client()
NdjsonClient = _NDJSON_CLIENT.NdjsonClient      # single source of truth: ndjson_client.NdjsonClient
NDJSON_MAX_LINE = _NDJSON_CLIENT.NDJSON_MAX_LINE
CLIENT_IDLE = _NDJSON_CLIENT.CLIENT_IDLE


# ── shared shell-config + small-model discovery ─────────────────────────────

SHELL_CONFIG_KEYS = {
    "aiEnabled": bool, "aiModel": str, "aiEndpoint": str, "aiIdleSec": int, "contentDirs": list,
    "aiTinyEnabled": bool, "aiTinyModel": str, "aiVisionEnabled": bool, "aiVisionModel": str,
    "aiVisionMmproj": str, "aiVisionEndpoint": str,
    "notifAiEnabled": bool, "notifAiSummary": bool, "notifAiPriority": bool, "notifAiReplies": bool,
    "notifAiModel": str, "notifAiIdleSec": int,
}
SHELL_DEFAULTS = {
    "aiEnabled": False, "aiModel": "", "aiEndpoint": "", "aiIdleSec": 300, "contentDirs": [],
    "aiTinyEnabled": True, "aiTinyModel": "", "aiVisionEnabled": True, "aiVisionModel": "",
    "aiVisionMmproj": "", "aiVisionEndpoint": "",
    "notifAiEnabled": False, "notifAiSummary": True, "notifAiPriority": False, "notifAiReplies": True,
    "notifAiModel": "", "notifAiIdleSec": 120,
}


def shell_config_path() -> str:
    return os.path.join(config_home(), "macbar", "spotlight-content.json")


_SHELL_CONFIG_CACHE: list = [None, None]     # [stat key, parsed defaults-merged config]
_SHELL_CONFIG_LOCK = None


def _shell_config_copy(cfg: dict) -> dict:
    out = dict(cfg)
    out["contentDirs"] = list(cfg.get("contentDirs") or [])
    return out


def load_shell_config() -> dict:
    """Parsed spotlight-content.json, stat-cached per (path, ino, size, mtime_ns); callers get a copy."""
    path = shell_config_path()
    try:
        st = os.stat(path)
    except OSError:
        key, raw = None, {}
    else:
        key = (path, st.st_ino, st.st_size, st.st_mtime_ns)
        if _SHELL_CONFIG_CACHE[0] == key and _SHELL_CONFIG_CACHE[1] is not None:
            return _shell_config_copy(_SHELL_CONFIG_CACHE[1])
        raw = json_load(path, {})
    cfg = dict(SHELL_DEFAULTS)
    if isinstance(raw, dict):
        for k, typ in SHELL_CONFIG_KEYS.items():
            v = raw.get(k)
            if isinstance(v, typ) and not (typ is int and isinstance(v, bool)):
                cfg[k] = v
    cfg["aiIdleSec"] = max(30, min(3600, int(cfg["aiIdleSec"])))
    cfg["notifAiIdleSec"] = max(15, min(3600, int(cfg["notifAiIdleSec"])))
    cfg["contentDirs"] = [d for d in cfg["contentDirs"] if isinstance(d, str) and d.strip()][:8]
    if key is not None:
        global _SHELL_CONFIG_LOCK
        if _SHELL_CONFIG_LOCK is None:
            _SHELL_CONFIG_LOCK = lazy("threading").Lock()
        with _SHELL_CONFIG_LOCK:
            _SHELL_CONFIG_CACHE[:] = [key, dict(cfg)]
    return _shell_config_copy(cfg)


def save_shell_config_key(key: str, value: str) -> dict:
    if key not in SHELL_CONFIG_KEYS:
        raise SystemExit("unknown key")
    typ = SHELL_CONFIG_KEYS[key]
    if typ is bool:
        v = value.strip().lower() in ("1", "true", "yes", "on")
    elif typ is int:
        try:
            v = int(value)
        except (TypeError, ValueError):
            raise SystemExit("value must be an integer")
    elif typ is list:
        parts, cur = [], []
        for ch in value:
            if ch in ",\r\n":
                parts.append("".join(cur).strip())
                cur = []
            else:
                cur.append(ch)
        parts.append("".join(cur).strip())
        v = [d for d in parts if d][:8]
    else:
        v = value.strip()[:1024]
    locked_update_json(shell_config_path(), lambda raw: raw.__setitem__(key, v))
    return load_shell_config()


def _is_aux_gguf(filename: str) -> bool:
    n = filename.lower()
    if n.startswith("mmproj") or "-mmproj" in n or n.startswith(("mtp-", "mtp_", "draft-", "draft_")):
        return True
    for token in ("mtp", "draft"):
        start = 0
        while True:
            i = n.find(token, start)
            if i < 0:
                break
            start = i + 1
            before = i == 0 or n[i - 1] in "-_."
            j = i + len(token)
            after = j == len(n) or n[j] in "-_." or n.startswith(".gguf", j)
            if before and after:
                return True
    if n.endswith(".gguf"):
        stem = n[:-5]
        i = stem.rfind("-")
        while i >= 0:
            parts = stem[i + 1:].split("-of-")
            if len(parts) == 2 and len(parts[0]) == 5 and len(parts[1]) == 5 and parts[0].isdigit() and parts[1].isdigit():
                return True
            i = stem.rfind("-", 0, i)
    return False


def model_root() -> str:
    return os.environ.get("MACSHELL_MODELS_DIR") or os.path.join(home(), "models")


def _is_chat_gguf(path: str) -> bool:
    """False for router, embedding, vision and STT GGUFs that share ~/models with the chat models (AI-BUG-010)."""
    p = path.lower()
    tokens = ("shell-ai-tiny", "phase2d_orpo", "/router", "router-", "-router",
              "/embed/", "embedding", "e5-small", "bge-m3", "jina", "qwen3-embedding",
              "/vision/", "vision-", "qwen3vl", "smolvlm", "minicpm-v", "mmproj", "-vl-", "vl-instruct",
              "/stt/", "cohere", "whisper", "parakeet", "transcribe")
    return not any(t in p for t in tokens)


def find_models(runtime=None) -> list[dict]:
    root = model_root()
    out = []
    try:
        with os.scandir(root) as top:
            subdirs = [e.path for e in top if e.is_dir(follow_symlinks=True)]
        for sub in subdirs:
            candidates = []
            try:
                with os.scandir(sub) as d1:
                    for e in d1:
                        if e.is_file(follow_symlinks=True) and e.name.lower().endswith(".gguf"):
                            candidates.append(e.path)
                        elif e.is_dir(follow_symlinks=True):
                            try:
                                with os.scandir(e.path) as d2:
                                    for f in d2:
                                        if f.is_file(follow_symlinks=True) and f.name.lower().endswith(".gguf"):
                                            candidates.append(f.path)
                            except OSError:
                                pass
            except OSError:
                continue
            for p in candidates:
                name = os.path.basename(p)
                if _is_aux_gguf(name) or not _is_chat_gguf(p):
                    continue
                try:
                    size = os.stat(p).st_size
                except OSError:
                    continue
                if 0 < size <= 5 * 1024 ** 3:
                    out.append({"path": p, "name": os.path.splitext(name)[0], "size": size})
    except OSError:
        pass
    if runtime is None:
        runtime = load_runtime(os.path.dirname(os.path.abspath(__file__)))
    rel = runtime.DEFAULT_MODELS.get("text", "")
    rec = os.path.join(root, rel) if rel else ""
    if rec and os.path.isfile(rec) and not any(m["path"] == rec for m in out):
        try:
            size = os.stat(rec).st_size
        except OSError:
            size = 0
        if 0 < size <= 5 * 1024 ** 3:
            out.append({"path": rec, "name": os.path.splitext(os.path.basename(rec))[0], "size": size})
    out.sort(key=lambda m: m["size"])
    if rec and any(m["path"] == rec for m in out):
        out = [m for m in out if m["path"] == rec] + [m for m in out if m["path"] != rec]
    return out[:12]


def listening_inodes(port: int) -> set[str]:
    inodes: set[str] = set()
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(name, "r", encoding="ascii", errors="replace") as f:
                next(f, None)
                for line in f:
                    parts = line.split()
                    if len(parts) < 10 or parts[3] != "0A":
                        continue
                    try:
                        if int(parts[1].rsplit(":", 1)[1], 16) == port:
                            inodes.add(parts[9])
                    except (ValueError, IndexError):
                        continue
        except OSError:
            continue
    return inodes


def cpu_llama_prefix(server_override: str | None = None, system_llama: str = "/usr/bin/llama-server") -> list[str]:
    """Executable prefix for a CPU-only llama-server (-ngl 0 --device none).

    It runs the real binary directly: the `llama-server` on PATH can be the gpu-job wrapper, which would take the
    exclusive GPU lock (blocking real GPU jobs) and wait out gpu-job's admission window for a server that needs no GPU.
    """
    override = server_override if server_override is not None else os.environ.get("MACSHELL_LLAMA_SERVER", "")
    if override:
        return [override]
    if os.path.isfile(system_llama) and os.access(system_llama, os.X_OK):
        return [system_llama]
    return ["llama-server"]


_PROC_OWNED_CACHE: dict = {}            # (port, pid, start_time) -> (inodes, holder fds)
_PROC_START_CACHE: dict = {}            # (pid, /proc/pid dir inode, ctime_ns) -> starttime
_PROC_OWNED_LOCK = None
_PROC_OWNED_MAX = 512


def _proc_start_time(pid: int) -> int | None:
    global _PROC_OWNED_LOCK
    if _PROC_OWNED_LOCK is None:
        _PROC_OWNED_LOCK = lazy("threading").Lock()
    try:
        st = os.stat(f"/proc/{pid}")
    except OSError:
        return None
    ident = (pid, st.st_ino, st.st_ctime_ns)
    with _PROC_OWNED_LOCK:
        hit = _PROC_START_CACHE.get(ident)
    if hit is not None:
        return hit
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="ascii", errors="replace") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        start = int(fields[19])         # field 22: starttime tick, guards against PID reuse
    except (OSError, IndexError, ValueError):
        return None
    with _PROC_OWNED_LOCK:
        _PROC_START_CACHE[ident] = start
        while len(_PROC_START_CACHE) > _PROC_OWNED_MAX:
            _PROC_START_CACHE.pop(next(iter(_PROC_START_CACHE)))
    return start


def _listening_endpoints(port: int, inodes: set[str]) -> list:
    """Local (family, address) endpoints for the listeners of `port` whose inode is in `inodes`."""
    struct = lazy("struct")
    sock = lazy("socket")
    endpoints: list = []
    seen: set = set()
    for name, family in (("/proc/net/tcp", sock.AF_INET), ("/proc/net/tcp6", sock.AF_INET6)):
        try:
            with open(name, "r", encoding="ascii", errors="replace") as f:
                next(f, None)
                for line in f:
                    parts = line.split()
                    if len(parts) < 10 or parts[3] != "0A" or parts[9] not in inodes:
                        continue
                    host_hex, port_hex = parts[1].rsplit(":", 1)
                    try:
                        if int(port_hex, 16) != port:
                            continue
                        raw = bytes.fromhex(host_hex)
                        # /proc prints each 32-bit word in host (little-endian) byte order.
                        words = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))
                        addr = sock.inet_ntop(family, words)
                    except (ValueError, OSError):
                        continue
                    if (family, addr) not in seen:
                        seen.add((family, addr))
                        endpoints.append((family, addr))
        except OSError:
            continue
    return endpoints


def _port_shared_by_reuseport(port: int, inodes: set[str]) -> bool:
    """True unless every listener endpoint on `port` is exclusive to its owner socket.

    A new listener can only join the port if the existing socket set SO_REUSEPORT (same address, same uid).
    Probing once when caching a positive proof keeps that proof sound: shared/reuseport ports are simply not
    cached positive. Any probe error is treated as shared (conservative, no cache).
    """
    sock = lazy("socket")
    for family, addr in _listening_endpoints(port, inodes):
        probe = sock.socket(family, sock.SOCK_STREAM)
        try:
            probe.setsockopt(sock.SOL_SOCKET, sock.SO_REUSEPORT, 1)
            if family == sock.AF_INET6:
                probe.setsockopt(sock.IPPROTO_IPV6, sock.IPV6_V6ONLY, 1)
            probe.bind((addr, port))
            return True                 # another listener joined: the positive proof must not be cached
        except OSError as exc:
            if getattr(exc, "errno", None) != lazy("errno").EADDRINUSE:
                return True             # unknown state: stay conservative and skip the cache
        finally:
            probe.close()
    return False


def _holders_still_own(holders: tuple, pid: int, start_time: int | None) -> bool:
    for holder_pid, holder_start, fd_path, inode in holders:
        if holder_pid != pid:
            if holder_start is None or _proc_start_time(holder_pid) != holder_start:
                return False
        try:
            target = os.readlink(fd_path)
        except OSError:
            return False
        if target != f"socket:[{inode}]":
            return False
    return True


def port_owned_by_process_group(port: int, pid: int) -> bool:
    """True when every listener on `port` belongs to the process tree we started as `pid`.

    Ours means: in pid's process group, or a descendant of pid. Launchers such as gpu-job start the real server in a
    new session (own pgid) as their child, so the process group alone rejects every server they run. A listener of
    any other process fails the check. Positive proofs are cached per (port, pid, start_time) together with the
    holder fd paths and listener inodes: a lease then just re-reads those few fd links instead of a full /proc scan.
    Shared (SO_REUSEPORT) ports are never cached positive, so a foreign listener that joins later is always seen.
    """
    # os.getpgid(0) returns the caller's own process group instead of raising, so pid=0 must be rejected here
    # (AI2-BUG-008). The same holds for a negative pid or a bool accidentally passed as int.
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    start_time = _proc_start_time(pid)
    key = (port, pid, start_time) if start_time is not None else None
    if key is not None:
        with _PROC_OWNED_LOCK:
            hit = _PROC_OWNED_CACHE.get(key)
        if hit is not None:
            inodes, holders = hit
            if _holders_still_own(holders, pid, start_time):
                return True
            with _PROC_OWNED_LOCK:
                _PROC_OWNED_CACHE.pop(key, None)
    inodes = listening_inodes(port)
    if not inodes:
        return False
    try:
        want_pgid = os.getpgid(pid)
    except OSError:
        return False
    children: dict[int, list[int]] = {}
    starts: dict[int, int | None] = {pid: start_time}
    ours = {pid}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", "r", encoding="ascii", errors="replace") as f:
                stat_fields = f.read().rsplit(")", 1)[1].split()
            ppid, pgid = int(stat_fields[1]), int(stat_fields[2])
            starts[int(entry)] = int(stat_fields[19])
        except (OSError, IndexError, ValueError):
            continue
        children.setdefault(ppid, []).append(int(entry))
        if pgid == want_pgid:
            ours.add(int(entry))
    tree, todo = {pid}, [pid]
    while todo:
        for child in children.get(todo.pop(), ()):
            if child not in tree:
                tree.add(child)
                todo.append(child)
    ours |= tree
    found: set[str] = set()
    owners: dict[str, tuple] = {}
    for proc_pid in ours:
        fd_dir = f"/proc/{proc_pid}/fd"
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(f"{fd_dir}/{fd}")
            except OSError:
                continue
            if target.startswith("socket:[") and target[8:-1] in inodes:
                inode = target[8:-1]
                found.add(inode)
                if inode not in owners:
                    owners[inode] = (proc_pid, starts.get(proc_pid), f"{fd_dir}/{fd}", inode)
    ok = bool(found) and found == inodes
    if ok and key is not None and not _port_shared_by_reuseport(port, inodes):
        holders = tuple(owners[inode] for inode in sorted(inodes))
        if all(h[1] is not None or h[0] == pid for h in holders):
            with _PROC_OWNED_LOCK:
                _PROC_OWNED_CACHE[key] = (frozenset(inodes), holders)
                while len(_PROC_OWNED_CACHE) > _PROC_OWNED_MAX:
                    _PROC_OWNED_CACHE.pop(next(iter(_PROC_OWNED_CACHE)))
    return ok
