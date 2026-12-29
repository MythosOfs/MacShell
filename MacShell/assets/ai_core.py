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
    """Load ai_runtime.py next to the calling script through the shared bytecode cache."""
    path = os.path.join(str(here), "ai_runtime.py")
    if not os.path.isfile(path):
        raise RuntimeError(f"ai_runtime.py not found next to {script}")
    return _launcher_boot()["load_core_module"]("macshell_ai_runtime", path)


def home() -> str:
    return os.environ.get("HOME") or os.path.expanduser("~")


def config_home() -> str:
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(home(), ".config")


_LAUNCHER_BOOT = None


def _launcher_boot():
    global _LAUNCHER_BOOT
    if _LAUNCHER_BOOT is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_launcher_boot.py")
        ns = {"__name__": "macshell_launcher_boot", "__file__": path, "__package__": None}
        with open(path, "r", encoding="utf-8") as fh:
            exec(compile(fh.read(), path, "exec"), ns)
        _LAUNCHER_BOOT = ns
    return _LAUNCHER_BOOT


def runtime_dir() -> str:
    return _launcher_boot()["runtime_dir"]()


def which(name: str, env=None, *, cached: bool = False) -> str:
    return _launcher_boot()["which"](name, env=env, cached=cached)


def clear_which_cache() -> None:
    _launcher_boot()["clear_which_cache"]()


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
    fd = os.open(os.fspath(path), flags | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), mode)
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


def open_lock_fd(path, mode: int = 0o600) -> int:
    """Open or create a symlink-safe 0600 lock file fd (re-exported from inotify_core)."""
    return _inotify_core().open_lock_fd(path, mode=mode)


def open_lock_file(path, file_mode: str = "a+", mode: int = 0o600):
    """Open or create a symlink-safe 0600 lock file handle (re-exported from inotify_core)."""
    return _inotify_core().open_lock_file(path, file_mode=file_mode, mode=mode)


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


_BIND_SEQ = 0


def _bind_lock():
    threading = lazy("threading")
    return _MODS.setdefault("__bind_lock", threading.Lock())


def _bind_tmp_path(path: str, seq: int) -> str:
    rand = os.urandom(3).hex()
    tmp = f"{path}.{os.getpid()}.{seq}.{rand}.tmp"
    if len(tmp.encode("utf-8")) <= 107:
        return tmp
    token = f"{os.getpid() & 0xFFFF:x}{seq:x}{rand}"
    tmp = f"{path}.{token}.tmp"
    if len(tmp.encode("utf-8")) <= 107:
        return tmp
    tmp = f"{path}.{token}"
    if len(tmp.encode("utf-8")) <= 107:
        return tmp
    parent = os.path.dirname(path) or "."
    tmp = os.path.join(parent, f".ms{token}.tmp")
    if len(tmp.encode("utf-8")) <= 107:
        return tmp
    raise OSError("unix socket path too long")


def bind_unix_listener(sock_path, backlog: int = 64, mode: int = 0o600, nonblocking: bool = False):
    """Atomic bind: bind(tmp) -> chmod(0600) -> listen(64) -> replace(sock), returning (srv, bound_inode)."""
    global _BIND_SEQ
    socket = lazy("socket")
    path = os.fspath(sock_path)
    with _bind_lock():
        _BIND_SEQ += 1
        tmp = _bind_tmp_path(path, _BIND_SEQ)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        bound = False
        try:
            old = os.umask(0o177)
            try:
                srv.bind(tmp)
                bound = True
            finally:
                os.umask(old)
            os.chmod(tmp, mode)
            srv.listen(backlog)
            if nonblocking:
                srv.setblocking(False)
            bound_inode = os.lstat(tmp).st_ino
            os.replace(tmp, path)
        except BaseException:
            try:
                srv.close()
            except OSError:
                pass
            if bound:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise
    return srv, bound_inode


def socket_matches(path, bound_inode) -> bool:
    """True while `path` is still this daemon's socket inode (stale-socket / replacement check)."""
    try:
        st = os.lstat(os.fspath(path))
    except OSError:
        return False
    stat = lazy("stat")
    return bool(stat.S_ISSOCK(st.st_mode) and bound_inode is not None and st.st_ino == bound_inode)


_INOTIFY_CORE = None


def _inotify_core():
    """Load canonical sibling inotify_core.py lazily without writing bytecode."""
    global _INOTIFY_CORE
    if _INOTIFY_CORE is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inotify_core.py")
        existing = sys.modules.get("macshell_inotify_core")
        if existing is not None and getattr(existing, "__file__", None) == path:
            _INOTIFY_CORE = existing
        else:
            if not os.path.isfile(path):
                raise RuntimeError("inotify_core.py not found next to ai_core.py")
            mod = _launcher_boot()["load_core_module"]("macshell_inotify_core", path)
            sys.modules["macshell_inotify_core"] = mod
            _INOTIFY_CORE = mod
    return _INOTIFY_CORE


def inotify_watch_dir(path) -> int:
    """Watch a directory for socket unlink/replace events; returns a non-blocking fd or -1 when unavailable.

    Selecting on this fd keeps stale-socket detection event-driven: 0 idle wakeups, immediate orphan exit.
    """
    return _inotify_core().watch_dir(path)


def drain_inotify(fd: int) -> None:
    _inotify_core().drain(fd)


def drain_nonblocking(fd: int) -> None:
    """Drain all queued bytes from a non-blocking fd (e.g. a self-pipe wakeup)."""
    _inotify_core().drain_nonblocking(fd)


def ignore_termination_signals(signals=("SIGTERM", "SIGINT"), *, sig_mod=None) -> None:
    """Switch termination signals to SIG_IGN so cleanup is not aborted by a second signal."""
    _inotify_core().ignore_termination_signals(signals, sig_mod=sig_mod)


def install_wakeup_signals(wake_w: int, *, sig_mod=None):
    """Install a lock-free WakeupSignalGuard for `wake_w` (canonical helper in inotify_core.py)."""
    return _inotify_core().install_wakeup_signals(wake_w, sig_mod=sig_mod)


def reap_processes(procs: list, lock=None) -> None:
    """Poll and drop exited Popen handles from `procs` (canonical helper in inotify_core.py)."""
    _inotify_core().reap_processes(procs, lock)


def track_process(procs: list, proc, lock=None) -> None:
    """Record a spawned Popen handle under `lock` (canonical helper in inotify_core.py)."""
    _inotify_core().track_process(procs, proc, lock)


def await_daemon(proc, attempt, grace: float = 0.0, hang: float = 30.0):
    """Wait for a daemon this process started, as long as it lives (canonical helper in inotify_core.py)."""
    return _inotify_core().await_daemon(proc, attempt, grace, hang)


def spawn_detached(args, procs: list, lock=None, *, popen=None):
    """Reap finished handles and spawn a detached process with close_fds=True (inotify_core.py)."""
    return _inotify_core().spawn_detached(args, procs, lock, popen=popen)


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
        port = 80 if parts.port is None else parts.port
    except ValueError:
        return None
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1") or not 1 <= port <= 65535:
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


CORRUPT_BACKUPS_KEPT = 3


def _read_json_dict(path: str):
    """Return (dict, reason, raw bytes); a missing or empty file is a clean start, not corruption."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return {}, None, b""
    except OSError as exc:
        return {}, f"unreadable ({type(exc).__name__})", b""
    try:
        if not lazy("stat").S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            return {}, "unreadable (not a regular file)", b""
        with os.fdopen(fd, "rb") as f:
            data = f.read()
    except OSError as exc:
        return {}, f"unreadable ({type(exc).__name__})", b""
    if not data:
        return {}, None, data
    try:
        parsed = lazy("json").loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        return {}, f"invalid JSON ({type(exc).__name__})", data
    if not isinstance(parsed, dict):
        return {}, f"top-level value is {type(parsed).__name__}, not an object", data
    return parsed, None, data


def _backup_corrupt(path: str, data: bytes, reason: str) -> None:
    """Keep the raw bytes of an unparsable config next to it (0600, never through a symlink); prune to the newest few.

    Best effort: a failing backup must never stop the config update itself.
    """
    parent = os.path.dirname(path) or "."
    base = os.path.basename(path) + ".corrupt-"
    re = lazy("re")
    own = re.compile(re.escape(base) + r"(\d{8}T\d{6}-\d{9})(?:-(\d{3}))?$")
    now = time.time_ns()
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime(now // 10**9)) + f"-{now % 10**9:09d}"
    saved = None
    if data:
        tmp_name = None
        try:
            fd, tmp_name = lazy("tempfile").mkstemp(prefix=base, suffix=".tmp", dir=parent)
            try:
                os.fchmod(fd, 0o600)
                f = os.fdopen(fd, "wb")
            except BaseException:
                os.close(fd)
                raise
            with f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            for _ in range(1000):
                seqs = [-1 if m.group(2) is None else int(m.group(2))
                        for m in map(own.match, os.listdir(parent)) if m and m.group(1) == stamp]
                seq = max(seqs) + 1 if seqs else -1
                name = base + stamp + (f"-{seq:03d}" if seq >= 0 else "")
                try:
                    os.link(tmp_name, os.path.join(parent, name))
                except FileExistsError:
                    continue
                saved = os.path.join(parent, name)
                break
        except OSError:
            pass
        finally:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
    sys.stderr.write(
        f"ai_core: {path}: {reason}; "
        + (f"original saved to {saved}\n" if saved else "could not save a backup\n")
    )
    try:
        keep = os.path.basename(saved) if saved else None
        found = []
        for n in os.listdir(parent):
            m = own.match(n)
            if m:
                found.append(((m.group(1), -1 if m.group(2) is None else int(m.group(2))), n))
        names = [n for _key, n in sorted(found)]
        for old in names[:-CORRUPT_BACKUPS_KEPT]:
            if old != keep:
                try:
                    os.unlink(os.path.join(parent, old))
                except OSError:
                    pass
    except OSError:
        pass


def locked_update_json(path, mutate) -> dict:
    """Serialise a read-modify-write of a private JSON file; returns the stored dict."""
    path = os.fspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fcntl = lazy("fcntl")
    lock_fd = open_secure_file(path + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    lock = os.fdopen(lock_fd, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        raw, reason, data = _read_json_dict(path)
        if reason:
            _backup_corrupt(path, data, reason)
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
              timeout: float, keepalive=None) -> tuple[int, dict]:
    """One loopback JSON round trip. A given `keepalive` reuses its HTTP/1.1 connection (e.g. /health probes).

    A server that closed its idle side of a reused connection is not an error: the request is retried exactly
    once on a fresh socket, which is what every keep-alive caller assumes.
    """
    json = lazy("json")
    if keepalive is not None:
        with keepalive._lock:
            conn, reused = keepalive._acquire_locked(host, port, timeout)
            try:
                return _http_json_roundtrip(conn, json, method, path, body, key, keepalive)
            except BaseException as e:
                keepalive._drop_locked()
                if not reused or not keepalive_stale(e):
                    raise
            conn, _reused = keepalive._acquire_locked(host, port, timeout)
            try:
                return _http_json_roundtrip(conn, json, method, path, body, key, keepalive)
            except BaseException:
                keepalive._drop_locked()
                raise
    conn = lazy("http.client").HTTPConnection(host, port, timeout=timeout)
    try:
        return _http_json_roundtrip(conn, json, method, path, body, key, None)
    finally:
        conn.close()


def keepalive_stale(err: BaseException) -> bool:
    """True when `err` means the server closed a reused keep-alive socket before answering."""
    if isinstance(err, (ConnectionError, EOFError)):
        return True
    http_client = lazy("http.client")
    return isinstance(err, (http_client.BadStatusLine, http_client.IncompleteRead))


def _http_json_roundtrip(conn, json, method: str, path: str, body: dict | None, key: str,
                         keepalive) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    conn.request(method, path, json.dumps(body, allow_nan=False) if body is not None else None, headers)
    r = conn.getresponse()
    data = r.read(256 * 1024)
    if keepalive is not None and not response_drained(r):
        keepalive._drop_locked()
    try:
        return r.status, json.loads(data or b"{}")
    except (ValueError, RecursionError):
        return r.status, {}


HEALTH_POLL_BACKOFF = (0.02, 0.05, 0.1, 0.2)


def health_backoff_next(delay: float) -> float:
    """Next /health poll delay: 20 -> 50 -> 100 -> 200 ms, so a long model load costs few probes."""
    for step in HEALTH_POLL_BACKOFF:
        if delay < step:
            return step
    return HEALTH_POLL_BACKOFF[-1]


def socket_request(sock_path: str, payload: bytes, timeout: float) -> bytes:
    """Send one NDJSON request and read its reply line with a monotone deadline and a 4 MiB hard cap."""
    socket = lazy("socket")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    deadline = time.monotonic() + max(0.0, float(timeout))
    try:
        s.settimeout(max(0.05, deadline - time.monotonic()))
        s.connect(sock_path)
        s.sendall(payload)
        buf = bytearray()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("socket_request timed out")
            s.settimeout(max(0.05, remaining))
            chunk = s.recv(65536)
            if not chunk:
                break
            if len(chunk) > NDJSON_MAX_LINE - len(buf):
                raise ValueError("NDJSON reply exceeds the 4 MiB cap")
            buf.extend(chunk)
            if len(buf) > NDJSON_MAX_LINE:
                raise ValueError("NDJSON reply exceeds the 4 MiB cap")
            if b"\n" in chunk:
                break
        return bytes(buf)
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


def spawn_daemon(argv: list[str], preexec=None):
    """Start a detached helper daemon. A persistent client keeps the handles and reaps daemons that idled out."""
    _DAEMONS[:] = [p for p in _DAEMONS if p.poll() is None]
    subprocess = lazy("subprocess")
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True, preexec_fn=preexec)
    _DAEMONS.append(proc)
    return proc


def with_daemon(call, spawn, wait: float = 3.0, hang: float = 30.0):
    """Run call(); when no daemon listens yet, spawn() one and retry until it accepts.

    A spawned process that is still alive is still starting (a busy host needs seconds for its imports): `wait` counts
    from its exit, when only a daemon that beat it to the lock can answer. `hang` bounds one that never listens."""
    try:
        return call()
    except (ConnectionRefusedError, FileNotFoundError):
        pass
    started = spawn()
    if started is False:      # live_transcribe's spawn() waits itself and returns a bool
        return call()
    poll = getattr(started, "poll", None)
    now = time.monotonic()
    end, limit = now + wait, now + hang
    delay = 0.002
    while now < end:
        try:
            return call()
        except (ConnectionRefusedError, FileNotFoundError):
            time.sleep(delay)
            if delay < 0.02:
                delay *= 2
        now = time.monotonic()
        if poll is not None and poll() is None:
            end = min(now + wait, limit)
    raise ConnectionRefusedError("daemon did not start")


def terminate_group(proc) -> None:
    """SIGTERM a model server's process group, SIGKILL it when it does not exit. Safe on None and exited."""
    if proc is None or proc.poll() is not None:
        return
    signal = lazy("signal")
    subprocess = lazy("subprocess")
    for sig, grace, direct in ((signal.SIGTERM, 2, proc.terminate), (signal.SIGKILL, 2, proc.kill)):
        try:
            os.killpg(proc.pid, sig)
            os.killpg(proc.pid, signal.SIGCONT)     # a stopped group only acts on SIGTERM once continued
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

    "Earlier" is the order of accept(): the accept loop numbers every connection with arrive(), because the threads that
    read the requests run in any order on a busy host, and a dropped question would outdate the newest one.
    """

    def __init__(self) -> None:
        threading = lazy("threading")
        self._lock = threading.Lock()
        self._arrived = self._seq = 0
        self.event = _WatchEvent()

    def arrive(self) -> int:
        with self._lock:
            self._arrived += 1
            return self._arrived

    def ticket(self) -> int:
        return self._seq

    def supersede(self, arrived: int | None = None) -> int:
        if arrived is None:
            arrived = self.arrive()
        with self._lock:
            if arrived > self._seq:
                self._seq = arrived
                self.event.set()
            return arrived

    def begin(self, ticket: int) -> bool:
        with self._lock:
            if ticket != self._seq:
                return False
            self.event.clear()
            return True


def _load_ndjson_client():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ndjson_client.py")
    if not os.path.isfile(path):
        raise RuntimeError("ndjson_client.py not found next to ai_core.py")
    return _launcher_boot()["load_core_module"]("macshell_ndjson_client", path)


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


_SHELL_CONFIG_CACHE = None                   # (stat key, parsed defaults-merged config)
_SHELL_CONFIG_LOCK = None


def _shell_config_copy(cfg: dict) -> dict:
    out = dict(cfg)
    out["contentDirs"] = list(cfg.get("contentDirs") or [])
    return out


def load_shell_config() -> dict:
    """Parsed spotlight-content.json, stat-cached per (path, ino, size, mtime_ns); callers get a copy."""
    global _SHELL_CONFIG_LOCK, _SHELL_CONFIG_CACHE
    path = shell_config_path()
    try:
        st = os.stat(path)
    except OSError:
        key, raw = None, {}
    else:
        key = (path, st.st_ino, st.st_size, st.st_mtime_ns)
        cached = _SHELL_CONFIG_CACHE
        if cached is not None and cached[0] == key:
            return _shell_config_copy(cached[1])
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
        if _SHELL_CONFIG_LOCK is None:
            _SHELL_CONFIG_LOCK = lazy("threading").Lock()
        with _SHELL_CONFIG_LOCK:
            _SHELL_CONFIG_CACHE = (key, dict(cfg))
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
    """False for router, embedding, vision and STT GGUFs that share ~/models with the chat models."""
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


def _decode_proc_addr(family: int, host_hex: bytes) -> str:
    raw = bytes.fromhex(host_hex.decode("ascii"))
    # /proc prints each 32-bit word in host (little-endian) byte order.
    words = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))
    return lazy("socket").inet_ntop(family, words)


def _host_conflict_filter(host: str | None):
    """Return a predicate(family, address) for listeners that can conflict with a bind on `host`."""
    if host is None:
        return None
    sock = lazy("socket")
    if host == "127.0.0.1":
        allowed = {(sock.AF_INET, "127.0.0.1"), (sock.AF_INET, "0.0.0.0"),
                   (sock.AF_INET6, "::"), (sock.AF_INET6, "::ffff:127.0.0.1")}
    elif host == "::1":
        allowed = {(sock.AF_INET6, "::1"), (sock.AF_INET6, "::")}
    else:
        allowed = {(sock.AF_INET, host), (sock.AF_INET6, host),
                   (sock.AF_INET, "0.0.0.0"), (sock.AF_INET6, "::")}
    return lambda family, addr: (family, addr) in allowed


def listening_inodes(port: int, host: str | None = None) -> set[str]:
    inodes: set[str] = set()
    needle = f":{port:04X} ".encode("ascii")
    sock = lazy("socket")
    allow = _host_conflict_filter(host)
    for name, family in (("/proc/net/tcp", sock.AF_INET), ("/proc/net/tcp6", sock.AF_INET6)):
        try:
            with open(name, "rb") as f:
                data = f.read()
        except OSError:
            continue
        for line in data.split(b"\n"):
            if needle not in line:
                continue
            parts = line.split()
            if len(parts) < 10 or parts[3] != b"0A":
                continue
            try:
                addr_hex, port_hex = parts[1].rsplit(b":", 1)
                if int(port_hex, 16) != port:
                    continue
                if allow is not None and not allow(family, _decode_proc_addr(family, addr_hex)):
                    continue
                inodes.add(parts[9].decode("ascii"))
            except (ValueError, IndexError, OSError):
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


_PROC_OWNED_CACHE: dict = {}            # (port, pid, host) -> (inodes, holders, exclusive)
_PROC_START_CACHE: dict = {}            # kept for callers/tests clearing the old dir-stat cache; not trusted for reuse
_PROC_STAT_FDS: dict = {}               # pid -> persistent /proc/{pid}/stat fd (pread is ~3 us, sound across reuse)
_PROC_STAT_FD_MAX = 256
_PROC_OWNED_LOCK = None
_PROC_OWNED_MAX = 512


def _proc_lock():
    global _PROC_OWNED_LOCK
    if _PROC_OWNED_LOCK is None:
        _PROC_OWNED_LOCK = lazy("threading").Lock()
    return _PROC_OWNED_LOCK


def _proc_stat_fd_locked(pid: int) -> int | None:
    """Return the cached stat fd or open/evict one; caller MUST hold _proc_lock."""
    fd = _PROC_STAT_FDS.get(pid)
    if fd is not None:
        return fd
    try:
        fd = os.open(f"/proc/{pid}/stat", os.O_RDONLY)
    except OSError:
        return None
    _PROC_STAT_FDS[pid] = fd
    while len(_PROC_STAT_FDS) > _PROC_STAT_FD_MAX:
        old_pid, old_fd = next(iter(_PROC_STAT_FDS.items()))
        if old_pid == pid:
            break
        if _PROC_STAT_FDS.get(old_pid) == old_fd:
            _PROC_STAT_FDS.pop(old_pid, None)
            try:
                os.close(old_fd)        # only the fd that still belongs to this removed slot
            except OSError:
                pass
    return fd


def _proc_stat_fd(pid: int) -> int | None:
    with _proc_lock():
        return _proc_stat_fd_locked(pid)


def _drop_proc_stat_fd(pid: int, fd: int) -> None:
    with _proc_lock():
        if _PROC_STAT_FDS.get(pid) == fd:
            _PROC_STAT_FDS.pop(pid, None)
            try:
                os.close(fd)
            except OSError:
                pass


def _proc_start_time(pid: int) -> int | None:
    """Fresh starttime tick from /proc/{pid}/stat (field 22), never masked by a directory-stat cache.

    A PID can be reused; a cache keyed only on /proc/{pid}'s st_ino/st_ctime_ns can then keep returning a stale
    starttime. Lookup/open, the non-blocking pread(0), error removal and eviction all happen under one lock: a
    concurrent thread can never close an fd another thread is preading or double-close a reused fd number.
    """
    lock = _proc_lock()
    with lock:
        fd = _proc_stat_fd_locked(pid)
        if fd is None:
            return None
        try:
            data = os.pread(fd, 512, 0)
        except OSError:
            if _PROC_STAT_FDS.get(pid) == fd:
                _PROC_STAT_FDS.pop(pid, None)
                try:
                    os.close(fd)
                except OSError:
                    pass
            return None
    if not data:
        return None
    rparen = data.rfind(b")")
    if rparen < 0:
        return None
    try:
        fields = data[rparen + 2:].split(maxsplit=20)
        return int(fields[19])          # field 22: starttime tick, guards against PID reuse
    except (IndexError, ValueError):
        return None


def _listening_endpoints(port: int, inodes: set[str]) -> list:
    """Local (family, address) endpoints for the listeners of `port` whose inode is in `inodes`."""
    sock = lazy("socket")
    endpoints: list = []
    seen: set = set()
    for name, family in (("/proc/net/tcp", sock.AF_INET), ("/proc/net/tcp6", sock.AF_INET6)):
        try:
            with open(name, "rb") as f:
                data = f.read()
        except OSError:
            continue
        for line in data.split(b"\n"):
            parts = line.split()
            if len(parts) < 10 or parts[3] != b"0A" or parts[9].decode("ascii") not in inodes:
                continue
            try:
                addr_hex, port_hex = parts[1].rsplit(b":", 1)
                if int(port_hex, 16) != port:
                    continue
                addr = _decode_proc_addr(family, addr_hex)
            except (ValueError, OSError):
                continue
            if (family, addr) not in seen:
                seen.add((family, addr))
                endpoints.append((family, addr))
    return endpoints


def _port_exclusive(port: int, host: str | None) -> bool:
    """True when no foreign listener can join `port` on any address that conflicts with `host`.

    Probes each conflicting address once with SO_REUSEPORT: EADDRINUSE means the existing listener did not opt
    into sharing and cannot be joined; a successful bind (or an unknown error) means the proof is not exclusive.
    """
    sock = lazy("socket")
    errno = lazy("errno")
    if host is None:
        probes = ((sock.AF_INET, "127.0.0.1", None), (sock.AF_INET, "0.0.0.0", None),
                  (sock.AF_INET6, "::1", 1), (sock.AF_INET6, "::", 1))
    elif host == "127.0.0.1":
        probes = ((sock.AF_INET, "127.0.0.1", None), (sock.AF_INET, "0.0.0.0", None),
                  (sock.AF_INET6, "::", 0))
    elif host == "::1":
        probes = ((sock.AF_INET6, "::1", 1), (sock.AF_INET6, "::", 0))
    else:
        family = sock.AF_INET6 if ":" in host else sock.AF_INET
        probes = ((family, host, 1 if family == sock.AF_INET6 else None),
                  (sock.AF_INET, "0.0.0.0", None), (sock.AF_INET6, "::", 0))
    for family, addr, v6only in probes:
        probe = sock.socket(family, sock.SOCK_STREAM)
        try:
            probe.setsockopt(sock.SOL_SOCKET, sock.SO_REUSEPORT, 1)
            if family == sock.AF_INET6 and v6only is not None:
                probe.setsockopt(sock.IPPROTO_IPV6, sock.IPV6_V6ONLY, 1 if v6only else 0)
            probe.bind((addr, port))
            return False                # another listener can bind here: not exclusive
        except OSError as exc:
            err = getattr(exc, "errno", None)
            if err == errno.EADDRINUSE:
                continue
            if err in (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL, errno.ENOPROTOOPT, errno.EINVAL):
                continue                # address family not available on this host: cannot host a foreign listener
            return False                # unknown state: stay conservative and revalidate inodes on cache hits
        finally:
            probe.close()
    return True


def _holders_still_own(holders: tuple, pid: int, start_time: int | None) -> bool:
    for holder in holders:
        holder_pid, holder_start, fd_path, inode, by_pgid, want_pgid = holder
        if holder_pid == pid:
            current_start = start_time
        else:
            current_start = _proc_start_time(holder_pid)
        if holder_start is None or current_start != holder_start:
            return False
        if by_pgid:
            try:
                if os.getpgid(holder_pid) != want_pgid:
                    return False
            except OSError:
                return False
        try:
            target = os.readlink(fd_path)
        except OSError:
            return False
        if target != f"socket:[{inode}]":
            return False
    return True


def _proc_tree_children(pid: int) -> list[int]:
    try:
        tasks = os.listdir(f"/proc/{pid}/task")
    except OSError:
        return []
    out: list[int] = []
    for task in tasks:
        try:
            with open(f"/proc/{pid}/task/{task}/children", "r", encoding="ascii", errors="replace") as f:
                tokens = f.read().split()
        except OSError:
            continue
        for token in tokens:
            try:
                out.append(int(token))
            except ValueError:
                continue
    return out


def _fd_socket_owners(proc_pids, inodes: set[str], pid: int, want_pgid: int,
                      starts: dict, pgids: dict) -> tuple[set[str], dict[str, tuple]]:
    found: set[str] = set()
    owners: dict[str, tuple] = {}
    for proc_pid in proc_pids:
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
                    owners[inode] = (
                        proc_pid, starts.get(proc_pid), f"{fd_dir}/{fd}", inode,
                        proc_pid != pid and pgids.get(proc_pid) == want_pgid, want_pgid,
                    )
    return found, owners


def _targeted_owned_fds(pid: int, start_time: int | None, want_pgid: int, inodes: set[str]):
    seen: set[int] = set()
    todo = [pid]
    order: list[int] = []
    while todo:
        cur = todo.pop()
        if cur in seen:
            continue
        seen.add(cur)
        order.append(cur)
        for child in _proc_tree_children(cur):
            if child not in seen:
                todo.append(child)
    starts: dict[int, int | None] = {pid: start_time}
    pgids: dict[int, int] = {pid: want_pgid}
    for cur in order:
        if cur == pid:
            continue
        starts[cur] = _proc_start_time(cur)
        try:
            pgids[cur] = os.getpgid(cur)
        except OSError:
            pass
    found, owners = _fd_socket_owners(order, inodes, pid, want_pgid, starts, pgids)
    return found, owners, starts, pgids


def port_owned_by_process_group(port: int, pid: int, *, host: str | None = None) -> bool:
    """True when every conflicting listener on `port` belongs to the process tree we started as `pid`.

    Ours means: in pid's process group, or a descendant of pid. Launchers such as gpu-job start the real server in a
    new session (own pgid) as their child, so the process group alone rejects every server they run. A listener of
    any other process fails the check. Positive proofs are cached per (port, pid, host) together with
    the holder fd paths, PGID expectations and listener inodes. Exclusive proofs only re-read holder starttimes,
    fd links and PGIDs; non-exclusive proofs additionally diff the listener inodes so a later SO_REUSEPORT joiner
    or a foreign listener on another bind address is always rejected. The optional `host` scopes the check to the
    addresses that can conflict with a bind on that host.
    """
    # os.getpgid(0) returns the caller's own process group instead of raising, so pid=0 must be rejected here.
    # The same holds for a negative pid or a bool accidentally passed as int.
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    start_time = _proc_start_time(pid)
    key = (port, pid, host)
    lock = _PROC_OWNED_LOCK or _proc_lock()
    with lock:
        hit = _PROC_OWNED_CACHE.get(key)
    if hit is not None:
        inodes, holders, exclusive = hit
        if _holders_still_own(holders, pid, start_time):
            if exclusive:
                return True
            if listening_inodes(port, host=host) == inodes:
                return True
        with lock:
            _PROC_OWNED_CACHE.pop(key, None)
    inodes = listening_inodes(port, host=host)
    if not inodes:
        return False
    try:
        want_pgid = os.getpgid(pid)
    except OSError:
        return False
    found, owners, starts, pgids = _targeted_owned_fds(pid, start_time, want_pgid, inodes)
    if found != inodes:
        children: dict[int, list[int]] = {}
        starts = {pid: start_time}
        pgids = {}
        ours = {pid}
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                with open(f"/proc/{entry}/stat", "r", encoding="ascii", errors="replace") as f:
                    stat_fields = f.read().rsplit(")", 1)[1].split()
                ppid, pgid = int(stat_fields[1]), int(stat_fields[2])
                start = int(stat_fields[19])
            except (OSError, IndexError, ValueError):
                continue
            entry_pid = int(entry)
            starts[entry_pid] = start
            pgids[entry_pid] = pgid
            children.setdefault(ppid, []).append(entry_pid)
            if pgid == want_pgid:
                ours.add(entry_pid)
        tree, todo = {pid}, [pid]
        while todo:
            for child in children.get(todo.pop(), ()):
                if child not in tree:
                    tree.add(child)
                    todo.append(child)
        ours |= tree
        found, owners = _fd_socket_owners(ours, inodes, pid, want_pgid, starts, pgids)
    ok = bool(found) and found == inodes
    if ok and start_time is not None:
        holders = tuple(owners[inode] for inode in sorted(inodes))
        if all(h[1] is not None for h in holders):
            exclusive = _port_exclusive(port, host)
            with _proc_lock():
                _PROC_OWNED_CACHE[key] = (frozenset(inodes), holders, exclusive)
                while len(_PROC_OWNED_CACHE) > _PROC_OWNED_MAX:
                    _PROC_OWNED_CACHE.pop(next(iter(_PROC_OWNED_CACHE)))
    return ok


def safe_req_id(val):
    """Only an int (never bool) or a short str may be mirrored back as NDJSON `id`; never list/dict/None."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        return val[:64]
    return None


class _GuardDone:
    """Done handle: set() wakes the deadline watcher and unregisters any cancel watcher."""

    def __init__(self, cancel, remover, entry=None) -> None:
        self._ev = lazy("threading").Event()
        self._cancel = cancel
        self._remover = remover
        self._entry = entry

    def is_set(self) -> bool:
        return self._ev.is_set()

    def wait(self, timeout=None) -> bool:
        return self._ev.wait(timeout)

    def set(self) -> None:
        self._ev.set()
        remover, self._remover = self._remover, None
        self._cancel = None
        if remover is not None:
            try:
                remover()
            except Exception:
                pass
        entry, self._entry = self._entry, None
        if entry is not None:
            _guard_cancel_entry(entry)


_GUARD_HEAP: list = []
_GUARD_SEQ = 0
_GUARD_DEAD = 0
_GUARD_THREAD_STARTED = False
_GUARD_THREAD_PID = os.getpid()


def _guard_cond():
    threading = lazy("threading")
    return _MODS.setdefault("__guard_cond", threading.Condition())


def _guard_compact() -> None:
    global _GUARD_DEAD
    if _GUARD_DEAD < 64 or _GUARD_DEAD * 2 < len(_GUARD_HEAP):
        return
    heapq = lazy("heapq")
    active = [entry for entry in _GUARD_HEAP if not entry[4]]
    _GUARD_HEAP[:] = active
    heapq.heapify(_GUARD_HEAP)
    _GUARD_DEAD = 0


def _guard_cancel_entry(entry) -> None:
    global _GUARD_DEAD
    cond = _guard_cond()
    with cond:
        if entry[4]:
            return
        entry[4] = True
        entry[2] = None
        entry[3] = None
        _GUARD_DEAD += 1
        before = len(_GUARD_HEAP)
        _guard_compact()
        if len(_GUARD_HEAP) != before:
            cond.notify()


def _guard_loop(cond) -> None:
    global _GUARD_DEAD
    heapq = lazy("heapq")
    while True:
        with cond:
            while not _GUARD_HEAP:
                cond.wait()
            now = time.monotonic()
            top = _GUARD_HEAP[0]
            if top[4]:
                heapq.heappop(_GUARD_HEAP)
                if _GUARD_DEAD > 0:
                    _GUARD_DEAD -= 1
                continue
            if top[0] > now:
                cond.wait(top[0] - now)
                continue
            entry = heapq.heappop(_GUARD_HEAP)
            done, shutdown = entry[2], entry[3]
            entry[4] = True
            entry[2] = None
            entry[3] = None
            if done is not None and done._entry is entry:
                done._entry = None
        if done is not None and not done.is_set():
            try:
                shutdown()
            except Exception:
                pass


def _guard_schedule(deadline: float, done, shutdown) -> None:
    global _GUARD_SEQ, _GUARD_DEAD, _GUARD_HEAP, _GUARD_THREAD_STARTED, _GUARD_THREAD_PID
    threading = lazy("threading")
    heapq = lazy("heapq")
    cond = _guard_cond()
    with cond:
        pid = os.getpid()
        if _GUARD_THREAD_PID != pid:
            _GUARD_HEAP = []
            _GUARD_SEQ = 0
            _GUARD_DEAD = 0
            _GUARD_THREAD_STARTED = False
            _GUARD_THREAD_PID = pid
        if not _GUARD_THREAD_STARTED:
            _GUARD_THREAD_STARTED = True
            _GUARD_THREAD_PID = pid
            threading.Thread(target=_guard_loop, args=(cond,), daemon=True).start()
        _GUARD_SEQ += 1
        entry = [deadline, _GUARD_SEQ, done, shutdown, False]
        done._entry = entry
        heapq.heappush(_GUARD_HEAP, entry)
        cond.notify()


def stream_guard(sock, cancel, deadline: float):
    """Shut `sock` down once `cancel` is set or the monotonic `deadline` passes; set the returned handle when done.

    CancelGate events support synchronous watchers: a cancel shuts the socket down from the canceling thread with
    zero polling wakeups. Callback events and deadline-only guards share one lazily-started deadline-heap daemon
    thread (0 Hz idle, no per-request thread creation). A plain threading.Event falls back to a bounded wait. A
    cancel already set before registration aborts immediately, and setting the returned handle retires the guard
    promptly even with a far-future deadline.
    """
    threading = lazy("threading")
    done = None

    def shutdown() -> None:
        try:
            sock.shutdown(lazy("socket").SHUT_RDWR)
        except OSError:
            pass

    def on_cancel() -> None:
        if done is not None and not done.is_set():
            shutdown()

    use_callback = cancel is not None and hasattr(cancel, "add_watcher")
    if use_callback:
        cancel.add_watcher(on_cancel)
        remover = lambda: cancel.remove_watcher(on_cancel)
    else:
        remover = None
    done = _GuardDone(cancel, remover)
    pre_cancelled = cancel is not None and cancel.is_set()
    if pre_cancelled:
        shutdown()
        return done
    if use_callback or cancel is None:
        _guard_schedule(deadline, done, shutdown)
        return done

    def watch() -> None:
        delay = 0.01
        while not done.is_set():
            rem = deadline - time.monotonic()
            if rem <= 0:
                if not done.is_set():
                    shutdown()
                return
            if cancel.wait(min(delay, rem)):
                if not done.is_set():
                    shutdown()
                return
            delay = min(delay * 1.5, 0.02)

    threading.Thread(target=watch, daemon=True).start()
    return done


def parse_sse_line(line: str) -> tuple[str, dict | None]:
    """Parse one SSE line -> ('done', None) | ('data', obj) | ('skip', None)."""
    s = line.strip()
    if not s or not s.startswith("data:"):
        return ("skip", None)
    payload = s[5:].strip()
    if payload == "[DONE]":
        return ("done", None)
    try:
        obj = lazy("json").loads(payload)
    except (ValueError, RecursionError):
        return ("skip", None)
    return ("data", obj) if isinstance(obj, dict) else ("skip", None)


class KeepAlive:
    """Single-slot HTTP/1.1 keep-alive connection holder with lazy http.client resolution."""

    def __init__(self, http_factory=None) -> None:
        self._lock = lazy("threading").Lock()
        self._conn = None
        self._target = None
        self._http_factory = http_factory

    def _drop_locked(self) -> None:
        conn, self._conn, self._target = self._conn, None, None
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass

    def drop(self) -> None:
        with self._lock:
            self._drop_locked()

    def _acquire_locked(self, host: str, port: int, timeout: float, http_factory=None):
        target = (host, int(port))
        if self._conn is not None and self._target != target:
            self._drop_locked()
        reused = self._conn is not None and self._conn.sock is not None
        if self._conn is None:
            factory = http_factory if http_factory is not None else self._http_factory
            http_mod = factory() if factory is not None else lazy("http.client")
            self._conn = http_mod.HTTPConnection(host, int(port), timeout=timeout)
            self._target = target
        else:
            self._conn.timeout = timeout
            sock = self._conn.sock
            if sock is not None and hasattr(sock, "settimeout"):
                try:
                    sock.settimeout(timeout)
                except OSError:
                    pass
        return self._conn, reused


def response_drained(r) -> bool:
    """True when an HTTPResponse finished cleanly and its keep-alive socket can be reused."""
    if getattr(r, "will_close", True):
        return False
    isclosed = getattr(r, "isclosed", None)
    if not callable(isclosed):
        return False
    try:
        if isclosed():
            return True
    except (OSError, ValueError, RuntimeError, AttributeError, TypeError):
        return False
    length = getattr(r, "length", None)
    return length is not None and length <= 0


def call_with_keepalive(fn, module_name: str, *args, keepalive=None, **kwargs):
    """Invoke `fn`, forwarding `keepalive=` only when `fn` is the unpatched function from `module_name`."""
    if getattr(fn, "__module__", None) == module_name:
        kwargs["keepalive"] = keepalive
    return fn(*args, **kwargs)


def ensure_rlock(obj, attr: str = "_conns_lock"):
    """Lazily create and cache an RLock on `obj.<attr>` (safe on `__new__`-built test instances)."""
    lock = getattr(obj, attr, None)
    if lock is None:
        lock = lazy("threading").RLock()
        setattr(obj, attr, lock)
    return lock


def enqueue_job(jobs, job) -> bool:
    """Non-blocking put onto a bounded queue; returns False when full."""
    try:
        jobs.put_nowait(job)
        return True
    except lazy("queue").Full:
        return False


LEASE_CACHE_TTL = 15.0          # a proven shared lease is reused this long instead of asking the shell daemon again


class SharedLeaseCache:
    """TTL + shell-config-stamp cache for proven shared GPU server leases."""

    def __init__(self, ttl: float = LEASE_CACHE_TTL, config_path_fn=None) -> None:
        self.ttl = float(ttl)
        self._config_path_fn = config_path_fn
        self.entry = None       # (key, lease, monotonic_ts) | None

    def key(self, model: str):
        """Cache key of a shared lease: the model plus the shell config's identity."""
        path_fn = self._config_path_fn or shell_config_path
        try:
            st = os.stat(path_fn())
            stamp = (st.st_ino, st.st_size, st.st_mtime_ns)
        except OSError:
            stamp = None
        return (model, stamp)

    def get_or_fetch(self, model: str, fetch, *, key_fn=None):
        """Return a cached lease when still fresh for the same key, else fetch and store."""
        key = key_fn(model) if key_fn is not None else self.key(model)
        now = time.monotonic()
        cached = self.entry
        if cached is not None and cached[0] == key and now - cached[2] < self.ttl:
            return cached[1]
        lease = fetch()
        self.entry = (key, lease, now)
        return lease

    def drop(self) -> None:
        self.entry = None


VEC_ACCEL_LIB_ENV = "MACSHELL_VEC_ACCEL_LIB"


def vec_accel_env() -> str:
    """Return expanded MACSHELL_VEC_ACCEL_LIB override path, or empty string when unset."""
    override = (os.environ.get(VEC_ACCEL_LIB_ENV) or "").strip()
    return os.path.expanduser(override) if override else ""


def vec_accel_candidates(here: str | None = None) -> list[str]:
    """Discovery order: MACSHELL_VEC_ACCEL_LIB > ~/.local/lib/macshell-ai > XDG data lib > assets dir."""
    out: list[str] = []
    override = vec_accel_env()
    if override:
        out.append(override)
    out.append(os.path.expanduser("~/.local/lib/macshell-ai/libvec_accel.so"))
    out.append(os.path.expanduser("~/.local/lib/macshell-ai/libvec_dot.so"))
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    data_dir = os.path.join(data_home, "macshell", "lib")
    out.append(os.path.join(data_dir, "libvec_accel.so"))
    out.append(os.path.join(data_dir, "libvec_dot.so"))
    assets_dir = os.fspath(here) if here is not None else os.path.dirname(os.path.abspath(__file__))
    out.append(os.path.join(assets_dir, "libvec_accel.so"))
    out.append(os.path.join(assets_dir, "libvec_dot.so"))
    seen: set[str] = set()
    unique: list[str] = []
    for path in out:
        if path and path not in seen:
            seen.add(path)
            unique.append(path)
    return unique


def load_vec_accel_cdll(
    candidates: list[str] | None = None,
    *,
    here: str | None = None,
    required_symbol: str | None = None,
):
    """Discover and dlopen `libvec_accel.so`, probing ABI v1..v3 metadata.

    Returns `(lib, path, abi_version, isa_flags, last_error)`. When no candidate loads
    (or none exposes `required_symbol`), returns `(None, "", 0, 0, last_error)`.
    """
    ctypes = lazy("ctypes")
    paths = candidates if candidates is not None else vec_accel_candidates(here=here)
    last_error = ""
    for path in paths:
        if not path or not os.path.isfile(path):
            continue
        try:
            lib = ctypes.CDLL(path)
            if required_symbol is not None:
                getattr(lib, required_symbol)
        except (OSError, AttributeError) as exc:
            detail = str(exc).strip() or (
                f"invalid ELF or missing {required_symbol}" if required_symbol else "invalid ELF"
            )
            last_error = f"{path}: {detail}"
            continue
        abi_ver = 1
        try:
            ver_fn = lib.vec_accel_abi_version
            ver_fn.argtypes = []
            ver_fn.restype = ctypes.c_uint32
            abi_ver = int(ver_fn())
        except AttributeError:
            abi_ver = 1
        isa_flags = 0
        try:
            isa_fn = lib.vec_accel_isa_flags
            isa_fn.argtypes = []
            isa_fn.restype = ctypes.c_uint32
            isa_flags = int(isa_fn())
        except AttributeError:
            isa_flags = 0
        return lib, path, abi_ver, isa_flags, ""
    return None, "", 0, 0, last_error


def bind_vec_accel_symbols(
    lib,
    specs: dict[str, tuple[list, object, int]],
    abi_version: int = 1,
) -> dict:
    """Bind optional ctypes symbols from `lib` using `{name: (argtypes, restype, min_abi)}`."""
    bound: dict = {}
    for name, (argtypes, restype, min_abi) in specs.items():
        if abi_version < min_abi:
            bound[name] = None
            continue
        fn = getattr(lib, name, None)
        if fn is None:
            bound[name] = None
            continue
        fn.argtypes = argtypes
        fn.restype = restype
        bound[name] = fn
    return bound


def load_vec_accel_symbol(
    symbol: str,
    argtypes_fn,
    restype_fn,
    *,
    here: str | None = None,
    candidates: list[str] | None = None,
    min_abi: int = 1,
):
    """Load `libvec_accel.so` and return `(bound_fn, ctypes_mod, lib)` or `None` if unavailable."""
    ctypes = lazy("ctypes")
    lib, _path, abi_ver, _isa, _err = load_vec_accel_cdll(
        candidates=candidates,
        here=here,
        required_symbol=symbol,
    )
    if lib is None or abi_ver < min_abi:
        return None
    raw = getattr(lib, symbol, None)
    if raw is None:
        return None
    raw.argtypes = argtypes_fn(ctypes)
    raw.restype = restype_fn(ctypes)
    return raw, ctypes, lib


def start_llama_warmup(
    owner,
    lock,
    body: dict,
    *,
    thread_name: str = "llama-warmup",
    host: str = "127.0.0.1",
    timeout: float = 30.0,
    http_fn=None,
) -> bool:
    """Fire one deduplicated, lock-guarded 1-token background warm-up per `(proc, port)`."""
    with lock:
        proc = getattr(owner, "proc", None)
        port = getattr(owner, "port", 0)
        key = getattr(owner, "key", "")
        if proc is None or getattr(owner, "_stopping", False) or getattr(owner, "_warm_key", None) == (proc, port):
            return False
        owner._warm_key = (proc, port)

    post = http_json if http_fn is None else http_fn

    def _run() -> None:
        with lock:
            if getattr(owner, "proc", None) is not proc or getattr(owner, "_stopping", False):
                return
        try:
            post(host, port, "POST", "/v1/chat/completions", body, key, timeout)
        except Exception:
            pass

    lazy("threading").Thread(target=_run, name=thread_name, daemon=True).start()
    return True
