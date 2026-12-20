#!/usr/bin/env python3
"""Coverage-guaranteed input-hash result cache for scripts/check.sh (R3-PERF-006a).

Tracks exact runtime file, directory, and subprocess dependencies:
- Python jobs: in-process unittest execution under sys.addaudithook
- Node jobs: node --import tests/run-all.mjs (fs/module/child_process hooks)
- Conservative subtree/repo tree hashing for dynamic subprocesses (git/cmake/g++/qml/qs/sway)
- Atomic cache writes (temp file + os.replace); failures are never cached
- MACSHELL_CHECK_NOCACHE=1 disables both reads and writes completely
"""
from __future__ import annotations

import sys


def _plan_splits_run(args_dir: str, cache_dir: str, nocache: bool, planner: str, mods: list[str]) -> int:
    import hashlib
    import os
    if not planner:
        return 2
    py_ver = sys.version
    cdir = None
    if not nocache and cache_dir:
        cdir = cache_dir
        os.makedirs(cdir, exist_ok=True)
    code = None
    write_seq = 0

    def write_plan_file(path: str, text: str) -> None:
        nonlocal write_seq
        write_seq += 1
        tmp = f"{path}.tmp.{os.getpid()}.{write_seq}"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        try:
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    for mod in mods:
        cache_file = ""
        if cdir is not None:
            try:
                with open(os.path.join("tests", f"{mod}.py"), "rb") as fh:
                    mod_hash = hashlib.sha256(fh.read()).hexdigest()
            except OSError:
                mod_hash = ""
            if mod_hash:
                h = hashlib.sha256()
                h.update(planner.encode("utf-8"))
                h.update(b"\0")
                h.update(py_ver.encode("utf-8"))
                h.update(b"\0")
                h.update(mod_hash.encode("utf-8"))
                h.update(b"\0")
                cache_file = os.path.join(cdir, f"v3-{mod}-{h.hexdigest()}.plan")
        if cache_file and os.path.isfile(cache_file):
            try:
                import json
                with open(cache_file, encoding="utf-8") as fh:
                    cached = json.load(fh)
                plan_lines = cached["plan"]
                plan_args = cached["args"]
                if (
                    not isinstance(plan_lines, list)
                    or not all(isinstance(x, str) for x in plan_lines)
                    or not isinstance(plan_args, dict)
                ):
                    raise ValueError("bad plan")
                for key, val in plan_args.items():
                    if (
                        not isinstance(key, str)
                        or not isinstance(val, list)
                        or not all(isinstance(x, str) for x in val)
                    ):
                        raise ValueError("bad args")
            except (OSError, ValueError, KeyError, TypeError):
                pass
            else:
                for line in plan_lines:
                    print(line)
                for name, items in plan_args.items():
                    write_plan_file(os.path.join(args_dir, name), "\n".join(items) + "\n")
                continue
        if code is None:
            tests_dir = os.path.join(os.getcwd(), "tests")
            if tests_dir not in sys.path:
                sys.path.insert(0, tests_dir)
            code = compile(planner, "<split_plan>", "exec")
        saved_argv = sys.argv
        sys.argv = ["split_plan", args_dir, mod, cache_file]
        try:
            exec(code, {"__name__": "__main__"})
        except SystemExit:
            pass
        except BaseException:
            print(f"py-{mod}.py")
        finally:
            sys.argv = saved_argv
    return 0


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "plan-splits":
    _opts = {"--args-dir": "", "--cache-dir": "", "--nocache": "0", "--planner-src": ""}
    _mods: list[str] = []
    _argv = sys.argv[2:]
    _i = 0
    while _i < len(_argv):
        _a = _argv[_i]
        if _a == "--":
            _mods.extend(_argv[_i + 1:])
            break
        if _a in _opts:
            if _i + 1 >= len(_argv):
                raise SystemExit(2)
            _opts[_a] = _argv[_i + 1]
            _i += 2
            continue
        if _a.startswith("--"):
            raise SystemExit(2)
        _mods.append(_a)
        _i += 1
    raise SystemExit(_plan_splits_run(
        _opts["--args-dir"], _opts["--cache-dir"], _opts["--nocache"] == "1",
        _opts["--planner-src"], _mods,
    ))

import errno
import hashlib
import json
import os
import re
import shutil
import stat as stat_mod
import subprocess
import sys
import time
from pathlib import Path

CACHE_VERSION = 2
SELF_PATH = Path(__file__).resolve()
STAT_CACHE_RACY_WINDOW_NS = 2_000_000_000  # 2 s guard against same-tick mutations

ENV_KEYS_ALWAYS = (
    "LANG",
    "LC_ALL",
    "TZ",
    "PATH",
    "QT_QPA_PLATFORM",
    "HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
    "CXX",
    "CC",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
)
ENV_IGNORED_MACSHELL = frozenset({
    "MACSHELL_TEST_JOBS",
    "MACSHELL_CACHE_DIR",
    "MACSHELL_CHECK_NOCACHE",
    "MACSHELL_NODE_DEP_OUT",
    "MACSHELL_REPO_ROOT",
    "MACSHELL_DEPTRACE_LIB",
    "MACSHELL_DEPTRACE_DIR",
    "MACSHELL_DEPTRACE_MIRROR_DIR",
    "MACSHELL_DEPTRACE_MIRROR_NESTED",
})
MAX_RESULT_SLOTS = 4

SUBPROCESS_TREE_TOOLS = frozenset({
    "git", "g++", "gcc", "clang++", "clang", "cmake",
    "qml", "qml6", "qs", "quickshell", "sway",
})
SHELL_RUNNERS = frozenset({"bash", "sh", "dash", "zsh", "ksh", "ash"})
LUA_RUNNERS = frozenset({"lua", "luajit"})
SCRIPT_RUNNER_BASES = SHELL_RUNNERS | LUA_RUNNERS | frozenset({
    "node", "perl", "awk", "gawk", "mawk", "nawk", "ruby",
})
NON_WRAPPER_TOOLS = SUBPROCESS_TREE_TOOLS | frozenset({
    "grep", "egrep", "fgrep", "rg", "sed", "jq", "echo", "printf",
    "tar", "gzip", "gunzip", "xz", "bzip2", "zip", "unzip", "curl", "wget",
    "make", "ninja", "qmllint", "qmlformat", "shellcheck",
    "cat", "head", "tail", "wc", "sort", "uniq", "cut", "tr", "diff", "cmp",
    "cp", "mv", "rm", "mkdir", "rmdir", "chmod", "chown", "ln", "touch",
    "ls", "stat", "readlink", "realpath", "basename", "dirname", "mktemp",
    "date", "uname", "id", "whoami", "pwd", "which", "file", "sleep",
    "true", "false", "test", "[", "expr", "seq", "tee", "install", "rsync",
    "ffmpeg", "ffprobe", "hyprctl", "pactl", "wpctl", "brightnessctl",
    "notify-send", "pkill", "pgrep", "kill", "dbus-send", "gdbus", "busctl",
    "systemctl", "loginctl", "journalctl", "pytest",
})
DEPTRACE_KNOWN_STATIC_LEAF_BASES = frozenset({
    "ldconfig",
    "ld-linux-x86-64.so.2",
    "ld-linux.so.2",
    "ld-linux-aarch64.so.1",
    "ld-musl-x86_64.so.1",
    "ld-musl-aarch64.so.1",
})
DEPTRACE_SYSTEM_DIR_PREFIXES = (
    "/sbin/", "/usr/sbin/", "/usr/bin/", "/bin/",
    "/lib/", "/lib64/", "/usr/lib/", "/usr/lib64/",
)
DEPTRACE_TAGS = frozenset({"R", "L", "S", "X", "E"})
DEPTRACE_ENCODED_TAGS = {"r": "R", "l": "L", "s": "S", "x": "X"}
DEPTRACE_ENC_RE = re.compile(r"%(0A|0D|25)")
QML_TOOLS = frozenset({"qml", "qml6", "qs", "quickshell"})
QML_IMPORT_RE = re.compile(r'^\s*import\s+"([^"]+)"(?:\s+as\s+([A-Za-z_][A-Za-z0-9_]*))?', re.M)
QML_JS_IMPORT_RE = re.compile(r'^\s*\.import\s+"([^"]+)"', re.M)
QML_DYNAMIC_RE = re.compile(r'\b(?:Qt\.createComponent|Qt\.createQmlObject|Qt\.include)\b|\bLoader\s*\{')
QML_UPPER_IDENT_RE = re.compile(r'\b([A-Z][A-Za-z0-9_]*)\b')
QML_QUOTED_PATH_RE = re.compile(r'"([^"\n]+\.(?:qml|js|mjs|qsb|frag|vert|json|svg|png))"')
GIT_WORKTREE_SUBCMDS = frozenset({
    "ls-files", "status", "diff", "grep", "check-ignore", "describe", "stash",
})
QML_TOP_DIRS = frozenset({"MacShell", "MacLock", "MacGreeter", "MacInstaller"})
UNSAFE_SUBDIR_PARENTS = frozenset({"", ".", "tests", "scripts"}) | QML_TOP_DIRS
EXTERNAL_VOLATILE_PREFIXES = ("/proc/", "/sys/", "/dev/", "/run/", "/tmp/")
STAT_VOLATILE_PREFIXES = ("/proc/", "/sys/", "/dev/")
NICE_NUM_RE = re.compile(r"^-[+-]?\d+$|^--\d+$")


def _is_script_runner(cmd_base: str) -> bool:
    return (
        cmd_base in SCRIPT_RUNNER_BASES
        or cmd_base.startswith("python")
        or cmd_base.startswith("lua")
    )


def _has_short_flag(arg: str, chars: str) -> bool:
    return arg.startswith("-") and not arg.startswith("--") and len(arg) > 1 and any(c in arg[1:] for c in chars)


def _unwrap_wrapper_cmd(cmd0: str, args: list[str]) -> tuple[str, list[str], bool]:
    """Unwrap common process wrappers to find the real inner command.

    Handles env, timeout, setsid, nice, ionice, flock, dbus-run-session,
    command, stdbuf, chrt, taskset. Forces whole-repo fallback ('.') for
    xargs, lua -e, sh|bash|dash|zsh -s (stdin script), and unknown wrappers
    whose downstream argv references a script runner or -c/-e.

    Returns (eff_cmd0, eff_args, force_tree_root_dot).
    """
    cur_cmd = cmd0
    cur_args = list(args)
    for _ in range(16):
        base = os.path.basename(cur_cmd)
        if base == "xargs":
            return cur_cmd, cur_args, True
        if base in SHELL_RUNNERS:
            for a in cur_args:
                if a == "--":
                    break
                if a == "-" or _has_short_flag(a, "s"):
                    return cur_cmd, cur_args, True
            break
        if base in LUA_RUNNERS or base.startswith("lua"):
            for a in cur_args:
                if a == "--":
                    break
                if a == "-" or _has_short_flag(a, "e"):
                    return cur_cmd, cur_args, True
            break
        if base == "env":
            i = 0
            while i < len(cur_args):
                a = cur_args[i]
                if a == "--":
                    i += 1
                    break
                if a in ("-u", "--unset", "-C", "--chdir"):
                    i += 2
                    continue
                if a.startswith(("-S", "--split-string")):
                    return cur_cmd, cur_args, True
                if a.startswith("-"):
                    i += 1
                    continue
                if "=" in a and not a.startswith("/"):
                    i += 1
                    continue
                break
            if i < len(cur_args):
                cur_cmd = cur_args[i]
                cur_args = cur_args[i + 1:]
                continue
            return cur_cmd, cur_args, True
        if base == "timeout":
            i = 0
            while i < len(cur_args):
                a = cur_args[i]
                if a == "--":
                    i += 1
                    break
                if a in ("-k", "--kill-after", "-s", "--signal"):
                    i += 2
                    continue
                if a.startswith("-"):
                    i += 1
                    continue
                # First non-flag is duration; next is the command
                i += 1
                break
            if i < len(cur_args):
                cur_cmd = cur_args[i]
                cur_args = cur_args[i + 1:]
                continue
            break
        if base == "setsid":
            i = 0
            while i < len(cur_args):
                a = cur_args[i]
                if a == "--":
                    i += 1
                    break
                if a.startswith("-"):
                    i += 1
                    continue
                break
            if i < len(cur_args):
                cur_cmd = cur_args[i]
                cur_args = cur_args[i + 1:]
                continue
            break
        if base == "nice":
            i = 0
            while i < len(cur_args):
                a = cur_args[i]
                if a == "--":
                    i += 1
                    break
                if a in ("-n", "--adjustment"):
                    i += 2
                    continue
                if a.startswith("--adjustment=") or (a.startswith("-n") and len(a) > 2):
                    i += 1
                    continue
                if NICE_NUM_RE.match(a):
                    i += 1
                    continue
                if a.startswith("-"):
                    i += 1
                    continue
                break
            if i < len(cur_args):
                cur_cmd = cur_args[i]
                cur_args = cur_args[i + 1:]
                continue
            break
        if base == "ionice":
            i = 0
            no_cmd = False
            while i < len(cur_args):
                a = cur_args[i]
                if a == "--":
                    i += 1
                    break
                if a in ("-p", "--pid", "-P", "--pgid", "-u", "--uid"):
                    no_cmd = True
                    i += 2
                    continue
                if a.startswith(("--pid=", "--pgid=", "--uid=")):
                    no_cmd = True
                    i += 1
                    continue
                if a in ("-c", "--class", "-n", "--classdata"):
                    i += 2
                    continue
                if a.startswith(("--class=", "--classdata=")) or (
                    len(a) > 2 and a[:2] in ("-c", "-n")
                ):
                    i += 1
                    continue
                if a.startswith("-"):
                    i += 1
                    continue
                break
            if not no_cmd and i < len(cur_args):
                cur_cmd = cur_args[i]
                cur_args = cur_args[i + 1:]
                continue
            break
        if base == "flock":
            i = 0
            while i < len(cur_args):
                a = cur_args[i]
                if a == "--":
                    i += 1
                    break
                if a == "-c" or a == "--command" or a.startswith("--command="):
                    return cur_cmd, cur_args, True
                if a in ("-w", "--wait", "--timeout", "-E", "--conflict-exit-code"):
                    i += 2
                    continue
                if a.startswith(("--wait=", "--timeout=", "--conflict-exit-code=")):
                    i += 1
                    continue
                if a.startswith("-") and not a.startswith("--") and len(a) > 1:
                    flags = a[1:]
                    if "c" in flags:
                        return cur_cmd, cur_args, True
                    # If short flag ends with w or E (taking next argv as value)
                    if flags.endswith(("w", "E")):
                        i += 2
                    else:
                        i += 1
                    continue
                if a.startswith("--"):
                    i += 1
                    continue
                # First positional arg is lockfile or fd; next is the command
                i += 1
                break
            if i < len(cur_args):
                nxt = cur_args[i]
                if (
                    nxt == "-c"
                    or nxt == "--command"
                    or nxt.startswith("--command=")
                    or (nxt.startswith("-") and not nxt.startswith("--") and "c" in nxt[1:])
                ):
                    return cur_cmd, cur_args, True
                cur_cmd = nxt
                cur_args = cur_args[i + 1:]
                continue
            break
        if base == "dbus-run-session":
            i = 0
            while i < len(cur_args):
                a = cur_args[i]
                if a == "--":
                    i += 1
                    break
                if a in ("--config-file", "--dbus-daemon"):
                    i += 2
                    continue
                if a.startswith(("--config-file=", "--dbus-daemon=")):
                    i += 1
                    continue
                if a.startswith("-"):
                    i += 1
                    continue
                break
            if i < len(cur_args):
                cur_cmd = cur_args[i]
                cur_args = cur_args[i + 1:]
                continue
            break
        if base == "command":
            i = 0
            query_only = False
            while i < len(cur_args):
                a = cur_args[i]
                if a == "--":
                    i += 1
                    break
                if a.startswith("-") and not a.startswith("--") and len(a) > 1:
                    if "v" in a[1:] or "V" in a[1:]:
                        query_only = True
                    i += 1
                    continue
                if a.startswith("-"):
                    i += 1
                    continue
                break
            if query_only:
                return cur_cmd, cur_args, False
            if i < len(cur_args):
                cur_cmd = cur_args[i]
                cur_args = cur_args[i + 1:]
                continue
            break
        if base == "stdbuf":
            i = 0
            while i < len(cur_args):
                a = cur_args[i]
                if a == "--":
                    i += 1
                    break
                if a in ("-i", "--input", "-o", "--output", "-e", "--error"):
                    i += 2
                    continue
                if a.startswith(("--input=", "--output=", "--error=")) or (
                    len(a) > 2 and a[:2] in ("-i", "-o", "-e")
                ):
                    i += 1
                    continue
                if a.startswith("-"):
                    i += 1
                    continue
                break
            if i < len(cur_args):
                cur_cmd = cur_args[i]
                cur_args = cur_args[i + 1:]
                continue
            break
        if base == "chrt":
            i = 0
            no_cmd = False
            while i < len(cur_args):
                a = cur_args[i]
                if a == "--":
                    i += 1
                    break
                if a in ("-p", "--pid", "-m", "--max"):
                    no_cmd = True
                    i += 1
                    continue
                if a in ("--sched-runtime", "--sched-period", "--sched-deadline"):
                    i += 2
                    continue
                if a.startswith(("--sched-runtime=", "--sched-period=", "--sched-deadline=")):
                    i += 1
                    continue
                if a.startswith("-"):
                    i += 1
                    continue
                # First positional arg is priority; next is the command
                i += 1
                break
            if not no_cmd and i < len(cur_args):
                cur_cmd = cur_args[i]
                cur_args = cur_args[i + 1:]
                continue
            break
        if base == "taskset":
            i = 0
            no_cmd = False
            while i < len(cur_args):
                a = cur_args[i]
                if a == "--":
                    i += 1
                    break
                if a in ("-p", "--pid") or _has_short_flag(a, "p"):
                    no_cmd = True
                    i += 1
                    continue
                if a.startswith("-"):
                    i += 1
                    continue
                # First positional arg is mask/cpu-list; next is the command
                i += 1
                break
            if not no_cmd and i < len(cur_args):
                cur_cmd = cur_args[i]
                cur_args = cur_args[i + 1:]
                continue
            break
        break

    # Conservative rule for unknown wrappers whose downstream argv executes a script runner or -c/-e
    eff_base = os.path.basename(cur_cmd)
    if eff_base and not _is_script_runner(eff_base) and eff_base not in NON_WRAPPER_TOOLS:
        for a in cur_args:
            if a in ("-c", "-e"):
                return cur_cmd, cur_args, True
            if not a.startswith("-") and a and _is_script_runner(os.path.basename(a)):
                return cur_cmd, cur_args, True

    return cur_cmd, cur_args, False


def _is_safe_repo_script_subdir(rel_path: str) -> str | None:
    """Return narrow repo subdir to hash if rel_path is inside an isolated subdir, else None (must hash '.')."""
    parent = os.path.dirname(rel_path)
    if not parent or parent in UNSAFE_SUBDIR_PARENTS or parent.startswith("tests/"):
        return None
    return parent


def _classify_script_runner_call(
    cmd_base: str,
    args: list[str],
    abs_cwd: str,
    repo_real: str,
) -> tuple[bool, str | None, str | None]:
    """Conservatively classify a script-runner subprocess invocation.

    Returns (must_hash_whole_repo, safe_subdir_to_hash, script_rel_path).
    Any inline code (-c/-e/-m/awk program), stdin execution, external/TMPDIR script,
    or script in repo root / tests / scripts / QML top-level dir forces whole-repo tree hash ('.').
    """
    if cmd_base in ("awk", "gawk", "mawk", "nawk"):
        return True, None, None

    script_arg: str | None = None
    if cmd_base in SHELL_RUNNERS:
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--":
                if i + 1 < len(args):
                    script_arg = args[i + 1]
                break
            if a == "-":
                return True, None, None
            if a in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
                i += 2
                continue
            if a.startswith("--"):
                i += 1
                continue
            if a.startswith("-") and len(a) > 1:
                flags = a[1:]
                if "c" in flags or "s" in flags:
                    return True, None, None
                i += 1
                continue
            if a.startswith("+") and len(a) > 1:
                i += 1
                continue
            script_arg = a
            break
    elif cmd_base.startswith("python"):
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--":
                if i + 1 < len(args):
                    script_arg = args[i + 1]
                break
            if a == "-":
                return True, None, None
            if a in ("-W", "-X", "--check-hash-based-pycs"):
                i += 2
                continue
            if a.startswith("--"):
                i += 1
                continue
            if a.startswith("-") and len(a) > 1:
                flags = a[1:]
                if "c" in flags or "m" in flags:
                    return True, None, None
                i += 1
                continue
            script_arg = a
            break
    elif cmd_base == "node":
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--":
                if i + 1 < len(args):
                    script_arg = args[i + 1]
                break
            if a in ("-", "-e", "--eval", "-p", "--print", "-r", "--require", "--import"):
                return True, None, None
            if a.startswith(("--eval=", "--print=", "--require=", "--import=")):
                return True, None, None
            if a.startswith("-"):
                i += 1
                continue
            script_arg = a
            break
    elif cmd_base in ("perl", "ruby"):
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--":
                if i + 1 < len(args):
                    script_arg = args[i + 1]
                break
            if a == "-":
                return True, None, None
            if a.startswith("-") and len(a) > 1:
                flags = a[1:]
                if any(ch in flags for ch in ("e", "E", "M")):
                    return True, None, None
                i += 1
                continue
            script_arg = a
            break
    elif cmd_base in LUA_RUNNERS or cmd_base.startswith("lua"):
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--":
                if i + 1 < len(args):
                    script_arg = args[i + 1]
                break
            if a == "-":
                return True, None, None
            if a in ("-e", "-l"):
                return True, None, None
            if a.startswith("-") and len(a) > 1:
                flags = a[1:]
                if "e" in flags or "l" in flags:
                    return True, None, None
                i += 1
                continue
            script_arg = a
            break
    else:
        return True, None, None

    if not script_arg:
        return True, None, None

    script_abs = script_arg if os.path.isabs(script_arg) else os.path.join(abs_cwd, script_arg)
    if not os.path.isfile(script_abs):
        return True, None, None
    rel_script = _rel_in_repo(script_abs, repo_real)
    if rel_script is None:
        # External script (e.g. TMPDIR/harness.sh) can source/import arbitrary repo files!
        return True, None, None
    safe_dir = _is_safe_repo_script_subdir(rel_script)
    if safe_dir is None:
        return True, None, rel_script
    return False, safe_dir, rel_script
EXTERNAL_STDLIB_PREFIXES = ("/usr/lib/python", "/usr/lib64/python", "/usr/lib/node_modules")


def nocache_enabled() -> bool:
    return os.environ.get("MACSHELL_CHECK_NOCACHE") == "1"


def cache_base_dir() -> Path:
    base = os.environ.get("MACSHELL_CACHE_DIR") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
        "macshell-check",
    )
    return Path(base)


def results_cache_dir() -> Path:
    return cache_base_dir() / "results-v1"


def sha256_stat_cache_path() -> Path:
    return cache_base_dir() / "sha256-stat-v1.json"


class _PersistentSha256Cache:
    """Safe persistent (mtime_ns, size, ino, ctime_ns) -> sha256 cache.

    Guards against racily clean files by refusing to read or persist entries
    whose mtime is within STAT_CACHE_RACY_WINDOW_NS of the current clock.
    """

    def __init__(self, path: Path | None = None, enabled: bool = True) -> None:
        self.path = path or sha256_stat_cache_path()
        self.enabled = enabled and not nocache_enabled()
        self._data: dict[str, list] = {}
        self._loaded = False
        self._dirty = False

    def _ensure_loaded(self) -> None:
        if self._loaded or not self.enabled:
            return
        self._loaded = True
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("v") == 1 and isinstance(raw.get("entries"), dict):
                self._data = raw["entries"]
        except (OSError, ValueError):
            self._data = {}

    def get(self, real_path: str, st: os.stat_result) -> str | None:
        if not self.enabled:
            return None
        self._ensure_loaded()
        now_ns = time.time_ns()
        if (now_ns - st.st_mtime_ns) < STAT_CACHE_RACY_WINDOW_NS:
            return None
        rec = self._data.get(real_path)
        if (
            isinstance(rec, list)
            and len(rec) == 5
            and rec[0] == st.st_mtime_ns
            and rec[1] == st.st_size
            and rec[2] == st.st_ino
            and rec[3] == st.st_ctime_ns
            and isinstance(rec[4], str)
        ):
            return rec[4]
        return None

    def put(self, real_path: str, st: os.stat_result, digest: str) -> None:
        if not self.enabled:
            return
        self._ensure_loaded()
        now_ns = time.time_ns()
        if (now_ns - st.st_mtime_ns) < STAT_CACHE_RACY_WINDOW_NS:
            return
        rec = [st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns, digest]
        if self._data.get(real_path) != rec:
            self._data[real_path] = rec
            self._dirty = True

    def save(self) -> None:
        if not self.enabled or not self._dirty:
            return
        try:
            write_cache_entry(self.path, {"v": 1, "entries": self._data})
            self._dirty = False
        except OSError:
            pass


_ACTIVE_STAT_CACHE: _PersistentSha256Cache | None = None


def _fast_realpath(path: str, memo: dict[str, str] | None) -> str:
    if memo is None:
        return os.path.realpath(path)
    cached = memo.get(path)
    if cached is not None:
        return cached
    if not os.path.isabs(path):
        return os.path.realpath(path)
    parent, base = os.path.split(path)
    if not base or not parent or parent == path:
        return os.path.realpath(path)
    joined = os.path.join(_fast_realpath(parent, memo), base)
    real = os.path.realpath(joined) if os.path.islink(joined) else joined
    memo[path] = real
    return real


def sha256_file(
    path: str | Path,
    memo: dict[str, str | None] | None = None,
    real_memo: dict[str, str] | None = None,
) -> str | None:
    key = str(path)
    if memo is not None and key in memo:
        return memo[key]
    digest: str | None = None
    try:
        st = os.stat(path)
        sc = _ACTIVE_STAT_CACHE
        real_key = ""
        if sc is not None and sc.enabled:
            if os.path.isabs(key) and os.path.normpath(key) == key:
                real_key = key
            else:
                real_key = _fast_realpath(key, real_memo)
            cached = sc.get(real_key, st)
            if cached is not None:
                if memo is not None:
                    memo[key] = cached
                return cached
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        digest = h.hexdigest()
        if sc is not None and sc.enabled:
            st_after = os.stat(path)
            if (
                st_after.st_mtime_ns == st.st_mtime_ns
                and st_after.st_size == st.st_size
                and st_after.st_ino == st.st_ino
                and st_after.st_ctime_ns == st.st_ctime_ns
            ):
                sc.put(real_key, st_after, digest)
    except OSError:
        digest = None
    if memo is not None:
        memo[key] = digest
    return digest


def _mode_to_kind(mode: int) -> str:
    import stat as stat_mod
    if stat_mod.S_ISLNK(mode):
        return "link"
    if stat_mod.S_ISREG(mode):
        return "file"
    if stat_mod.S_ISDIR(mode):
        return "dir"
    return "other"


def stat_dep_sig(
    path: str | Path,
    *,
    check_exec: bool = False,
    memo: dict[tuple[str, bool], dict] | None = None,
    orig_lstat=None,
    orig_stat=None,
) -> dict:
    """Return existence+kind dependency signature for S-dependencies.

    Kinds: 'missing', 'file', 'dir', 'link' (with 'target_kind' and 'link_target'), 'other'.
    Files with st_nlink > 1 also carry their hardlink identity.
    When check_exec=True and path resolves to an existing entry, also includes 'exec'.
    """
    key = (str(path), check_exec)
    if memo is not None and key in memo:
        return memo[key]
    _lstat = orig_lstat or os.lstat
    _stat = orig_stat or os.stat
    sig: dict
    try:
        lst = _lstat(path)
        lkind = _mode_to_kind(lst.st_mode)
        if lkind == "link":
            try:
                target = os.readlink(path)
            except OSError:
                target = None
            try:
                fst = _stat(path)
                tkind = _mode_to_kind(fst.st_mode)
                sig = {
                    "exists": True,
                    "kind": "link",
                    "target_kind": tkind,
                    "mode": stat_mod.S_IMODE(fst.st_mode),
                }
                if tkind == "file":
                    sig["size_nonzero"] = fst.st_size > 0
            except OSError as exc:
                tkind = "missing" if exc.errno in (errno.ENOENT, errno.ENOTDIR) else "error"
                sig = {"exists": True, "kind": "link", "target_kind": tkind}
            sig["link_target"] = target
        else:
            sig = {"exists": True, "kind": lkind, "mode": stat_mod.S_IMODE(lst.st_mode)}
            if lkind == "file":
                sig["size_nonzero"] = lst.st_size > 0
                # Hardlink identity only for shared inodes: plain files stay inode-free so atomic
                # rewrites and fresh clones keep their cache hits.
                if lst.st_nlink > 1:
                    sig["hardlink"] = [lst.st_nlink, lst.st_dev, lst.st_ino]
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ENOTDIR):
            sig = {"exists": False, "kind": "missing"}
        else:
            sig = {"exists": False, "kind": "error"}
    if check_exec and sig.get("exists"):
        sig["exec"] = bool(os.access(path, os.X_OK))
    if memo is not None:
        memo[key] = sig
    return sig


def git_head_state(repo_dir: str | Path, memo: dict[str, dict | None] | None = None) -> dict | None:
    """Resolve current git HEAD commit SHA + symbolic ref, working in both normal repos and linked worktrees."""
    key = os.path.realpath(repo_dir)
    if memo is not None and key in memo:
        return memo[key]
    state: dict | None = None
    try:
        r_sha = subprocess.run(
            ["git", "-C", key, "rev-parse", "--verify", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        sha = r_sha.stdout.strip() if r_sha.returncode == 0 else None
        r_ref = subprocess.run(
            ["git", "-C", key, "symbolic-ref", "-q", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        ref = r_ref.stdout.strip() if r_ref.returncode == 0 else None
        if sha is not None or ref is not None:
            state = {"sha": sha, "ref": ref}
    except (OSError, subprocess.TimeoutExpired):
        state = None
    if memo is not None:
        memo[key] = state
    return state


def _append_ld_preload(existing: str | None, lib_path: str) -> str:
    parts = [p for p in (existing or "").split(":") if p]
    real_lib = os.path.realpath(lib_path)
    if not any(os.path.realpath(p) == real_lib for p in parts):
        parts.append(lib_path)
    return ":".join(parts)


def _env_get_str(env_arg, key: str) -> str | None:
    """Safely read an environment variable from str, bytes, os.environ, or os.environb mappings."""
    if not env_arg:
        return None
    raw = None
    try:
        raw = env_arg.get(key)
    except TypeError:
        raw = None
    if raw is None:
        try:
            raw = env_arg.get(os.fsencode(key))
        except TypeError:
            raw = None
    if raw is None:
        return None
    return os.fsdecode(raw) if isinstance(raw, bytes) else str(raw)


def _is_nested_dt_env(env_arg, outer_trace_dir: str) -> bool:
    """Return True if env_arg sets an absolute MACSHELL_DEPTRACE_DIR distinct from outer_trace_dir."""
    s = _env_get_str(env_arg, "MACSHELL_DEPTRACE_DIR")
    if not s:
        return False
    return s.startswith("/") and os.path.normpath(s) != os.path.normpath(outer_trace_dir)


def _inject_deptrace_env(
    env_arg,
    lib_path: str,
    trace_dir: str,
    *,
    preserve_nested_dir: bool = False,
    mirror_nested: bool = False,
    mirror_dir: str | None = None,
) -> dict:
    """Return a shallow copy of env_arg with LD_PRELOAD and MACSHELL_DEPTRACE_DIR injected.

    When preserve_nested_dir=True and env_arg already carries an explicit absolute
    MACSHELL_DEPTRACE_DIR, leave that directory intact so nested tracers receive
    their own logs. When mirror_nested=True, propagate MACSHELL_DEPTRACE_MIRROR_NESTED=1
    unless already explicitly set. When mirror_dir is set, propagate
    MACSHELL_DEPTRACE_MIRROR_DIR unless already explicitly set.
    """
    new_env = dict(env_arg)
    use_bytes = (
        (bool(new_env) and all(isinstance(k, bytes) for k in new_env))
        or env_arg is getattr(os, "environb", None)
    )
    if use_bytes:
        raw_ld = new_env.get(b"LD_PRELOAD")
        ld_str = os.fsdecode(raw_ld) if isinstance(raw_ld, bytes) else (raw_ld or "")
        new_env[b"LD_PRELOAD"] = os.fsencode(_append_ld_preload(ld_str, lib_path))
        cur_dt = new_env.get(b"MACSHELL_DEPTRACE_DIR")
        cur_dt_s = os.fsdecode(cur_dt) if isinstance(cur_dt, bytes) else (str(cur_dt) if cur_dt else "")
        if not (preserve_nested_dir and cur_dt_s.startswith("/")):
            new_env[b"MACSHELL_DEPTRACE_DIR"] = os.fsencode(trace_dir)
        if mirror_nested and b"MACSHELL_DEPTRACE_MIRROR_NESTED" not in new_env:
            new_env[b"MACSHELL_DEPTRACE_MIRROR_NESTED"] = b"1"
        if mirror_dir and b"MACSHELL_DEPTRACE_MIRROR_DIR" not in new_env:
            new_env[b"MACSHELL_DEPTRACE_MIRROR_DIR"] = os.fsencode(mirror_dir)
    else:
        raw_ld = new_env.get("LD_PRELOAD")
        ld_str = os.fsdecode(raw_ld) if isinstance(raw_ld, bytes) else (raw_ld or "")
        new_env["LD_PRELOAD"] = _append_ld_preload(ld_str, lib_path)
        cur_dt = new_env.get("MACSHELL_DEPTRACE_DIR")
        cur_dt_s = os.fsdecode(cur_dt) if isinstance(cur_dt, bytes) else (str(cur_dt) if cur_dt else "")
        if not (preserve_nested_dir and cur_dt_s.startswith("/")):
            new_env["MACSHELL_DEPTRACE_DIR"] = trace_dir
        if mirror_nested and "MACSHELL_DEPTRACE_MIRROR_NESTED" not in new_env:
            new_env["MACSHELL_DEPTRACE_MIRROR_NESTED"] = "1"
        if mirror_dir and "MACSHELL_DEPTRACE_MIRROR_DIR" not in new_env:
            new_env["MACSHELL_DEPTRACE_MIRROR_DIR"] = mirror_dir
    return new_env


def _append_deptrace_mirror_dir(env_arg, mirror_dir: str) -> tuple[dict, bool]:
    """Append mirror_dir to MACSHELL_DEPTRACE_MIRROR_DIR; return (env, overflow)."""
    new_env = dict(env_arg)
    use_bytes = (
        (bool(new_env) and all(isinstance(k, bytes) for k in new_env))
        or env_arg is getattr(os, "environb", None)
    )
    key = b"MACSHELL_DEPTRACE_MIRROR_DIR" if use_bytes else "MACSHELL_DEPTRACE_MIRROR_DIR"
    raw = new_env.get(key)
    cur = os.fsdecode(raw) if isinstance(raw, bytes) else (str(raw) if raw else "")
    parts = [p for p in cur.split(":") if p]
    target = os.path.normpath(mirror_dir)
    if any(os.path.normpath(p) == target for p in parts):
        return new_env, False
    if len(parts) >= 4:
        return dict(env_arg), True
    parts.append(mirror_dir)
    val = ":".join(parts)
    new_env[key] = os.fsencode(val) if use_bytes else val
    return new_env, False


def _is_known_static_leaf(exe_path: str) -> bool:
    for cand in (exe_path, os.path.realpath(exe_path)):
        base = os.path.basename(cand)
        if (
            base in DEPTRACE_KNOWN_STATIC_LEAF_BASES
            or base.startswith("ld-linux")
            or base.startswith("ld-musl")
        ) and any(cand.startswith(pref) for pref in DEPTRACE_SYSTEM_DIR_PREFIXES):
            return True
    return False


def _is_static_elf(exe_path: str, memo: dict[tuple, bool] | None = None) -> bool:
    """Return True iff exe_path is an existing ELF executable with no PT_INTERP segment."""
    try:
        real_exe = os.path.realpath(exe_path)
        st = os.stat(real_exe)
    except OSError:
        return False
    mkey = (real_exe, st.st_mtime_ns, st.st_size, st.st_ino)
    if memo is not None and mkey in memo:
        return memo[mkey]
    import struct

    is_static = False
    try:
        with open(real_exe, "rb") as fh:
            hdr = fh.read(64)
            if len(hdr) >= 52 and hdr[:4] == b"\x7fELF":
                ei_class = hdr[4]
                ei_data = hdr[5]
                endian = "<" if ei_data == 1 else (">" if ei_data == 2 else "")
                if not endian or ei_class not in (1, 2):
                    is_static = True
                else:
                    if ei_class == 2 and len(hdr) >= 64:
                        e_phoff = struct.unpack_from(endian + "Q", hdr, 32)[0]
                        e_phentsize, e_phnum = struct.unpack_from(endian + "HH", hdr, 54)
                    elif ei_class == 1:
                        e_phoff = struct.unpack_from(endian + "I", hdr, 28)[0]
                        e_phentsize, e_phnum = struct.unpack_from(endian + "HH", hdr, 42)
                    else:
                        e_phoff, e_phentsize, e_phnum = 0, 0, 0
                    if e_phnum == 0 or e_phentsize < 4:
                        is_static = True
                    else:
                        fh.seek(e_phoff)
                        has_interp = False
                        for _ in range(e_phnum):
                            ph = fh.read(e_phentsize)
                            if len(ph) < 4:
                                break
                            p_type = struct.unpack_from(endian + "I", ph, 0)[0]
                            if p_type == 3:  # PT_INTERP
                                has_interp = True
                                break
                        is_static = not has_interp
    except OSError:
        is_static = False
    if memo is not None:
        memo[mkey] = is_static
    return is_static


def parse_deptrace_logs(
    deptrace_dir: str | Path,
    *,
    require_logs: bool = True,
    static_elf_memo: dict[tuple, bool] | None = None,
) -> dict:
    """Parse MACSHELL_DEPTRACE_DIR/<pid>.log files written by libdeptrace.so.

    Log protocol (one record per line):
      R <abs_path>  Content read dependency (sha256 with stat cache)
      L <abs_dir>   Directory listing dependency (sorted entry names only)
      S <abs_path>  Stat/access dependency ((exists, kind))
      X <abs_exe>   Executed binary (unknown static ELFs force '.' fallback)
      E <reason>    Incomplete trace / shim error (forces '.' fallback)
    """
    reads: set[str] = set()
    listings: set[str] = set()
    stats: set[str] = set()
    execs: set[str] = set()
    errors: list[str] = []
    static_unknown: list[str] = []
    force_dot = False
    memo = static_elf_memo if static_elf_memo is not None else {}

    dpath = Path(deptrace_dir)
    if not dpath.is_dir():
        return {
            "reads": reads,
            "listings": listings,
            "stats": stats,
            "execs": execs,
            "errors": ["missing-deptrace-dir"],
            "static_unknown": static_unknown,
            "force_dot": True,
        }

    log_files = sorted(p for p in dpath.iterdir() if p.is_file() and p.name.endswith(".log"))
    if not log_files and require_logs:
        return {
            "reads": reads,
            "listings": listings,
            "stats": stats,
            "execs": execs,
            "errors": ["no-deptrace-logs"],
            "static_unknown": static_unknown,
            "force_dot": True,
        }

    for lf in log_files:
        try:
            raw_bytes = lf.read_bytes()
        except OSError as exc:
            errors.append(f"read-error:{lf.name}:{exc}")
            force_dot = True
            continue
        for raw_line in raw_bytes.splitlines():
            line = raw_line.decode("utf-8", "surrogateescape").rstrip("\r")
            if not line:
                continue
            if " " not in line:
                errors.append(f"malformed-line:{lf.name}")
                force_dot = True
                continue
            tag, payload = line.split(" ", 1)
            if tag in DEPTRACE_ENCODED_TAGS:
                if not payload:
                    errors.append(f"malformed-record:{lf.name}:{tag}")
                    force_dot = True
                    continue
                # Validate strictly: every '%' must start one of %0A, %0D, %25.
                bad_pct = False
                pos = 0
                while True:
                    idx = payload.find("%", pos)
                    if idx < 0:
                        break
                    tok = payload[idx:idx + 3]
                    if tok not in ("%0A", "%0D", "%25"):
                        bad_pct = True
                        break
                    pos = idx + 3
                if bad_pct:
                    errors.append(f"malformed-escape:{lf.name}:{tag}")
                    force_dot = True
                    continue
                payload = DEPTRACE_ENC_RE.sub(
                    lambda m: "\n" if m.group(1) == "0A" else ("\r" if m.group(1) == "0D" else "%"),
                    payload,
                )
                tag = DEPTRACE_ENCODED_TAGS[tag]
            elif tag not in DEPTRACE_TAGS or not payload:
                errors.append(f"malformed-record:{lf.name}:{tag}")
                force_dot = True
                continue
            if tag == "E":
                errors.append(payload)
                force_dot = True
                continue
            if not payload.startswith("/"):
                errors.append(f"relative-path:{lf.name}:{tag}")
                force_dot = True
                continue
            norm = os.path.abspath(payload)
            if tag == "R":
                reads.add(norm)
            elif tag == "L":
                listings.add(norm)
            elif tag == "S":
                stats.add(norm)
            elif tag == "X":
                execs.add(norm)

    for exe in sorted(execs):
        if _is_static_elf(exe, memo) and not _is_known_static_leaf(exe):
            static_unknown.append(exe)
            errors.append(f"unknown-static-elf:{exe}")
            force_dot = True

    return {
        "reads": reads,
        "listings": listings,
        "stats": stats,
        "execs": execs,
        "errors": errors,
        "static_unknown": static_unknown,
        "force_dot": force_dot,
    }


def stat_sig(path: str | Path, memo: dict[str, dict | None] | None = None) -> dict | None:
    key = str(path)
    if memo is not None and key in memo:
        return memo[key]
    try:
        st = os.stat(path)
        sig = {"mtime_ns": st.st_mtime_ns, "size": st.st_size}
    except OSError:
        sig = None
    if memo is not None:
        memo[key] = sig
    return sig


def listdir_sorted(path: str | Path, memo: dict[str, list[str] | None] | None = None) -> list[str] | None:
    key = str(path)
    if memo is not None and key in memo:
        return memo[key]
    try:
        entries = sorted(os.listdir(path))
    except OSError:
        entries = None
    if memo is not None:
        memo[key] = entries
    return entries


def job_cache_key(job_id: str, kind: str, cmd: list[str]) -> str:
    payload = json.dumps({"v": CACHE_VERSION, "job_id": job_id, "kind": kind, "cmd": cmd}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def env_fingerprint(
    kind: str,
    env_override: dict[str, str] | None = None,
    memo: dict[tuple[str, tuple[tuple[str, str], ...]], dict[str, str]] | None = None,
) -> dict[str, str]:
    memo_key = (kind, tuple(sorted((env_override or {}).items())))
    if memo is not None and memo_key in memo:
        return memo[memo_key]
    merged = dict(os.environ)
    if env_override:
        for k, v in env_override.items():
            if v is None:
                merged.pop(k, None)
            else:
                merged[k] = v
    fp: dict[str, str] = {}
    for k in ENV_KEYS_ALWAYS:
        if k in merged:
            fp[k] = merged[k]
    if kind == "python" and "PYTHONPATH" in merged:
        fp["PYTHONPATH"] = merged["PYTHONPATH"]
    if kind in ("node", "node-batch") and "NODE_OPTIONS" in merged:
        fp["NODE_OPTIONS"] = merged["NODE_OPTIONS"]
    for k, v in merged.items():
        if k.startswith("QT_"):
            fp[k] = v
        elif k.startswith("MACSHELL_") and k not in ENV_IGNORED_MACSHELL:
            fp[k] = v
    if memo is not None:
        memo[memo_key] = fp
    return fp


def _cached_node_version(node_bin: str, node_real: str, sig: object) -> str:
    cache_path = None
    raw = ""
    if not nocache_enabled():
        cache_path = cache_base_dir() / "node-version-v1.txt"
        try:
            raw = cache_path.read_text(encoding="utf-8")
        except OSError:
            raw = ""
    key = f"{node_real}\0{sig}"
    if raw:
        stored_key, _, stored_ver = raw.partition("\n")
        if stored_key == key:
            return stored_ver
    try:
        ver = subprocess.run([node_bin, "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
    except OSError:
        ver = ""
    if cache_path is not None:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = f"{cache_path}.tmp.{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(f"{key}\n{ver}")
            os.replace(tmp, cache_path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return ver


def tool_fingerprint(
    kind: str,
    repo_root: Path,
    file_memo: dict[str, str | None] | None = None,
    stat_memo: dict[str, dict | None] | None = None,
    tool_memo: dict[str, str] | None = None,
) -> str:
    if tool_memo is not None and kind in tool_memo:
        return tool_memo[kind]
    h = hashlib.sha256()
    h.update(f"v={CACHE_VERSION}\0kind={kind}\0".encode("utf-8"))
    self_hash = sha256_file(SELF_PATH, file_memo) or "missing"
    h.update(f"self={self_hash}\0".encode("utf-8"))
    if kind == "python":
        exe = os.path.realpath(sys.executable)
        sig = stat_sig(exe, stat_memo)
        h.update(f"py={sys.version}\0exe={exe}\0sig={sig}\0".encode("utf-8"))
    elif kind in ("node", "node-batch"):
        node_bin = shutil.which("node") or "node"
        node_real = os.path.realpath(node_bin) if os.path.exists(node_bin) else node_bin
        sig = stat_sig(node_real, stat_memo)
        ver = _cached_node_version(node_bin, node_real, sig)
        runner_hash = sha256_file(repo_root / "tests" / "run-all.mjs", file_memo) or "missing"
        h.update(f"node={ver}\0exe={node_real}\0sig={sig}\0runner={runner_hash}\0".encode("utf-8"))
    digest = h.hexdigest()
    if tool_memo is not None:
        tool_memo[kind] = digest
    return digest


def _rel_in_repo(abs_path: str, repo_real: str) -> str | None:
    try:
        real = os.path.realpath(abs_path)
    except OSError:
        real = os.path.abspath(abs_path)
    if real == repo_real:
        return "."
    prefix = repo_real + os.sep
    if real.startswith(prefix):
        rel = real[len(prefix):].replace(os.sep, "/")
        if rel == ".git" or rel.startswith(".git/"):
            return None
        return rel
    # Also check lexical abspath in case of non-existent path inside repo
    lex = os.path.abspath(abs_path)
    if lex == repo_real:
        return "."
    if lex.startswith(prefix):
        rel = lex[len(prefix):].replace(os.sep, "/")
        if rel == ".git" or rel.startswith(".git/"):
            return None
        return rel
    return None


def _repo_symlinks_on_path(abs_path: str, repo_real: str) -> list[str]:
    """Repo-relative symlinks crossed while resolving abs_path; retargeting any of them changes what it names."""
    lex = os.path.abspath(abs_path)
    prefix = repo_real + os.sep
    if not lex.startswith(prefix) or os.path.realpath(lex) == lex:
        return []
    links: list[str] = []
    cur = repo_real
    for part in lex[len(prefix):].split(os.sep):
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            if cur.startswith(prefix):
                links.append(cur[len(prefix):].replace(os.sep, "/"))
            cur = os.path.realpath(cur)
    return links


def _is_qt_qml_disk_cache_path(abs_path: str) -> bool:
    """Return True for Qt's derived QML disk compilation cache.

    Only paths strictly inside <cache_root>/QtProject/ with an exact "qmlcache"
    path component are ignored, where <cache_root> is realpath(XDG_CACHE_HOME)
    when set to an absolute path, else realpath($HOME/.cache). The candidate is
    realpath-resolved first, so symlinks out of the cache (e.g. qmlcache -> /etc)
    or traversal segments never match. Qt writes fresh qmlc/jsc artifacts here
    for every uncached Qt invocation; they are compiler outputs derived from
    tracked repo sources, not independent inputs.
    """
    if not abs_path or not abs_path.startswith("/"):
        return False
    xdg_cache = os.environ.get("XDG_CACHE_HOME") or ""
    if xdg_cache and os.path.isabs(xdg_cache):
        cache_root = os.path.realpath(xdg_cache)
    else:
        home = os.environ.get("HOME") or ""
        if not home:
            return False
        cache_root = os.path.realpath(os.path.join(home, ".cache"))
    qt_root = os.path.realpath(os.path.join(cache_root, "QtProject"))
    candidate = os.path.realpath(os.path.abspath(abs_path))
    try:
        rel = os.path.relpath(candidate, qt_root)
    except ValueError:
        return False
    if rel in (".", "..") or rel.startswith(".." + os.sep) or os.path.isabs(rel):
        return False
    return "qmlcache" in [part for part in rel.split(os.sep) if part]


def _is_ignored_external(abs_path: str, tmp_prefixes: tuple[str, ...], cache_prefix: str) -> bool:
    if not abs_path.startswith("/"):
        return True
    if _is_qt_qml_disk_cache_path(abs_path):
        return True
    for pref in EXTERNAL_VOLATILE_PREFIXES:
        if abs_path.startswith(pref):
            return True
    for pref in EXTERNAL_STDLIB_PREFIXES:
        if abs_path.startswith(pref):
            return True
    if abs_path == cache_prefix or abs_path.startswith(cache_prefix + "/"):
        return True
    for tp in tmp_prefixes:
        if tp and (abs_path == tp or abs_path.startswith(tp + "/")):
            return True
    return False


def normalize_tree_roots(roots: set[str] | list[str]) -> list[str]:
    cleaned: set[str] = set()
    for r in roots:
        r = r.strip().strip("/")
        if not r or r == ".":
            return ["."]
        cleaned.add(r)
    ordered = sorted(cleaned)
    result: list[str] = []
    for r in ordered:
        if any(r == p or r.startswith(p + "/") for p in result):
            continue
        result.append(r)
    return result


def compute_tree_digest(
    repo_root: Path,
    tree_roots: list[str],
    file_memo: dict[str, str | None] | None = None,
    tree_memo: dict[tuple[str, ...], str] | None = None,
    real_memo: dict[str, str] | None = None,
    all_files_memo: dict | None = None,
) -> str:
    roots = normalize_tree_roots(tree_roots)
    if not roots:
        return ""
    mkey = tuple(roots)
    if tree_memo is not None and mkey in tree_memo:
        return tree_memo[mkey]

    repo_real = os.path.realpath(repo_root)
    rel_files: list[str] = []
    use_git = (Path(repo_real) / ".git").exists()
    if use_git:
        share_all = (
            all_files_memo is not None
            and all(
                ":" not in r
                and "\\" not in r
                and not (any(ch in r for ch in "*?[") and "/" in r)
                for r in roots
            )
        )
        if share_all:
            if "__git_all_files__" in all_files_memo:
                all_list = all_files_memo["__git_all_files__"]
            else:
                all_list = None
                cmd = ["git", "-C", repo_real, "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
                env = {k: v for k, v in os.environ.items() if not (k.startswith("GIT_") and k.endswith("_PATHSPECS"))}
                r = subprocess.run(cmd, capture_output=True, timeout=30, env=env)
                if r.returncode == 0:
                    all_list = []
                    seen_all: set[str] = set()
                    for raw in r.stdout.split(b"\0"):
                        if not raw:
                            continue
                        rel = raw.decode("utf-8", "surrogateescape")
                        if rel not in seen_all:
                            seen_all.add(rel)
                            all_list.append(rel)
                all_files_memo["__git_all_files__"] = all_list
            if all_list is None:
                use_git = False
            elif roots != ["."]:
                import fnmatch

                suffixes: list[str] = []
                patterns: list[str] = []
                prefixes: list[tuple[str, str]] = []
                for r in roots:
                    if any(ch in r for ch in "*?["):
                        if r.startswith("*.") and not any(ch in r[1:] for ch in "*?["):
                            suffixes.append(r[1:])
                        else:
                            patterns.append(r)
                    else:
                        prefixes.append((r, r + "/"))
                rel_files = [
                    rel
                    for rel in all_list
                    if any(rel.endswith(sfx) for sfx in suffixes)
                    or any(rel == r or rel.startswith(pfx) for r, pfx in prefixes)
                    or any(fnmatch.fnmatchcase(rel, pat) for pat in patterns)
                ]
            else:
                rel_files = list(all_list)
        else:
            cmd = ["git", "-C", repo_real, "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
            if roots != ["."]:
                cmd.append("--")
                cmd.extend(roots)
            env = {k: v for k, v in os.environ.items() if not (k.startswith("GIT_") and k.endswith("_PATHSPECS"))}
            r = subprocess.run(cmd, capture_output=True, timeout=30, env=env)
            if r.returncode == 0:
                seen: set[str] = set()
                for raw in r.stdout.split(b"\0"):
                    if not raw:
                        continue
                    rel = raw.decode("utf-8", "surrogateescape")
                    if rel not in seen:
                        seen.add(rel)
                        rel_files.append(rel)
            else:
                use_git = False

    if not use_git:
        import fnmatch

        seen_set: set[str] = set()

        def walk_entries(start: str):
            # Like git: symlinks (to dirs too) are leaf entries and are never descended.
            for dirpath, dirnames, filenames in os.walk(start):
                leaves = list(filenames)
                for d in list(dirnames):
                    if d == ".git" or os.path.islink(os.path.join(dirpath, d)):
                        dirnames.remove(d)
                        if d != ".git":
                            leaves.append(d)
                for fn in leaves:
                    yield os.path.relpath(os.path.join(dirpath, fn), repo_real).replace(os.sep, "/")

        for root in roots:
            if any(ch in root for ch in "*?["):
                seen_set.update(rel for rel in walk_entries(repo_real) if fnmatch.fnmatchcase(rel, root))
                continue
            start = repo_real if root == "." else os.path.join(repo_real, root)
            if not os.path.lexists(start):
                continue
            if os.path.islink(start) or not os.path.isdir(start):
                seen_set.add(os.path.relpath(start, repo_real).replace(os.sep, "/"))
                continue
            seen_set.update(walk_entries(start))
        rel_files = sorted(seen_set)
    else:
        rel_files.sort()

    h = hashlib.sha256()
    h.update(f"roots={roots}\0".encode("utf-8"))
    for rel in rel_files:
        full = os.path.join(repo_real, rel)
        digest = sha256_file(full, file_memo, real_memo) or "MISSING"
        if os.path.islink(full):
            try:
                digest = f"SYMLINK:{os.readlink(full)}\0{digest}"
            except OSError:
                digest = "SYMLINK-UNREADABLE"
        h.update(rel.encode("utf-8", "surrogateescape"))
        h.update(b"\0")
        h.update(digest.encode("utf-8", "surrogateescape"))
        h.update(b"\0")
    out = h.hexdigest()
    if tree_memo is not None:
        tree_memo[mkey] = out
    return out


_GIT_GLOBAL_VALUE_OPTS = frozenset({
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env",
})
_GIT_PATHSPEC_FORCE_FLAGS = {
    "--glob-pathspecs": "git_glob_pathspecs",
    "--icase-pathspecs": "git_icase_pathspecs",
    "--noglob-pathspecs": "git_noglob_pathspecs",
    "--literal-pathspecs": "git_literal_pathspecs",
    "--pathspec-file-nul": "git_pathspec_file_nul",
}
_GIT_PATHSPEC_ENVS = (
    "GIT_ICASE_PATHSPECS",
    "GIT_GLOB_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
    "GIT_LITERAL_PATHSPECS",
)
_GIT_CONFIG_ENVS = (
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
    "GIT_CONFIG_GLOBAL",
    "GIT_CONFIG_SYSTEM",
)


def _git_env_truthy(name: str) -> bool:
    val = os.environ.get(name)
    return bool(val) and val.strip().lower() not in ("0", "false", "no", "off")


def _git_ignorecase_value(val: str) -> bool:
    v = val.strip()
    if "=" in v:
        key, _setting = v.split("=", 1)
        return key.strip().lower() == "core.ignorecase"
    # `git -c core.ignorecase` (no '=') sets the boolean to true in git.
    return v.lower() == "core.ignorecase"


def _git_config_env_ignorecase(val: str) -> bool:
    if "=" not in val:
        return False
    key, _envvar = val.split("=", 1)
    return key.strip().lower() == "core.ignorecase"


def _parse_git_prefix(args: list[str], abs_cwd: str) -> dict:
    """Parse git global options before the subcommand (no subprocess needed).

    Returns subcmd, subcmd_idx, target (after any -C), target_paths (explicit
    --git-dir/--work-tree/env locations) and conservative force-dot reasons
    for pathspec-affecting flags/env/ignorecase settings or unknown options.
    """
    subcmd = ""
    subcmd_idx = -1
    target = abs_cwd
    target_paths: list[str] = []
    force_reasons: list[str] = []
    i = 0
    n = len(args)
    while i < n:
        a = args[i]
        if a == "--":
            i += 1
            if i < n:
                subcmd = args[i]
                subcmd_idx = i
            break
        if a in ("--git-dir", "--work-tree"):
            force_reasons.append("git_explicit_git_dir" if a == "--git-dir" else "git_explicit_work_tree")
        if a in _GIT_GLOBAL_VALUE_OPTS:
            if i + 1 < n:
                val = args[i + 1]
                if a == "-C":
                    target = os.path.abspath(os.path.join(target, val))
                elif a == "-c":
                    if _git_ignorecase_value(val):
                        force_reasons.append("git_ignorecase_config")
                elif a == "--git-dir":
                    target_paths.append(os.path.abspath(os.path.join(target, val)))
                elif a == "--work-tree":
                    target_paths.append(os.path.abspath(os.path.join(target, val)))
                elif a == "--config-env":
                    if _git_config_env_ignorecase(val):
                        force_reasons.append("git_config_env_ignorecase")
            i += 2
            continue
        if a.startswith("-C") and len(a) > 2:
            target = os.path.abspath(os.path.join(target, a[2:]))
            i += 1
            continue
        if a.startswith("-c") and len(a) > 2:
            if _git_ignorecase_value(a[2:]):
                force_reasons.append("git_ignorecase_config")
            i += 1
            continue
        if a.startswith("--git-dir="):
            val = a.split("=", 1)[1]
            target_paths.append(os.path.abspath(os.path.join(target, val)))
            force_reasons.append("git_explicit_git_dir")
            i += 1
            continue
        if a.startswith("--work-tree="):
            val = a.split("=", 1)[1]
            target_paths.append(os.path.abspath(os.path.join(target, val)))
            force_reasons.append("git_explicit_work_tree")
            i += 1
            continue
        if a.startswith(("--namespace=", "--super-prefix=", "--exec-path=")):
            i += 1
            continue
        if a.startswith("--config-env="):
            val = a.split("=", 1)[1]
            if _git_config_env_ignorecase(val):
                force_reasons.append("git_config_env_ignorecase")
            i += 1
            continue
        if a == "--exec-path":
            i += 1
            continue
        if a in _GIT_PATHSPEC_FORCE_FLAGS:
            force_reasons.append(_GIT_PATHSPEC_FORCE_FLAGS[a])
            i += 1
            continue
        if a.startswith("-"):
            # Unknown global option arity cannot be assumed (e.g. --attr-source HEAD): fail closed.
            force_reasons.append("git_unknown_global_option")
            i += 1
            continue
        subcmd = a
        subcmd_idx = i
        break
    for env_name in _GIT_PATHSPEC_ENVS:
        if _git_env_truthy(env_name):
            force_reasons.append(f"git_env_{env_name.lower()}")
    for env_name in _GIT_CONFIG_ENVS:
        if (os.environ.get(env_name) or "").strip():
            force_reasons.append(f"git_env_{env_name.lower()}")
    for env_name, reason in (("GIT_DIR", "git_env_git_dir"), ("GIT_WORK_TREE", "git_env_git_work_tree")):
        val = os.environ.get(env_name)
        if val and val.strip():
            target_paths.append(os.path.abspath(os.path.join(target, val.strip())))
            force_reasons.append(reason)
    return {
        "subcmd": subcmd,
        "subcmd_idx": subcmd_idx,
        "target": target,
        "target_paths": sorted(set(target_paths)),
        "force_reasons": sorted(set(force_reasons)),
    }


def _git_ls_files_tree_roots(
    eff_args: list[str],
    subcmd_idx: int,
    target: str,
    repo_real: str,
) -> list[str] | None:
    """Parse explicit repo-relative pathspecs from `git ls-files ... -- <dirs>`.

    Returns a list of repo-relative roots when all pathspecs after `--` are
    plain, non-glob, non-magic repo-relative paths; otherwise returns None
    so the caller falls back conservatively to '.'.
    """
    if subcmd_idx < 0 or subcmd_idx >= len(eff_args):
        return None
    tail = eff_args[subcmd_idx + 1:]
    try:
        dash_idx = tail.index("--")
    except ValueError:
        return None
    flags = tail[:dash_idx]
    pathspecs = tail[dash_idx + 1:]
    if not pathspecs:
        return None
    for f in flags:
        if f == "--pathspec-from-file" or f.startswith("--pathspec-from-file="):
            return None
        if f in _GIT_PATHSPEC_FORCE_FLAGS:
            return None
    roots: list[str] = []
    for ps in pathspecs:
        if not ps or os.path.isabs(ps) or ps.startswith(":"):
            return None
        if any(ch in ps for ch in ("*", "?", "[")):
            return None
        joined = os.path.abspath(os.path.join(target, ps))
        rel = _rel_in_repo(joined, repo_real)
        if rel is None or rel == ".":
            return None
        roots.append(rel)
    return normalize_tree_roots(roots) if roots else None


def _extract_path_candidates(arg: str) -> list[str]:
    if not arg:
        return []
    cands = [arg]
    if len(arg) > 2 and arg[:2] in ("-I", "-S", "-B", "-L", "-C", "-p", "-f"):
        cands.append(arg[2:])
    if "=" in arg and arg.startswith("-"):
        _, val = arg.split("=", 1)
        if val:
            cands.append(val)
    return cands


def _resolve_qml_uri(target: str, base_dir: str) -> str | None:
    if target.startswith("file://"):
        from urllib.parse import unquote, urlparse
        parsed = urlparse(target)
        return os.path.abspath(unquote(parsed.path))
    if "://" in target:
        return None
    if os.path.isabs(target):
        return os.path.abspath(target)
    return os.path.abspath(os.path.join(base_dir, target))


def _trace_qml_file(
    qml_path: str,
    qml_text: str,
    repo_real: str,
    repo_files: dict[str, str | None],
    tree_roots: set[str],
    file_memo: dict[str, str | None],
    visited: set[str],
    dot_reasons: set[str] | None = None,
) -> None:
    """Conservatively trace static QML/JS repo dependencies from a QML file.

    Falls back to hashing the imported repo directory whenever an unaliased
    directory import or dynamic QML loader (Loader/createComponent/include) is seen.
    """
    norm_path = os.path.abspath(qml_path)
    if norm_path in visited:
        return
    visited.add(norm_path)

    base_dir = os.path.dirname(norm_path)
    rel_self = _rel_in_repo(norm_path, repo_real)
    if rel_self is not None and os.path.isfile(norm_path):
        repo_files[rel_self] = sha256_file(norm_path, file_memo)

    has_dynamic = bool(QML_DYNAMIC_RE.search(qml_text))

    # Trace explicit string imports
    import_re = QML_JS_IMPORT_RE if norm_path.endswith(".js") else QML_IMPORT_RE
    for m in import_re.finditer(qml_text):
        target = m.group(1)
        alias = m.group(2) if m.lastindex and m.lastindex >= 2 else None
        resolved = _resolve_qml_uri(target, base_dir)
        if not resolved:
            continue
        rel = _rel_in_repo(resolved, repo_real)
        if rel is None:
            continue
        full = repo_real if rel == "." else os.path.join(repo_real, rel)
        if os.path.isfile(full):
            repo_files[rel] = sha256_file(full, file_memo)
            try:
                sub_text = Path(full).read_text(encoding="utf-8", errors="replace")
            except OSError:
                sub_text = ""
            _trace_qml_file(full, sub_text, repo_real, repo_files, tree_roots, file_memo, visited, dot_reasons)
        elif os.path.isdir(full):
            qmldir_rel = "qmldir" if rel == "." else f"{rel}/qmldir"
            qmldir_full = os.path.join(full, "qmldir")
            has_qmldir = os.path.isfile(qmldir_full)
            repo_files[qmldir_rel] = sha256_file(qmldir_full, file_memo) if has_qmldir else None
            if has_dynamic or has_qmldir:
                tree_roots.add(rel)
                continue
            if alias:
                refs = set(re.findall(rf"\b{re.escape(alias)}\.([A-Z][A-Za-z0-9_]*)\b", qml_text))
                if not refs:
                    tree_roots.add(rel)
                    continue
                for type_name in sorted(refs):
                    found_any = False
                    for ext in (".qml", ".js"):
                        cand_full = os.path.join(full, type_name + ext)
                        cand_rel = f"{rel}/{type_name}{ext}" if rel != "." else f"{type_name}{ext}"
                        if os.path.isfile(cand_full):
                            found_any = True
                            repo_files[cand_rel] = sha256_file(cand_full, file_memo)
                            try:
                                sub_text = Path(cand_full).read_text(encoding="utf-8", errors="replace")
                            except OSError:
                                sub_text = ""
                            _trace_qml_file(cand_full, sub_text, repo_real, repo_files, tree_roots, file_memo, visited, dot_reasons)
                    if not found_any:
                        tree_roots.add(rel)
            else:
                # Unaliased directory import without qmldir and without dynamic loaders:
                # match every referenced UpperIdent that corresponds to a QML/JS file in that directory.
                matched = False
                for ident in sorted(set(QML_UPPER_IDENT_RE.findall(qml_text))):
                    for ext in (".qml", ".js"):
                        cand_full = os.path.join(full, ident + ext)
                        cand_rel = f"{rel}/{ident}{ext}" if rel != "." else f"{ident}{ext}"
                        if os.path.isfile(cand_full):
                            matched = True
                            repo_files[cand_rel] = sha256_file(cand_full, file_memo)
                            try:
                                sub_text = Path(cand_full).read_text(encoding="utf-8", errors="replace")
                            except OSError:
                                sub_text = ""
                            _trace_qml_file(cand_full, sub_text, repo_real, repo_files, tree_roots, file_memo, visited, dot_reasons)
                if not matched:
                    tree_roots.add(rel)

    # Inside a repo directory, trace sibling QML/JS types & quoted relative assets
    if rel_self is not None:
        parent_rel = os.path.dirname(rel_self)
        parent_full = repo_real if not parent_rel else os.path.join(repo_real, parent_rel)
        if has_dynamic:
            tree_roots.add(parent_rel or ".")
            if dot_reasons is not None and (parent_rel or ".") == ".":
                dot_reasons.add("qml_dynamic_import")
            return
        for ident in sorted(set(QML_UPPER_IDENT_RE.findall(qml_text))):
            for ext in (".qml", ".js"):
                sib_full = os.path.join(parent_full, ident + ext)
                if os.path.isfile(sib_full) and os.path.abspath(sib_full) not in visited:
                    try:
                        sub_text = Path(sib_full).read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        sub_text = ""
                    _trace_qml_file(sib_full, sub_text, repo_real, repo_files, tree_roots, file_memo, visited, dot_reasons)
        for qrel in sorted(set(QML_QUOTED_PATH_RE.findall(qml_text))):
            cand_full = os.path.abspath(os.path.join(parent_full, qrel))
            cand_rel = _rel_in_repo(cand_full, repo_real)
            if cand_rel is not None and os.path.isfile(cand_full):
                repo_files[cand_rel] = sha256_file(cand_full, file_memo)
                if cand_full.endswith((".qml", ".js")) and cand_full not in visited:
                    try:
                        sub_text = Path(cand_full).read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        sub_text = ""
                    _trace_qml_file(cand_full, sub_text, repo_real, repo_files, tree_roots, file_memo, visited, dot_reasons)


def _is_ignored_stat_path(
    abs_path: str,
    cache_prefix: str,
    extra_ignore_prefixes: tuple[str, ...] = (),
) -> bool:
    if not abs_path.startswith("/"):
        return True
    if _is_qt_qml_disk_cache_path(abs_path):
        return True
    for pref in STAT_VOLATILE_PREFIXES:
        if abs_path.startswith(pref):
            return True
    for pref in EXTERNAL_STDLIB_PREFIXES:
        if abs_path.startswith(pref):
            return True
    if abs_path == cache_prefix or abs_path.startswith(cache_prefix + "/"):
        return True
    for ep in extra_ignore_prefixes:
        if ep and (abs_path == ep or abs_path.startswith(ep + "/")):
            return True
    return False


def finalize_dependencies(
    repo_root: Path,
    raw_files: set[str],
    raw_dirs: set[str],
    raw_subprocesses: list[dict],
    cache_policy: str = "auto",
    explicit_tree_roots: list[str] | None = None,
    raw_stat_deps: dict[str, dict] | None = None,
    deptrace_trace: dict | None = None,
    extra_ignore_prefixes: tuple[str, ...] = (),
) -> dict:
    repo_real = os.path.realpath(repo_root)
    cache_prefix = os.path.realpath(cache_base_dir())
    tmp_candidates: list[str] = []
    for env_k in ("TMPDIR", "TMP", "TEMP"):
        v = os.environ.get(env_k)
        if v:
            tmp_candidates.append(os.path.realpath(v))
            tmp_candidates.append(os.path.abspath(v))
    tmp_prefixes = tuple(dict.fromkeys(tmp_candidates))
    _SYS_TMP_ROOTS = ("/", "/tmp", "/var", "/var/tmp", "/home", "/root")
    # Match POSIX/Python tempfile precedence: use TMPDIR when set; only fall back to TMP/TEMP when unset.
    # Otherwise an outer session TMP/TEMP (e.g. sandbox wrapper) swallows external probes outside job TMPDIR.
    active_tmp_var = ""
    for env_k in ("TMPDIR", "TMP", "TEMP"):
        v = os.environ.get(env_k)
        if v:
            active_tmp_var = v
            break
    ephemeral_tmp_prefixes_set: set[str] = set()
    ephemeral_tmp_exact: set[str] = set()
    if active_tmp_var:
        for tp in (os.path.realpath(active_tmp_var), os.path.abspath(active_tmp_var)):
            if tp and tp not in _SYS_TMP_ROOTS:
                ephemeral_tmp_prefixes_set.add(tp)
                parent = os.path.dirname(tp)
                if parent and parent not in _SYS_TMP_ROOTS:
                    ephemeral_tmp_exact.add(parent)
    ephemeral_tmp_prefixes = tuple(ephemeral_tmp_prefixes_set)

    # Never ignore stat/which probes inside the job's own outer PATH directories (even if under TMPDIR),
    # while NOT letting ephemeral child-only PATH dirs created inside the job's TMPDIR leak into external_stat_deps.
    active_path_dirs_set: set[str] = set()
    outer_path_str = os.environ.get("PATH") or ""
    for entry in outer_path_str.split(os.pathsep):
        if not entry:
            continue
        abs_e = os.path.abspath(entry)
        real_e = os.path.realpath(abs_e)
        if abs_e not in ("/",):
            active_path_dirs_set.add(abs_e)
        if real_e not in ("/",):
            active_path_dirs_set.add(real_e)
    active_path_dirs = tuple(active_path_dirs_set)

    stat_extra_ignores: list[str] = list(extra_ignore_prefixes)
    for env_k in ("XDG_CACHE_HOME", "MACSHELL_DEPTRACE_DIR"):
        v = os.environ.get(env_k)
        if v:
            stat_extra_ignores.append(v)
    ignore_extras = tuple(dict.fromkeys(
        p for p in (
            *(os.path.realpath(x) for x in extra_ignore_prefixes if x),
            *(os.path.abspath(x) for x in extra_ignore_prefixes if x),
        ) if p
    ))
    stat_ignore_extras = tuple(dict.fromkeys(
        p for p in (
            *(os.path.realpath(x) for x in stat_extra_ignores if x),
            *(os.path.abspath(x) for x in stat_extra_ignores if x),
        ) if p
    ))

    repo_files: dict[str, str | None] = {}
    repo_dirs: dict[str, list[str] | None] = {}
    repo_stat_deps: dict[str, dict] = {}
    external_files: dict[str, dict | None] = {}
    external_dirs: dict[str, list[str] | None] = {}
    external_stat_deps: dict[str, dict] = {}
    tree_roots: set[str] = set(explicit_tree_roots or [])
    dot_root_reasons: set[str] = set()
    if cache_policy == "tree" and not tree_roots:
        tree_roots.add(".")
        dot_root_reasons.add("cache_policy_tree")

    def _force_dot(reason: str) -> None:
        tree_roots.add(".")
        if reason:
            dot_root_reasons.add(reason)

    deptrace_used = deptrace_trace is not None
    deptrace_force_dot_reasons: list[str] = []
    deptrace_active_clean = False
    if deptrace_trace is not None:
        if deptrace_trace.get("force_dot"):
            _force_dot("deptrace_force_dot")
            deptrace_force_dot_reasons.extend(deptrace_trace.get("errors") or ["deptrace-force-dot"])
        else:
            deptrace_active_clean = True

    file_memo: dict[str, str | None] = {}
    stat_memo: dict[str, dict | None] = {}
    stat_dep_memo: dict[tuple[str, bool], dict] = {}
    dir_memo: dict[str, list[str] | None] = {}
    track_git_head = False

    def _is_pyc_missing(rel: str, full: str) -> bool:
        return (rel.endswith((".pyc", ".pyo")) or "/__pycache__/" in f"/{rel}") and not os.path.lexists(full)

    def _is_under_tmp(p: str) -> bool:
        real_p = os.path.realpath(p)
        return any(
            p == tp or p.startswith(tp + "/") or real_p == tp or real_p.startswith(tp + "/")
            for tp in tmp_prefixes if tp
        )

    def record_repo_symlinks(abs_p: str) -> None:
        for link_rel in _repo_symlinks_on_path(abs_p, repo_real):
            repo_stat_deps.setdefault(link_rel, stat_dep_sig(os.path.join(repo_real, link_rel), memo=stat_dep_memo))

    def record_any_path(p: str, track_external_always: bool = False) -> None:
        if not p:
            return
        abs_p = os.path.abspath(p)
        if any(abs_p == ep or abs_p.startswith(ep + "/") for ep in ignore_extras):
            return
        rel = _rel_in_repo(abs_p, repo_real)
        if rel is not None:
            record_repo_symlinks(abs_p)
            full = repo_real if rel == "." else os.path.join(repo_real, rel)
            if _is_pyc_missing(rel, full):
                return
            if os.path.isdir(full):
                repo_dirs[rel] = listdir_sorted(full, dir_memo)
            elif os.path.isfile(full):
                repo_files[rel] = sha256_file(full, file_memo)
            elif not os.path.lexists(full):
                repo_files[rel] = None
            return
        real_p = os.path.realpath(abs_p)
        if _is_ignored_external(real_p, tmp_prefixes, cache_prefix):
            return
        if os.path.isfile(real_p):
            if track_external_always or real_p.startswith(("/home/", "/opt/", "/usr/local/", "/var/")):
                external_files[real_p] = stat_sig(real_p, stat_memo)

    def record_listing_path(d: str, *, include_external: bool = False) -> None:
        if not d:
            return
        abs_d = os.path.abspath(d)
        if any(abs_d == ep or abs_d.startswith(ep + "/") for ep in ignore_extras):
            return
        rel = _rel_in_repo(abs_d, repo_real)
        if rel is not None:
            record_repo_symlinks(abs_d)
            full = repo_real if rel == "." else os.path.join(repo_real, rel)
            if os.path.isdir(full):
                repo_dirs[rel] = listdir_sorted(full, dir_memo)
            else:
                repo_dirs[rel] = None
            return
        if include_external:
            real_d = os.path.realpath(abs_d)
            if _is_ignored_external(real_d, tmp_prefixes, cache_prefix):
                return
            if real_d.startswith(("/home/", "/opt/", "/usr/local/", "/var/")):
                external_dirs[real_d] = listdir_sorted(real_d, dir_memo)

    def _is_under_active_path(p: str) -> bool:
        if not active_path_dirs:
            return False
        real_p = os.path.realpath(p)
        return any(
            p == pd or p.startswith(pd + "/") or real_p == pd or real_p.startswith(pd + "/")
            for pd in active_path_dirs
        )

    def _is_under_ephemeral_tmp(p: str) -> bool:
        if not ephemeral_tmp_prefixes and not ephemeral_tmp_exact:
            return False
        real_p = os.path.realpath(p)
        # Only exact-match TMPDIR's parent dir (never swallow siblings under dirname(TMPDIR))
        if p in ephemeral_tmp_exact or real_p in ephemeral_tmp_exact:
            return True
        if _is_under_active_path(p) or _is_under_active_path(real_p):
            return False
        return any(
            p == tp or p.startswith(tp + "/") or real_p == tp or real_p.startswith(tp + "/")
            for tp in ephemeral_tmp_prefixes
        )

    def record_stat_path(p: str, sig_at_call: dict | None = None, *, from_deptrace: bool = False) -> None:
        if not p:
            return
        abs_p = os.path.abspath(p)
        check_exec = bool(isinstance(sig_at_call, dict) and "exec" in sig_at_call)
        rel = _rel_in_repo(abs_p, repo_real)
        if rel is not None:
            full = repo_real if rel == "." else os.path.join(repo_real, rel)
            if _is_pyc_missing(rel, full):
                return
            record_repo_symlinks(abs_p)
            repo_stat_deps[rel] = stat_dep_sig(full, check_exec=check_exec, memo=stat_dep_memo)
            return
        real_p = os.path.realpath(abs_p)
        if _is_ignored_stat_path(abs_p, cache_prefix, stat_ignore_extras):
            return
        if _is_ignored_stat_path(real_p, cache_prefix, stat_ignore_extras):
            return
        in_active_path = _is_under_active_path(abs_p) or _is_under_active_path(real_p)
        # Ignore ephemeral per-job TMPDIR (and exact non-system parent dir) so warm check.sh hits 100%,
        # while always preserving active PATH directories (e.g. shutil.which probes).
        if _is_under_ephemeral_tmp(abs_p) or _is_under_ephemeral_tmp(real_p):
            return
        if from_deptrace:
            if not in_active_path:
                if _is_under_tmp(abs_p):
                    return
                if not real_p.startswith(("/home/", "/opt/", "/usr/local/", "/var/", "/etc/", "/usr/bin/", "/usr/sbin/", "/bin/", "/sbin/")):
                    return
            external_stat_deps[abs_p] = stat_dep_sig(abs_p, check_exec=False, memo=stat_dep_memo)
            return
        sig_now = stat_dep_sig(abs_p, check_exec=check_exec, memo=stat_dep_memo)
        # Skip ephemeral temp files created and torn down during the test run itself,
        # while always keeping persistent probes (e.g. missing which() candidates / exists() probes).
        if (
            not in_active_path
            and sig_at_call is not None
            and (abs_p.startswith("/tmp/") or _is_under_tmp(abs_p))
            and sig_at_call.get("exists")
            and not sig_now.get("exists")
        ):
            return
        if not in_active_path and _is_under_tmp(abs_p) and sig_at_call is not None and sig_now != sig_at_call:
            return
        external_stat_deps[abs_p] = sig_now

    for p in raw_files:
        record_any_path(p, track_external_always=False)

    for d in raw_dirs:
        record_listing_path(d, include_external=False)

    if raw_stat_deps:
        for p, sig_at_call in raw_stat_deps.items():
            record_stat_path(p, sig_at_call, from_deptrace=False)

    if deptrace_trace is not None:
        for p in deptrace_trace.get("reads") or ():
            record_any_path(p, track_external_always=False)
        for d in deptrace_trace.get("listings") or ():
            record_listing_path(d, include_external=True)
        for p in deptrace_trace.get("stats") or ():
            record_stat_path(p, None, from_deptrace=True)
        for exe in deptrace_trace.get("execs") or ():
            record_any_path(exe, track_external_always=True)
            if os.path.basename(exe) == "git":
                track_git_head = True

    for sp in raw_subprocesses:
        cmd = str(sp.get("cmd") or "")
        args = [str(a) for a in (sp.get("args") or [])]
        cwd = str(sp.get("cwd") or repo_real)
        env_path = sp.get("path") or os.environ.get("PATH")
        try:
            abs_cwd = os.path.realpath(cwd)
        except OSError:
            abs_cwd = repo_real

        cmd0 = cmd or (args[0] if args else "")
        eff_cmd0, eff_args, wrapper_force_dot = _unwrap_wrapper_cmd(cmd0, args)
        if wrapper_force_dot and not deptrace_active_clean:
            _force_dot("wrapper_force_dot")
        cmd_base = os.path.basename(eff_cmd0)

        # Resolve executable (both outer wrapper and effective inner executable)
        for cand_cmd in (cmd0, eff_cmd0):
            if not cand_cmd:
                continue
            if "/" in cand_cmd:
                exe_resolved = os.path.abspath(os.path.join(abs_cwd, cand_cmd))
            else:
                exe_resolved = shutil.which(cand_cmd, path=env_path)
            if not exe_resolved:
                continue
            rel_exe = _rel_in_repo(exe_resolved, repo_real)
            if rel_exe is not None:
                record_any_path(exe_resolved, track_external_always=True)
                if not deptrace_active_clean:
                    safe_dir = _is_safe_repo_script_subdir(rel_exe)
                    if safe_dir is None:
                        _force_dot("unsafe_repo_executable")
                    else:
                        tree_roots.add(safe_dir)
            else:
                real_exe = os.path.realpath(exe_resolved)
                if any(real_exe == tp or real_exe.startswith(tp + "/") for tp in tmp_prefixes) or real_exe.startswith("/tmp/"):
                    # Direct execution of a temporary harness/script can source/import arbitrary repo files.
                    if not deptrace_active_clean:
                        _force_dot("temp_harness_executable")
                else:
                    record_any_path(exe_resolved, track_external_always=True)

        # Conservative rule for script runners (bash/sh/dash/zsh/lua*/python*/node/perl/awk/ruby, including via wrappers):
        # when deptrace is NOT active, require an explicit script strictly inside a safe isolated repo subdir
        # with no inline code (-c/-e/-m) and no external/TMPDIR harness script; otherwise hash '.'.
        if _is_script_runner(cmd_base):
            force_dot, safe_dir, rel_script = _classify_script_runner_call(cmd_base, eff_args, abs_cwd, repo_real)
            if rel_script is not None:
                full_s = os.path.join(repo_real, rel_script)
                if os.path.isfile(full_s):
                    repo_files[rel_script] = sha256_file(full_s, file_memo)
            if not deptrace_active_clean:
                if force_dot:
                    _force_dot("static_script_runner")
                elif safe_dir is not None:
                    tree_roots.add(safe_dir)

        # Inspect subprocess arguments
        git_info = _parse_git_prefix(eff_args, abs_cwd) if cmd_base == "git" else None
        saw_repo_dir_arg = False
        cmake_has_explicit_dir = False
        for i, a in enumerate(eff_args):
            if cmd_base == "cmake" and a in ("-S", "-B", "--build"):
                cmake_has_explicit_dir = True
            for cand in _extract_path_candidates(a):
                if not cand or cand.startswith("-"):
                    continue
                # Avoid interpreting arbitrary short words as paths unless they exist
                joined = cand if os.path.isabs(cand) else os.path.join(abs_cwd, cand)
                if not os.path.exists(joined):
                    continue
                rel = _rel_in_repo(joined, repo_real)
                if rel is not None:
                    full = repo_real if rel == "." else os.path.join(repo_real, rel)
                    if os.path.isdir(full):
                        if not deptrace_active_clean:
                            if rel == ".":
                                _force_dot("static_repo_root_arg")
                            else:
                                tree_roots.add(rel)
                        else:
                            repo_dirs.setdefault(rel, listdir_sorted(full, dir_memo))
                        saw_repo_dir_arg = True
                    elif os.path.isfile(full):
                        repo_files[rel] = sha256_file(full, file_memo)
                        parent = os.path.dirname(rel)
                        if not deptrace_active_clean:
                            if cmd_base in QML_TOOLS and parent:
                                top = parent.split("/", 1)[0]
                                tree_roots.add(top if top in ("MacShell", "MacLock", "MacGreeter", "shared") else parent)
                                saw_repo_dir_arg = True
                            elif cmd_base in ("g++", "gcc", "clang++", "clang", "cmake"):
                                safe_dir = _is_safe_repo_script_subdir(rel)
                                if safe_dir is not None:
                                    tree_roots.add(safe_dir)
                                else:
                                    _force_dot("unsafe_compiler_subdir")
                                saw_repo_dir_arg = True
                else:
                    record_any_path(joined, track_external_always=True)

        qml_entry = sp.get("qml_entry")
        if qml_entry and cmd_base in QML_TOOLS and not deptrace_active_clean:
            qpath, qtext, proj_links = qml_entry
            _trace_qml_file(qpath, qtext, repo_real, repo_files, tree_roots, file_memo, set(), dot_root_reasons)
            for target_p in proj_links:
                rel_t = _rel_in_repo(target_p, repo_real)
                if rel_t is None:
                    continue
                full_t = repo_real if rel_t == "." else os.path.join(repo_real, rel_t)
                if os.path.isdir(full_t):
                    tree_roots.add(rel_t)
                elif os.path.isfile(full_t):
                    repo_files[rel_t] = sha256_file(full_t, file_memo)
                    if full_t.endswith((".qml", ".js")):
                        try:
                            stext = Path(full_t).read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            stext = ""
                        _trace_qml_file(full_t, stext, repo_real, repo_files, tree_roots, file_memo, set(), dot_root_reasons)
            saw_repo_dir_arg = True

        if cmd_base == "git":
            assert git_info is not None
            target = git_info["target"]
            git_subcmd = git_info["subcmd"]
            git_subcmd_idx = git_info["subcmd_idx"]
            git_force = git_info["force_reasons"]
            for r in git_force:
                _force_dot(r)
            git_paths = [target, *(git_info.get("target_paths") or [])]
            if any(_rel_in_repo(gp, repo_real) is not None for gp in git_paths):
                # Always track git HEAD (SHA + symref) in a worktree-safe way (R4-BUG-003).
                # Worktree-scanning subcommands (ls-files/status/diff/etc.) may only touch
                # .git/index without reading untracked files, so force '.' (or explicit
                # repo-relative ls-files pathspecs after '--') even under clean deptrace.
                track_git_head = True
                if not git_subcmd or git_subcmd in GIT_WORKTREE_SUBCMDS:
                    ls_roots = (
                        _git_ls_files_tree_roots(eff_args, git_subcmd_idx, target, repo_real)
                        if git_subcmd == "ls-files" and not git_force
                        else None
                    )
                    if ls_roots:
                        tree_roots.update(ls_roots)
                    else:
                        _force_dot("git_worktree_subcommand")
        elif not deptrace_active_clean and cmd_base in ("qs", "quickshell"):
            if not saw_repo_dir_arg and _rel_in_repo(abs_cwd, repo_real) is not None:
                _force_dot("qml_static_scanner")
        elif not deptrace_active_clean and cmd_base == "cmake" and not saw_repo_dir_arg and not cmake_has_explicit_dir:
            cwd_rel = _rel_in_repo(abs_cwd, repo_real)
            if cwd_rel is not None:
                if cwd_rel == ".":
                    _force_dot("cmake_implicit_cwd")
                else:
                    tree_roots.add(cwd_rel)

    norm_roots = normalize_tree_roots(tree_roots)
    tree_hashed = bool(norm_roots)
    tree_digest = compute_tree_digest(repo_root, norm_roots, file_memo) if tree_hashed else ""

    out: dict = {
        "tree_hashed": tree_hashed,
        "tree_roots": norm_roots,
        "tree_digest": tree_digest,
        "repo_files": repo_files,
        "repo_dirs": repo_dirs,
        "repo_stat_deps": repo_stat_deps,
        "external_files": external_files,
        "external_dirs": external_dirs,
        "external_stat_deps": external_stat_deps,
        "deptrace_used": deptrace_used,
    }
    if deptrace_force_dot_reasons:
        out["deptrace_force_dot_reasons"] = sorted(set(deptrace_force_dot_reasons))
    out["dot_root_reasons"] = sorted(dot_root_reasons)
    if track_git_head:
        out["git_head"] = git_head_state(repo_real)
    return out


def validate_entry(
    entry: dict,
    repo_root: Path,
    job_id: str,
    kind: str,
    cmd: list[str],
    cache_policy: str,
    file_memo: dict[str, str | None],
    stat_memo: dict[str, dict | None],
    dir_memo: dict[str, list[str] | None],
    tree_memo: dict[tuple[str, ...], str],
    tool_memo: dict[str, str],
    env_override: dict[str, str] | None = None,
    stat_dep_memo: dict[tuple[str, bool], dict] | None = None,
    git_head_memo: dict[str, dict | None] | None = None,
    env_memo: dict[tuple[str, tuple[tuple[str, str], ...]], dict[str, str]] | None = None,
    validated_memo: dict[str, dict] | None = None,
) -> bool:
    if cache_policy == "never" or nocache_enabled():
        return False
    if entry.get("version") != CACHE_VERSION:
        return False
    if entry.get("exit_code") != 0:
        return False
    if entry.get("job_id") != job_id or entry.get("kind") != kind or entry.get("cmd") != cmd:
        return False
    if entry.get("tool_fingerprint") != tool_fingerprint(kind, repo_root, file_memo, stat_memo, tool_memo):
        return False
    if entry.get("env_fingerprint") != env_fingerprint(kind, env_override, env_memo):
        return False

    vm = validated_memo if validated_memo is not None else {}
    repo_real = vm.get("__repo_real__")
    if not isinstance(repo_real, str):
        repo_real = os.path.realpath(repo_root)
        vm["__repo_real__"] = repo_real
    real_memo = vm.setdefault("__realpath__", {})

    if entry.get("tree_hashed"):
        roots = entry.get("tree_roots") or []
        if not roots:
            return False
        tree_seen = vm.setdefault("tree", {})
        tree_key = tuple(roots)
        tree_digest = entry.get("tree_digest")
        if tree_seen.get(tree_key) != tree_digest:
            if compute_tree_digest(repo_root, roots, file_memo, tree_memo, real_memo, vm) != tree_digest:
                return False
            tree_seen[tree_key] = tree_digest

    repo_files = entry.get("repo_files") or {}
    rf_seen = vm.setdefault("repo_files", {})
    for rel, expected in repo_files.items():
        if rel in rf_seen and rf_seen[rel] == expected:
            continue
        full = repo_real + "/" + rel
        if expected is None:
            if os.path.lexists(full):
                return False
        else:
            if sha256_file(full, file_memo, real_memo) != expected:
                return False
        rf_seen[rel] = expected

    repo_dirs = entry.get("repo_dirs") or {}
    rd_seen = vm.setdefault("repo_dirs", {})
    for rel, expected in repo_dirs.items():
        if rel in rd_seen and rd_seen[rel] == expected:
            continue
        full = repo_real if rel == "." else repo_real + "/" + rel
        if expected is None:
            if os.path.isdir(full):
                return False
        else:
            if listdir_sorted(full, dir_memo) != expected:
                return False
        rd_seen[rel] = expected

    external_files = entry.get("external_files") or {}
    ef_seen = vm.setdefault("external_files", {})
    for ext_path, expected in external_files.items():
        if ext_path in ef_seen and ef_seen[ext_path] == expected:
            continue
        if expected is None:
            if os.path.lexists(ext_path):
                return False
        else:
            if stat_sig(ext_path, stat_memo) != expected:
                return False
        ef_seen[ext_path] = expected

    external_dirs = entry.get("external_dirs") or {}
    ed_seen = vm.setdefault("external_dirs", {})
    for ext_dir, expected in external_dirs.items():
        if ext_dir in ed_seen and ed_seen[ext_dir] == expected:
            continue
        if expected is None:
            if os.path.isdir(ext_dir):
                return False
        else:
            if listdir_sorted(ext_dir, dir_memo) != expected:
                return False
        ed_seen[ext_dir] = expected

    sdep_memo = stat_dep_memo if stat_dep_memo is not None else {}
    missing_parents = vm.setdefault("__missing_parents__", {})
    repo_stat_deps = entry.get("repo_stat_deps") or {}
    rs_seen = vm.setdefault("repo_stat_deps", {})
    for rel, expected in repo_stat_deps.items():
        if rel in rs_seen and rs_seen[rel] == expected:
            continue
        if isinstance(expected, dict) and expected.get("exists") is False and expected.get("kind") == "missing":
            if rel == ".":
                full = repo_real
            else:
                slash = rel.rfind("/")
                if slash < 0:
                    parent_full = repo_real
                elif slash == 0:
                    parent_full = repo_real + "/"
                else:
                    parent_full = repo_real + "/" + rel[:slash]
                pstate = missing_parents.get(parent_full)
                if pstate is None:
                    try:
                        os.lstat(parent_full)
                        pstate = "present"
                    except OSError as exc:
                        pstate = "missing" if exc.errno in (errno.ENOENT, errno.ENOTDIR) else "unknown"
                    missing_parents[parent_full] = pstate
                if pstate == "missing":
                    rs_seen[rel] = expected
                    continue
                full = repo_real + "/" + rel
            try:
                os.lstat(full)
            except OSError as exc:
                if exc.errno in (errno.ENOENT, errno.ENOTDIR):
                    rs_seen[rel] = expected
                    continue
            return False
        full = repo_real if rel == "." else repo_real + "/" + rel
        check_exec = bool(isinstance(expected, dict) and "exec" in expected)
        if stat_dep_sig(full, check_exec=check_exec, memo=sdep_memo) != expected:
            return False
        rs_seen[rel] = expected

    external_stat_deps = entry.get("external_stat_deps") or {}
    es_seen = vm.setdefault("external_stat_deps", {})
    for abs_path, expected in external_stat_deps.items():
        if abs_path in es_seen and es_seen[abs_path] == expected:
            continue
        if isinstance(expected, dict) and expected.get("exists") is False and expected.get("kind") == "missing":
            slash = abs_path.rfind("/")
            parent = abs_path[:slash] if slash > 0 else "/"
            pstate = missing_parents.get(parent)
            if pstate is None:
                try:
                    os.lstat(parent)
                    pstate = "present"
                except OSError as exc:
                    pstate = "missing" if exc.errno in (errno.ENOENT, errno.ENOTDIR) else "unknown"
                missing_parents[parent] = pstate
            if pstate == "missing":
                es_seen[abs_path] = expected
                continue
            try:
                os.lstat(abs_path)
            except OSError as exc:
                if exc.errno in (errno.ENOENT, errno.ENOTDIR):
                    es_seen[abs_path] = expected
                    continue
            return False
        check_exec = bool(isinstance(expected, dict) and "exec" in expected)
        if stat_dep_sig(abs_path, check_exec=check_exec, memo=sdep_memo) != expected:
            return False
        es_seen[abs_path] = expected

    if "git_head" in entry:
        gh_seen = vm.setdefault("git_head", {})
        want_gh = entry.get("git_head")
        if gh_seen.get("") != want_gh:
            if git_head_state(repo_real, git_head_memo) != want_gh:
                return False
            gh_seen[""] = want_gh

    return True


def write_cache_entry(cache_path: Path, entry: dict) -> None:
    import tempfile

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{cache_path.name}.", suffix=".tmp", dir=cache_path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(entry, fh, sort_keys=True, separators=(",", ":"))
        os.replace(tmp_name, cache_path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _entry_snapshot_key(entry: dict) -> str:
    sig_fields = {
        k: entry.get(k)
        for k in (
            "version",
            "job_id",
            "kind",
            "cmd",
            "tool_fingerprint",
            "env_fingerprint",
            "tree_hashed",
            "tree_roots",
            "tree_digest",
            "repo_files",
            "repo_dirs",
            "repo_stat_deps",
            "external_files",
            "external_dirs",
            "external_stat_deps",
            "git_head",
        )
    }
    return hashlib.sha256(json.dumps(sig_fields, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _strip_cache_history(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if k not in ("entries", "history")}


def _log_blob_path(cache_path: Path, ref: object) -> Path | None:
    if not isinstance(ref, str) or not ref or os.path.basename(ref) != ref:
        return None
    path = cache_path.parent / "logs" / ref
    try:
        if not path.is_file():
            return None
    except OSError:
        return None
    return path


def _write_log_blob(cache_path: Path, key: str, text: str) -> str:
    import tempfile

    logs_dir = cache_path.parent / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    name = f"{cache_path.stem}.{key}.log"
    path = logs_dir / name
    data = text.encode("utf-8")
    try:
        if path.read_bytes() == data:
            return name
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(prefix=f".{name}.", suffix=".tmp", dir=logs_dir)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return name


def _externalize_log(cache_path: Path, entry: dict) -> dict:
    clean = dict(_strip_cache_history(entry))
    text = clean.pop("stdout_stderr", None)
    if text is not None:
        clean.pop("log_file", None)
        key = _entry_snapshot_key(clean)
        clean["log_file"] = _write_log_blob(cache_path, key, text)
    elif "log_file" in clean and _log_blob_path(cache_path, clean.get("log_file")) is None:
        clean.pop("log_file", None)
    return clean


def _prune_log_blobs(cache_path: Path, payload: dict) -> None:
    logs_dir = cache_path.parent / "logs"
    if not logs_dir.is_dir():
        return
    refs: set[str] = set()
    for entry in [payload] + [e for e in (payload.get("history") or []) if isinstance(e, dict)]:
        ref = entry.get("log_file")
        if isinstance(ref, str):
            refs.add(ref)
    prefix = f"{cache_path.stem}."
    try:
        blobs = list(logs_dir.iterdir())
    except OSError:
        return
    for blob in blobs:
        name = blob.name
        if not (name.startswith(prefix) and name.endswith(".log")):
            continue
        if name in refs:
            continue
        try:
            if not blob.is_dir():
                blob.unlink()
        except OSError:
            pass


def _meta_sidecar_path(cache_path: Path) -> Path:
    return cache_path.parent / "meta-v1" / f"{cache_path.stem}.bin"


def _write_meta_sidecar(cache_path: Path, payload: dict) -> None:
    import marshal
    import tempfile

    try:
        st = os.stat(cache_path)
        sig = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
        top = {k: v for k, v in payload.items() if k not in ("history", "entries")}
        blob = b"M2" + marshal.dumps((sig, top), 4)
        dst = _meta_sidecar_path(cache_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=dst.parent)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(blob)
            os.replace(tmp, dst)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError:
        pass


def _scan_log_names(logs_dir: str) -> set[str]:
    names: set[str] = set()
    try:
        with os.scandir(logs_dir) as it:
            for de in it:
                if de.is_file():
                    names.add(de.name)
    except OSError:
        pass
    return names


def _load_cache_meta_entries(
    cache_path: Path, log_names: set[str] | None = None, use_sidecar: bool = True
) -> list[dict]:
    data = None
    sidecar_only = False
    cache_str = str(cache_path)
    parent = os.path.dirname(cache_str)
    stem = os.path.basename(cache_str)
    if stem.endswith(".json"):
        stem = stem[:-5]
    if use_sidecar:
        try:
            st = os.stat(cache_str)
            sidecar = os.path.join(parent, "meta-v1", f"{stem}.bin")
            with open(sidecar, "rb") as fh:
                raw = fh.read()
            if raw[:2] == b"M2":
                import marshal
                loaded = marshal.loads(raw[2:])
                if (
                    isinstance(loaded, tuple)
                    and len(loaded) == 2
                    and loaded[0] == (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
                    and isinstance(loaded[1], dict)
                ):
                    data = loaded[1]
                    sidecar_only = True
        except Exception:
            data = None
    if data is None:
        try:
            with open(cache_str, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return []
    if not isinstance(data, dict):
        return []
    history = data.get("history")
    if isinstance(history, list) and not sidecar_only:
        raw = [data] + [e for e in history if isinstance(e, dict)]
    else:
        raw_entries = data.get("entries")
        if isinstance(raw_entries, list) and not sidecar_only:
            raw = [e for e in raw_entries if isinstance(e, dict)]
        else:
            raw = [data]
    if log_names is None:
        log_names = _scan_log_names(os.path.join(parent, "logs"))
    entries: list[dict] = []
    for e in raw:
        if "log_file" in e:
            ref = e.get("log_file")
            if not isinstance(ref, str) or not ref or os.path.basename(ref) != ref or ref not in log_names:
                continue
        entries.append(e)
    return entries


def load_cache_entries(cache_path: Path, *, load_logs: bool = True) -> list[dict]:
    """Load up to MAX_RESULT_SLOTS snapshots from a results-v1 cache file.

    Backwards-compatible with legacy `entries` lists, inline `stdout_stderr`
    blobs and single-slot JSON files. Entries whose referenced log blob is
    missing are dropped so they can never be accepted as cache hits.
    """
    try:
        with open(cache_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    history = data.get("history")
    if isinstance(history, list):
        raw = [_strip_cache_history(data)] + [
            _strip_cache_history(e) for e in history if isinstance(e, dict)
        ]
    else:
        raw_entries = data.get("entries")
        if isinstance(raw_entries, list):
            raw = [_strip_cache_history(e) for e in raw_entries if isinstance(e, dict)]
        else:
            raw = [_strip_cache_history(data)]
    entries: list[dict] = []
    for entry in raw:
        e = dict(entry)
        if "log_file" in e:
            blob = _log_blob_path(cache_path, e.get("log_file"))
            if blob is None:
                continue
            if not load_logs:
                entries.append(e)
                continue
            try:
                e["stdout_stderr"] = blob.read_text(encoding="utf-8")
            except OSError:
                continue
            e.pop("log_file", None)
            entries.append(e)
        else:
            entries.append(e)
    return entries


def load_cache_entry(cache_path: Path) -> dict | None:
    entries = load_cache_entries(cache_path)
    return entries[0] if entries else None


def write_result_entry(cache_path: Path, entry: dict, *, max_slots: int = MAX_RESULT_SLOTS) -> None:
    """Atomically store a results-v1 entry in a multi-slot LRU (up to max_slots snapshots).

    Stores the latest snapshot at the top level with older slots under `history`;
    log blobs live in the sibling `logs/` directory so preflight reads metadata only.
    """
    clean = _externalize_log(cache_path, entry)
    new_key = _entry_snapshot_key(clean)
    ver = clean.get("version")
    jid = clean.get("job_id")
    kind = clean.get("kind")
    cmd = clean.get("cmd")
    kept: list[dict] = []
    seen_keys: set[str] = {new_key}
    for old in load_cache_entries(cache_path, load_logs=False):
        old_clean = _strip_cache_history(old)
        if (
            old_clean.get("version") != ver
            or old_clean.get("job_id") != jid
            or old_clean.get("kind") != kind
            or old_clean.get("cmd") != cmd
        ):
            continue
        if "log_file" in old_clean:
            if _log_blob_path(cache_path, old_clean.get("log_file")) is None:
                continue
        elif "stdout_stderr" in old_clean:
            old_clean = _externalize_log(cache_path, old_clean)
        else:
            continue
        ok = _entry_snapshot_key(old_clean)
        if ok in seen_keys:
            continue
        seen_keys.add(ok)
        kept.append(old_clean)
        if len(kept) >= max_slots - 1:
            break
    payload = {**clean, "history": kept[:max_slots - 1]}
    write_cache_entry(cache_path, payload)
    _write_meta_sidecar(cache_path, payload)
    _prune_log_blobs(cache_path, payload)


def find_valid_entry(
    entries: list[dict],
    repo_root: Path,
    job_id: str,
    kind: str,
    cmd: list[str],
    cache_policy: str,
    file_memo: dict[str, str | None],
    stat_memo: dict[str, dict | None],
    dir_memo: dict[str, list[str] | None],
    tree_memo: dict[tuple[str, ...], str],
    tool_memo: dict[str, str],
    env_override: dict[str, str] | None = None,
    stat_dep_memo: dict[tuple[str, bool], dict] | None = None,
    git_head_memo: dict[str, dict | None] | None = None,
    env_memo: dict[tuple[str, tuple[tuple[str, str], ...]], dict[str, str]] | None = None,
    validated_memo: dict[str, dict] | None = None,
) -> dict | None:
    for entry in entries:
        if validate_entry(
            entry, repo_root, job_id, kind, cmd, cache_policy,
            file_memo, stat_memo, dir_memo, tree_memo, tool_memo,
            env_override=env_override,
            stat_dep_memo=stat_dep_memo,
            git_head_memo=git_head_memo,
            env_memo=env_memo,
            validated_memo=validated_memo,
        ):
            return entry
    return None


def parse_ran_count(kind: str, output: str) -> int | None:
    if kind == "python":
        last = None
        for m in re.finditer(r"^Ran (\d+) tests? in ", output, re.M):
            last = int(m.group(1))
        return last
    if kind == "node-batch":
        # Match even when a missing newline or stderr/stdout interleaving spliced the marker onto a prefix.
        last = None
        for m in re.finditer(r"NODE_BATCH_RAN (\d+) files[ \t]*$", output, re.M):
            last = int(m.group(1))
        return last
    if kind == "node":
        return 1
    return None


def cmd_preflight(args: argparse.Namespace) -> int:
    global _ACTIVE_STAT_CACHE
    repo_root = Path(args.repo).resolve()
    specs = json.loads(Path(args.specs).read_text(encoding="utf-8"))
    jobs_dir = Path(args.jobs_dir)
    jobs_dir.mkdir(parents=True, exist_ok=True)

    hits: list[str] = []
    misses: list[str] = []

    if nocache_enabled():
        misses = [s["job_id"] for s in specs]
        Path(args.hits_out).write_text("", encoding="utf-8")
        Path(args.misses_out).write_text("\n".join(misses) + ("\n" if misses else ""), encoding="utf-8")
        return 0

    rdir = results_cache_dir()
    rdir_str = str(rdir)
    jobs_dir_str = str(jobs_dir)
    log_real_dir = ""
    file_memo: dict[str, str | None] = {}
    stat_memo: dict[str, dict | None] = {}
    dir_memo: dict[str, list[str] | None] = {}
    tree_memo: dict[tuple[str, ...], str] = {}
    tool_memo: dict[str, str] = {}
    stat_dep_memo: dict[tuple[str, bool], dict] = {}
    git_head_memo: dict[str, dict | None] = {}
    env_memo: dict[tuple[str, tuple[tuple[str, str], ...]], dict[str, str]] = {}
    validated_memo: dict[str, dict] = {}
    logs_dir = rdir / "logs"
    log_names = _scan_log_names(str(logs_dir))

    sc = _PersistentSha256Cache(enabled=True)
    prev_sc = _ACTIVE_STAT_CACHE
    _ACTIVE_STAT_CACHE = sc
    try:
        for spec in specs:
            job_id = spec["job_id"]
            kind = spec["kind"]
            cmd = spec["cmd"]
            policy = spec.get("cache_policy", "auto")
            if policy == "never":
                misses.append(job_id)
                continue
            cpath = os.path.join(rdir_str, f"{job_cache_key(job_id, kind, cmd)}.json")
            entries = _load_cache_meta_entries(cpath, log_names)
            entry = find_valid_entry(
                entries, repo_root, job_id, kind, cmd, policy,
                file_memo, stat_memo, dir_memo, tree_memo, tool_memo,
                env_override=spec.get("env"),
                stat_dep_memo=stat_dep_memo,
                git_head_memo=git_head_memo,
                env_memo=env_memo,
                validated_memo=validated_memo,
            )
            if entry is None and entries:
                entries = _load_cache_meta_entries(cpath, log_names, use_sidecar=False)
                entry = find_valid_entry(
                    entries, repo_root, job_id, kind, cmd, policy,
                    file_memo, stat_memo, dir_memo, tree_memo, tool_memo,
                    env_override=spec.get("env"),
                    stat_dep_memo=stat_dep_memo,
                    git_head_memo=git_head_memo,
                    env_memo=env_memo,
                    validated_memo=validated_memo,
                )
            src_log = None
            if entry is not None:
                ref = entry.get("log_file")
                if ref is not None:
                    if not isinstance(ref, str) or not ref or os.path.basename(ref) != ref:
                        entry = None
                    else:
                        src_log = os.path.join(str(logs_dir), ref)
            if entry is not None:
                dst_log = os.path.join(jobs_dir_str, f"{job_id}.log")
                linked = False
                if src_log is not None:
                    if not log_real_dir:
                        log_real_dir = os.path.realpath(str(logs_dir))
                    try:
                        if os.path.lexists(dst_log):
                            os.unlink(dst_log)
                        os.symlink(os.path.join(log_real_dir, os.path.basename(src_log)), dst_log)
                        linked = True
                    except OSError:
                        linked = False
                    if not linked:
                        try:
                            if os.path.lexists(dst_log):
                                os.unlink(dst_log)
                            shutil.copyfile(src_log, dst_log)
                            linked = True
                        except OSError:
                            linked = False
                    if not linked:
                        misses.append(job_id)
                        continue
                if not linked:
                    with open(dst_log, "w", encoding="utf-8") as fh:
                        fh.write(entry.get("stdout_stderr", ""))
                with open(os.path.join(jobs_dir_str, f"{job_id}.rc"), "w", encoding="utf-8") as fh:
                    fh.write("0\n")
                hits.append(job_id)
                if getattr(args, "explain_dot_roots", False) and (entry.get("tree_roots") or []) == ["."]:
                    reasons = list(entry.get("dot_root_reasons") or [])
                    if not reasons and entry.get("deptrace_force_dot_reasons"):
                        reasons = ["deptrace_force_dot"]
                    if not reasons:
                        reasons = ["unknown"]
                    print(f"dot-root {job_id}: {', '.join(sorted(reasons))}")
            else:
                misses.append(job_id)
    finally:
        sc.save()
        _ACTIVE_STAT_CACHE = prev_sc

    Path(args.hits_out).write_text("\n".join(hits) + ("\n" if hits else ""), encoding="utf-8")
    Path(args.misses_out).write_text("\n".join(misses) + ("\n" if misses else ""), encoding="utf-8")
    return 0


def cmd_plan_splits(args: argparse.Namespace) -> int:
    return _plan_splits_run(
        args.args_dir, args.cache_dir, args.nocache == "1", args.planner_src, args.mods,
    )


def cmd_prepare(args: argparse.Namespace) -> int:
    import contextlib
    import io
    args_dir = args.args_dir
    os.makedirs(args_dir, exist_ok=True)
    job_lines: list[str] = []
    node_tests = sorted(args.node_tests or [])
    force_solo = {
        "test_hillclimb_wave5_desktop.mjs",
        "test_desktop_layout_equiv.mjs",
        "test_hillclimb_wave16_eco_writing.mjs",
        "test_ai6_wave8_qml_clients.mjs",
        "test_delusional_shared_sync.mjs",
        "test_perf_budgets_465.mjs",
        "test_macos_parity.mjs",
        "test_capture_safety.mjs",
    }
    solo_re = re.compile(r"\b(?:process\.exit|globalThis\b|worker_threads)\b|[\"']node:test[\"']")
    classify_cache = None
    classify_path = ""
    classify_entries: dict = {}
    if args.cache_dir and args.nocache != "1":
        classify_path = os.path.join(args.cache_dir, "node-classify-v1.json")
        try:
            with open(classify_path, encoding="utf-8") as fh:
                cached_cls = json.load(fh)
            if isinstance(cached_cls, dict) and cached_cls.get("re") == solo_re.pattern and isinstance(cached_cls.get("files"), dict):
                classify_entries = cached_cls["files"]
                classify_cache = cached_cls
        except (OSError, ValueError):
            classify_entries = {}
    now_ns = time.time_ns()
    racy_ns = STAT_CACHE_RACY_WINDOW_NS
    solo: list[str] = []
    small: list[tuple[str, bool, bool, bool]] = []
    dirty_cls = False
    for f in node_tests:
        bn = os.path.basename(f)
        if bn in force_solo:
            solo.append(f)
            continue
        try:
            st = os.stat(f)
        except OSError:
            solo.append(f)
            continue
        sig = [st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns]
        rec = classify_entries.get(f)
        flags = None
        if isinstance(rec, list) and len(rec) == 5 and rec[:4] == sig:
            if now_ns - st.st_mtime_ns >= racy_ns:
                flags = rec[4]
        if not isinstance(flags, list) or len(flags) != 4 or not all(isinstance(x, bool) for x in flags):
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    src = fh.read()
            except OSError:
                solo.append(f)
                continue
            try:
                st_after = os.stat(f)
            except OSError:
                solo.append(f)
                continue
            if (st_after.st_mtime_ns, st_after.st_size, st_after.st_ino, st_after.st_ctime_ns) != tuple(sig):
                solo.append(f)
                continue
            flags = [bool(solo_re.search(src)), "MacBar" in src, "shell.qml" in src, "brightness.sh" in src]
            if now_ns - st.st_mtime_ns >= racy_ns:
                classify_entries[f] = [*sig, flags]
                dirty_cls = True
        if flags[0]:
            solo.append(f)
        else:
            small.append((f, flags[1], flags[2], flags[3]))
    if classify_path and dirty_cls:
        try:
            if classify_cache is None:
                classify_cache = {"re": solo_re.pattern, "files": classify_entries}
            else:
                classify_cache["files"] = classify_entries
            classify_cache["re"] = solo_re.pattern
            write_cache_entry(Path(classify_path), classify_cache)
        except OSError:
            pass
    for f in solo:
        job_lines.append("node-" + os.path.basename(f))
    if small:
        nb = 8 if len(small) >= 12 else 1
        buckets: list[list[str]] = [[] for _ in range(nb)]
        for f, has_bar, has_shell, has_brightness in small:
            bn = os.path.basename(f)
            h = int.from_bytes(hashlib.sha256(bn.encode("utf-8")).digest()[:4], "big")
            if nb == 8:
                if has_bar:
                    bidx = h % 4
                elif has_shell or has_brightness:
                    bidx = 4
                else:
                    bidx = 5 + (h % 3)
            else:
                bidx = h % nb
            buckets[bidx].append(f)
        for idx, chunk in enumerate(buckets, 1):
            if not chunk:
                continue
            chunk.sort()
            name = f"nodeb-{idx}"
            with open(os.path.join(args_dir, name), "w", encoding="utf-8") as fh:
                fh.write("\n".join(chunk) + "\n")
            job_lines.append(name)
    split_mods = (args.split_mods or "").split()
    split_set = set(split_mods)
    for m in args.py_mods or []:
        base = os.path.basename(m)
        mod = base[:-3] if base.endswith(".py") else base
        if mod in split_set:
            continue
        job_lines.append("py-" + base)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = _plan_splits_run(
            args_dir, args.cache_dir, args.nocache == "1", args.planner_src, split_mods,
        )
    if rc != 0:
        return rc
    job_lines.extend(line.strip() for line in buf.getvalue().splitlines() if line.strip())
    job_lines.sort()
    Path(args.joblist_out).write_text(
        "\n".join(job_lines) + ("\n" if job_lines else ""), encoding="utf-8"
    )

    never = {x.strip() for x in (args.never or "").splitlines() if x.strip()}
    tree = {x.strip() for x in (args.tree or "").splitlines() if x.strip()}
    scoped = [x.strip() for x in (args.scoped_tree or "").splitlines() if x.strip()]
    for item in scoped:
        if "=" in item:
            tree.add(item.split("=", 1)[0])
    tree_prefixes = tuple(x.strip() for x in (args.tree_prefixes or "").splitlines() if x.strip())
    cur_pyp = os.environ.get("PYTHONPATH", "")
    tests_pyp = f"tests:{cur_pyp}" if cur_pyp else "tests"
    specs: list[dict] = []
    for name in job_lines:
        if name in never:
            policy = "never"
        elif name in tree or name.startswith(tree_prefixes):
            policy = "tree"
        else:
            policy = "auto"
        env = None
        if name.startswith("node-"):
            kind = "node"
            cmd = ["node", "--", f"tests/{name[5:]}"]
        elif name.startswith("nodeb-"):
            kind = "node-batch"
            with open(os.path.join(args_dir, name), encoding="utf-8") as fh:
                files = [x.strip() for x in fh if x.strip()]
            cmd = ["node", "tests/run-all.mjs", "--", *files]
        elif name.startswith("py-"):
            kind = "python"
            cmd = ["unittest", "discover", "-s", "tests", "-p", name[3:], "-v"]
        elif name.startswith("pym-"):
            kind = "python"
            cmd = ["unittest", "-v", name[4:]]
            env = {"PYTHONPATH": tests_pyp}
        elif name.startswith("pyb-"):
            kind = "python"
            with open(os.path.join(args_dir, name), encoding="utf-8") as fh:
                ids = [x.strip() for x in fh if x.strip()]
            cmd = ["unittest", "-v", *ids]
            env = {"PYTHONPATH": tests_pyp}
        else:
            continue
        spec: dict = {"job_id": name, "kind": kind, "cmd": cmd, "cache_policy": policy}
        if env is not None:
            spec["env"] = env
        specs.append(spec)
    Path(args.specs_out).write_text(json.dumps(specs), encoding="utf-8")
    if args.nocache == "1":
        misses = [s["job_id"] for s in specs]
        Path(args.hits_out).write_text("", encoding="utf-8")
        Path(args.misses_out).write_text(
            "\n".join(misses) + ("\n" if misses else ""), encoding="utf-8"
        )
        return 0
    class _PreArgs:
        pass

    pre = _PreArgs()
    pre.repo = args.repo
    pre.specs = args.specs_out
    pre.jobs_dir = args.jobs_dir
    pre.hits_out = args.hits_out
    pre.misses_out = args.misses_out
    pre.explain_dot_roots = False
    return cmd_preflight(pre)


def cmd_run_py(args: argparse.Namespace) -> int:
    import functools
    import runpy
    import tempfile
    import threading

    global _ACTIVE_STAT_CACHE
    repo_root = Path(args.repo).resolve()
    unittest_args = list(args.cmd)
    if unittest_args and unittest_args[0] == "--":
        unittest_args = unittest_args[1:]
    job_id = args.job_id
    policy = args.cache_policy
    tree_roots = [r for r in (args.tree_roots or "").split(",") if r]
    cmd = ["unittest", *unittest_args]
    cpath = results_cache_dir() / f"{job_cache_key(job_id, 'python', cmd)}.json"

    if not args.skip_lookup and not nocache_enabled() and policy != "never":
        entries = load_cache_entries(cpath)
        if entries:
            sc_lookup = _PersistentSha256Cache(enabled=True)
            prev_sc = _ACTIVE_STAT_CACHE
            _ACTIVE_STAT_CACHE = sc_lookup
            try:
                hit_entry = find_valid_entry(
                    entries, repo_root, job_id, "python", cmd, policy, {}, {}, {}, {}, {},
                )
            finally:
                sc_lookup.save()
                _ACTIVE_STAT_CACHE = prev_sc
            if hit_entry is not None:
                sys.stdout.write(hit_entry.get("stdout_stderr", ""))
                sys.stdout.flush()
                if args.hit_marker:
                    Path(args.hit_marker).write_text("1\n", encoding="utf-8")
                return 0

    if nocache_enabled() or policy == "never":
        # Direct execution without audit/cache overhead
        sys.argv = ["unittest", *unittest_args]
        scripts_dir = str(SELF_PATH.parent)
        sys.path = [p for p in sys.path if os.path.realpath(p or ".") != os.path.realpath(scripts_dir)]
        if "" not in sys.path:
            sys.path.insert(0, "")
        try:
            runpy.run_module("unittest", run_name="__main__")
            return 0
        except SystemExit as exc:
            if exc.code is None:
                return 0
            return exc.code if isinstance(exc.code, int) else 1

    raw_files: set[str] = set()
    raw_dirs: set[str] = set()
    raw_stat_deps: dict[str, dict] = {}
    deferred_stat: dict[str, bool] = {}
    raw_subprocesses: list[dict] = []
    recording = True
    _tl = threading.local()

    # Capture unwrapped originals before installing in-process S-dependency hooks (R4-BUG-002)
    orig_stat = os.stat
    orig_lstat = os.lstat
    orig_exists = os.path.exists
    orig_isfile = os.path.isfile
    orig_isdir = os.path.isdir
    orig_lexists = os.path.lexists
    orig_islink = os.path.islink
    orig_readlink = os.readlink
    orig_which = shutil.which

    def _path_str(val: object) -> str | None:
        if val is None or isinstance(val, int):
            return None
        if isinstance(val, bytes):
            try:
                return os.fsdecode(val)
            except Exception:
                return None
        try:
            return os.fspath(val)  # type: ignore[arg-type]
        except TypeError:
            return None

    def _record_stat(path_val: object, *, check_exec: bool = False) -> None:
        if not recording or getattr(_tl, "busy", False):
            return
        p = _path_str(path_val)
        if not p:
            return
        _tl.busy = True
        try:
            abs_p = os.path.abspath(p)
            if not abs_p.startswith(("/tmp/", "/var/tmp/", "/dev/shm/")):
                prev = raw_stat_deps.get(abs_p)
                deferred_stat[abs_p] = bool(
                    check_exec or deferred_stat.get(abs_p, False)
                    or (isinstance(prev, dict) and "exec" in prev)
                )
                return
            sig = stat_dep_sig(
                abs_p, check_exec=check_exec, orig_lstat=orig_lstat, orig_stat=orig_stat,
            )
            prev = raw_stat_deps.get(abs_p)
            # Preserve 'exec' tracking if this path was also probed by shutil.which
            if prev is not None and "exec" in prev and "exec" not in sig and sig.get("exists"):
                sig["exec"] = bool(os.access(abs_p, os.X_OK))
            raw_stat_deps[abs_p] = sig
        except BaseException:
            pass
        finally:
            _tl.busy = False

    def _which_candidates(cmd_s: str, path_arg: str | None) -> list[str]:
        if os.path.dirname(cmd_s):
            return [os.path.abspath(cmd_s)]
        if path_arg is None:
            path_arg = os.environ.get("PATH")
            if path_arg is None:
                path_arg = os.defpath
        if not path_arg:
            return []
        out: list[str] = []
        for entry in path_arg.split(os.pathsep):
            d = entry if entry else os.curdir
            out.append(os.path.abspath(os.path.join(d, cmd_s)))
        return out

    @functools.wraps(orig_stat)
    def wrapped_stat(path, *, dir_fd=None, follow_symlinks=True):
        if dir_fd is None or (_path_str(path) or "").startswith("/"):
            _record_stat(path)
        return orig_stat(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)

    @functools.wraps(orig_lstat)
    def wrapped_lstat(path, *, dir_fd=None):
        if dir_fd is None or (_path_str(path) or "").startswith("/"):
            _record_stat(path)
        return orig_lstat(path, dir_fd=dir_fd)

    @functools.wraps(orig_exists)
    def wrapped_exists(path):
        _record_stat(path)
        return orig_exists(path)

    @functools.wraps(orig_isfile)
    def wrapped_isfile(path):
        _record_stat(path)
        return orig_isfile(path)

    @functools.wraps(orig_isdir)
    def wrapped_isdir(path):
        _record_stat(path)
        return orig_isdir(path)

    @functools.wraps(orig_lexists)
    def wrapped_lexists(path):
        _record_stat(path)
        return orig_lexists(path)

    # procfs/sysfs/dev links are dropped at finalize anyway; skipping them early keeps hot
    # /proc/<pid>/fd readlink loops at native speed.
    @functools.wraps(orig_islink)
    def wrapped_islink(path):
        if not (_path_str(path) or "").startswith(STAT_VOLATILE_PREFIXES):
            _record_stat(path)
        return orig_islink(path)

    @functools.wraps(orig_readlink)
    def wrapped_readlink(path, *, dir_fd=None):
        p = _path_str(path) or ""
        if (dir_fd is None or p.startswith("/")) and not p.startswith(STAT_VOLATILE_PREFIXES):
            _record_stat(path)
        return orig_readlink(path, dir_fd=dir_fd)

    @functools.wraps(orig_which)
    def wrapped_which(cmd_name, mode=os.F_OK | os.X_OK, path=None):
        if not recording or getattr(_tl, "busy", False):
            return orig_which(cmd_name, mode=mode, path=path)
        _tl.busy = True
        try:
            res = orig_which(cmd_name, mode=mode, path=path)
            cmd_s = _path_str(cmd_name)
            path_s = _path_str(path) if path is not None else None
            if cmd_s:
                cands = _which_candidates(cmd_s, path_s)
                check_exec = bool(mode & os.X_OK)
                res_abs = os.path.abspath(res) if res else None
                for cand in cands:
                    sig = stat_dep_sig(
                        cand, check_exec=check_exec, orig_lstat=orig_lstat, orig_stat=orig_stat,
                    )
                    raw_stat_deps[cand] = sig
                    if res_abs is not None and os.path.normpath(cand) == os.path.normpath(res_abs):
                        break
            return res
        finally:
            _tl.busy = False

    def audit_hook(event: str, ev_args: tuple) -> None:
        nonlocal recording
        if not recording or getattr(_tl, "busy", False):
            return
        try:
            if event == "open":
                p = _path_str(ev_args[0])
                if p:
                    raw_files.add(os.path.abspath(p))
            elif event in ("os.listdir", "os.scandir"):
                p = _path_str(ev_args[0]) if ev_args else "."
                raw_dirs.add(os.path.abspath(p or "."))
            elif event == "glob.glob":
                p = _path_str(ev_args[0]) if ev_args else None
                if p:
                    base = os.path.dirname(p) or "."
                    raw_dirs.add(os.path.abspath(base))
            elif event == "subprocess.Popen":
                exe_val, argv_val, cwd_val, env_val = ev_args
                exe_s = _path_str(exe_val) or ""
                if isinstance(argv_val, (list, tuple)):
                    arg_list = [(_path_str(x) or str(x)) for x in argv_val]
                elif isinstance(argv_val, (str, bytes)):
                    arg_list = [_path_str(argv_val) or ""]
                else:
                    arg_list = []
                cwd_s = _path_str(cwd_val) or os.getcwd()
                env_path = None
                if isinstance(env_val, dict):
                    env_path = env_val.get("PATH") or env_val.get(b"PATH")
                    if isinstance(env_path, bytes):
                        env_path = os.fsdecode(env_path)
                sp_cmd = exe_s or (arg_list[0] if arg_list else "")
                sp_args = arg_list[1:] if arg_list and (not exe_s or arg_list[0] == exe_s) else arg_list
                qml_entry = None
                if os.path.basename(sp_cmd) in QML_TOOLS:
                    for idx_a, a in enumerate(sp_args):
                        qp = None
                        proj_links: list[str] = []
                        if a.endswith(".qml"):
                            cand = a if os.path.isabs(a) else os.path.join(cwd_s, a)
                            if orig_isfile(cand):
                                qp = cand
                        elif idx_a > 0 and sp_args[idx_a - 1] in ("-p", "--path"):
                            cand = a if os.path.isabs(a) else os.path.join(cwd_s, a)
                            if orig_isdir(cand) and orig_isfile(os.path.join(cand, "shell.qml")):
                                qp = os.path.join(cand, "shell.qml")
                                recording = False
                                try:
                                    for ent in os.listdir(cand):
                                        ep = os.path.join(cand, ent)
                                        if os.path.islink(ep):
                                            proj_links.append(os.path.realpath(ep))
                                except OSError:
                                    pass
                                finally:
                                    recording = True
                        if qp:
                            recording = False
                            try:
                                qml_entry = (qp, Path(qp).read_text(encoding="utf-8", errors="replace"), proj_links)
                            except OSError:
                                pass
                            finally:
                                recording = True
                            break
                raw_subprocesses.append({
                    "cmd": sp_cmd,
                    "args": sp_args,
                    "cwd": cwd_s,
                    "path": env_path,
                    "qml_entry": qml_entry,
                })
            elif event == "os.exec":
                exe_s = _path_str(ev_args[0]) or ""
                arg_list = [(_path_str(x) or str(x)) for x in (ev_args[1] or [])]
                raw_subprocesses.append({
                    "cmd": exe_s,
                    "args": arg_list[1:] if arg_list else [],
                    "cwd": os.getcwd(),
                    "path": None,
                })
            elif event == "os.posix_spawn":
                exe_s = _path_str(ev_args[0]) or ""
                arg_list = [(_path_str(x) or str(x)) for x in (ev_args[1] or [])]
                raw_subprocesses.append({
                    "cmd": exe_s,
                    "args": arg_list[1:] if arg_list else [],
                    "cwd": os.getcwd(),
                    "path": None,
                })
            elif event == "os.system":
                cmd_s = _path_str(ev_args[0]) or ""
                raw_subprocesses.append({
                    "cmd": "sh",
                    "args": ["-c", cmd_s],
                    "cwd": os.getcwd(),
                    "path": None,
                })
            elif event == "ctypes.dlopen":
                p = _path_str(ev_args[0])
                if p:
                    raw_files.add(os.path.abspath(p))
        except BaseException:
            # Audit hook must never disrupt test execution
            pass

    # Optional R4-Wave 2 LD_PRELOAD dependency shim hook
    deptrace_lib = os.environ.get("MACSHELL_DEPTRACE_LIB", "")
    deptrace_dir: str | None = None
    prev_ld_preload = os.environ.get("LD_PRELOAD")
    prev_deptrace_dir = os.environ.get("MACSHELL_DEPTRACE_DIR")
    prev_mirror_nested = os.environ.get("MACSHELL_DEPTRACE_MIRROR_NESTED")
    orig_popen = subprocess.Popen
    nested_deptrace_seen = False
    # Opt-in nested mirror mode: enable automatically for top-level run-py (when not already
    # inside an outer tracer) or when explicitly opted in via MACSHELL_DEPTRACE_MIRROR_NESTED=1.
    # Direct invocations inside an outer tracer without the opt-in keep fail-closed E nested-deptrace.
    mirror_nested_active = (
        prev_mirror_nested == "1"
        or (not prev_deptrace_dir and prev_mirror_nested != "0")
    )
    if deptrace_lib and orig_isfile(deptrace_lib):
        deptrace_dir = tempfile.mkdtemp(prefix="macshell-deptrace-")
        os.environ["LD_PRELOAD"] = _append_ld_preload(prev_ld_preload, deptrace_lib)
        os.environ["MACSHELL_DEPTRACE_DIR"] = deptrace_dir
        if mirror_nested_active:
            os.environ["MACSHELL_DEPTRACE_MIRROR_NESTED"] = "1"

        def _prepare_child_env(env_arg):
            nonlocal nested_deptrace_seen
            if _is_nested_dt_env(env_arg, deptrace_dir):
                nested_env = _inject_deptrace_env(
                    env_arg,
                    deptrace_lib,
                    deptrace_dir,
                    preserve_nested_dir=True,
                )
                if not mirror_nested_active:
                    nested_deptrace_seen = True
                    return nested_env
                merged_env, overflow = _append_deptrace_mirror_dir(nested_env, deptrace_dir)
                if overflow:
                    nested_deptrace_seen = True
                return merged_env
            return _inject_deptrace_env(
                env_arg,
                deptrace_lib,
                deptrace_dir,
                preserve_nested_dir=True,
                mirror_nested=mirror_nested_active,
            )

        class _DeptracePopen(orig_popen):  # type: ignore[misc,valid-type]
            def __init__(self, popen_args, *pargs, **kwargs):
                if len(pargs) > 9 and pargs[9] is not None:
                    pargs_list = list(pargs)
                    pargs_list[9] = _prepare_child_env(pargs_list[9])
                    pargs = tuple(pargs_list)
                else:
                    env_arg = kwargs.get("env")
                    if env_arg is not None:
                        kwargs["env"] = _prepare_child_env(env_arg)
                    else:
                        cur_ld = os.environ.get("LD_PRELOAD", "")
                        cur_dt = os.environ.get("MACSHELL_DEPTRACE_DIR")
                        cur_mn = os.environ.get("MACSHELL_DEPTRACE_MIRROR_NESTED")
                        real_lib = os.path.realpath(deptrace_lib)
                        has_lib = any(
                            os.path.realpath(p) == real_lib for p in cur_ld.split(":") if p
                        )
                        if not has_lib or cur_dt != deptrace_dir or (mirror_nested_active and cur_mn != "1"):
                            kwargs["env"] = _prepare_child_env(os.environ)
                super().__init__(popen_args, *pargs, **kwargs)
    else:
        _DeptracePopen = None

    # Capture combined stdout+stderr at fd level so both Python and child outputs are cached verbatim.
    cap_fd, cap_path = tempfile.mkstemp(prefix="macshell-pycap-", suffix=".log")
    saved_stdout = os.dup(1)
    saved_stderr = os.dup(2)
    rc = 1
    try:
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(cap_fd, 1)
        os.dup2(cap_fd, 2)
        os.close(cap_fd)
        cap_fd = -1

        scripts_dir = os.path.realpath(SELF_PATH.parent)
        sys.path = [p for p in sys.path if os.path.realpath(p or ".") != scripts_dir]
        if "" not in sys.path:
            sys.path.insert(0, "")
        sys.argv = ["unittest", *unittest_args]
        sys.addaudithook(audit_hook)

        # Install in-process S-dependency wrappers (R4-BUG-002) and Popen deptrace env injector
        os.stat = wrapped_stat
        os.lstat = wrapped_lstat
        os.path.exists = wrapped_exists
        os.path.isfile = wrapped_isfile
        os.path.isdir = wrapped_isdir
        os.path.lexists = wrapped_lexists
        os.path.islink = wrapped_islink
        os.readlink = wrapped_readlink
        shutil.which = wrapped_which
        if _DeptracePopen is not None:
            subprocess.Popen = _DeptracePopen

        try:
            runpy.run_module("unittest", run_name="__main__")
            rc = 0
        except SystemExit as exc:
            if exc.code is None:
                rc = 0
            else:
                rc = exc.code if isinstance(exc.code, int) else 1
        except BaseException:
            import traceback
            traceback.print_exc()
            rc = 1
        finally:
            recording = False
            # Restore unwrapped originals before finalizing
            os.stat = orig_stat
            os.lstat = orig_lstat
            os.path.exists = orig_exists
            os.path.isfile = orig_isfile
            os.path.isdir = orig_isdir
            os.path.lexists = orig_lexists
            os.path.islink = orig_islink
            os.readlink = orig_readlink
            shutil.which = orig_which
            subprocess.Popen = orig_popen
            sys.stdout.flush()
            sys.stderr.flush()
            os.dup2(saved_stdout, 1)
            os.dup2(saved_stderr, 2)
    finally:
        recording = False
        os.stat = orig_stat
        os.lstat = orig_lstat
        os.path.exists = orig_exists
        os.path.isfile = orig_isfile
        os.path.isdir = orig_isdir
        os.path.lexists = orig_lexists
        os.path.islink = orig_islink
        os.readlink = orig_readlink
        shutil.which = orig_which
        subprocess.Popen = orig_popen
        if deptrace_dir is not None:
            if prev_ld_preload is None:
                os.environ.pop("LD_PRELOAD", None)
            else:
                os.environ["LD_PRELOAD"] = prev_ld_preload
            if prev_deptrace_dir is None:
                os.environ.pop("MACSHELL_DEPTRACE_DIR", None)
            else:
                os.environ["MACSHELL_DEPTRACE_DIR"] = prev_deptrace_dir
            if prev_mirror_nested is None:
                os.environ.pop("MACSHELL_DEPTRACE_MIRROR_NESTED", None)
            else:
                os.environ["MACSHELL_DEPTRACE_MIRROR_NESTED"] = prev_mirror_nested
        if cap_fd >= 0:
            os.close(cap_fd)
        os.close(saved_stdout)
        os.close(saved_stderr)

    try:
        output_bytes = Path(cap_path).read_bytes()
    finally:
        try:
            os.unlink(cap_path)
        except OSError:
            pass

    output_text = output_bytes.decode("utf-8", "replace")
    sys.stdout.buffer.write(output_bytes)
    sys.stdout.buffer.flush()

    try:
        if rc == 0:
            # Belt-and-suspenders: also record every imported module file under repo_root
            for mod in list(sys.modules.values()):
                mf = getattr(mod, "__file__", None)
                if isinstance(mf, str) and mf:
                    raw_files.add(os.path.abspath(mf))
            deptrace_trace = None
            extra_ignores: tuple[str, ...] = (cap_path,)
            if deptrace_dir is not None:
                extra_ignores = (cap_path, deptrace_dir)
                # Only require shim logs when child subprocesses were actually spawned.
                deptrace_trace = parse_deptrace_logs(
                    deptrace_dir, require_logs=bool(raw_subprocesses) and not nested_deptrace_seen,
                )
                if nested_deptrace_seen:
                    deptrace_trace["force_dot"] = True
                    if "nested-deptrace" not in deptrace_trace["errors"]:
                        deptrace_trace["errors"].append("nested-deptrace")
            for stat_p, want_exec in deferred_stat.items():
                raw_stat_deps[stat_p] = stat_dep_sig(
                    stat_p, check_exec=want_exec, orig_lstat=orig_lstat, orig_stat=orig_stat,
                )
            sc = _PersistentSha256Cache(enabled=True)
            prev_sc = _ACTIVE_STAT_CACHE
            _ACTIVE_STAT_CACHE = sc
            try:
                deps = finalize_dependencies(
                    repo_root, raw_files, raw_dirs, raw_subprocesses,
                    cache_policy=policy, explicit_tree_roots=tree_roots,
                    raw_stat_deps=raw_stat_deps,
                    deptrace_trace=deptrace_trace,
                    extra_ignore_prefixes=extra_ignores,
                )
                entry = {
                    "version": CACHE_VERSION,
                    "job_id": job_id,
                    "kind": "python",
                    "cmd": cmd,
                    "tool_fingerprint": tool_fingerprint("python", repo_root),
                    "env_fingerprint": env_fingerprint("python"),
                    "stdout_stderr": output_text,
                    "ran_count": parse_ran_count("python", output_text),
                    "exit_code": 0,
                    **deps,
                }
                write_result_entry(cpath, entry)
            finally:
                sc.save()
                _ACTIVE_STAT_CACHE = prev_sc
    finally:
        if deptrace_dir is not None:
            shutil.rmtree(deptrace_dir, ignore_errors=True)

    return rc


def cmd_run_node(args: argparse.Namespace) -> int:
    import tempfile

    global _ACTIVE_STAT_CACHE
    repo_root = Path(args.repo).resolve()
    node_args = list(args.cmd)
    if node_args and node_args[0] == "--":
        node_args = node_args[1:]
    job_id = args.job_id
    kind = args.kind
    policy = args.cache_policy
    tree_roots = [r for r in (args.tree_roots or "").split(",") if r]
    cmd = ["node", *node_args]
    cpath = results_cache_dir() / f"{job_cache_key(job_id, kind, cmd)}.json"

    if not args.skip_lookup and not nocache_enabled() and policy != "never":
        entries = load_cache_entries(cpath)
        if entries:
            sc_lookup = _PersistentSha256Cache(enabled=True)
            prev_sc = _ACTIVE_STAT_CACHE
            _ACTIVE_STAT_CACHE = sc_lookup
            try:
                hit_entry = find_valid_entry(
                    entries, repo_root, job_id, kind, cmd, policy, {}, {}, {}, {}, {},
                )
            finally:
                sc_lookup.save()
                _ACTIVE_STAT_CACHE = prev_sc
            if hit_entry is not None:
                sys.stdout.write(hit_entry.get("stdout_stderr", ""))
                sys.stdout.flush()
                if args.hit_marker:
                    Path(args.hit_marker).write_text("1\n", encoding="utf-8")
                return 0

    if nocache_enabled() or policy == "never":
        r = subprocess.run(["node", *node_args], timeout=args.timeout)
        return r.returncode

    runner_path = str(repo_root / "tests" / "run-all.mjs")
    dep_fd, dep_path = tempfile.mkstemp(prefix="macshell-nodedep-", suffix=".json")
    os.close(dep_fd)
    env = dict(os.environ)
    env["MACSHELL_NODE_DEP_OUT"] = dep_path
    env["MACSHELL_REPO_ROOT"] = str(repo_root)

    deptrace_lib = os.environ.get("MACSHELL_DEPTRACE_LIB", "")
    deptrace_dir: str | None = None
    if deptrace_lib and os.path.isfile(deptrace_lib):
        deptrace_dir = tempfile.mkdtemp(prefix="macshell-deptrace-")
        env["LD_PRELOAD"] = _append_ld_preload(env.get("LD_PRELOAD"), deptrace_lib)
        env["MACSHELL_DEPTRACE_DIR"] = deptrace_dir
        if not os.environ.get("MACSHELL_DEPTRACE_DIR") and env.get("MACSHELL_DEPTRACE_MIRROR_NESTED") != "0":
            env["MACSHELL_DEPTRACE_MIRROR_NESTED"] = "1"

    is_batch_cli = bool(node_args) and os.path.realpath(node_args[0]) == os.path.realpath(runner_path)
    if is_batch_cli:
        exec_cmd = ["node", *node_args]
    else:
        exec_cmd = ["node", "--import", runner_path, *node_args]

    try:
        r = subprocess.run(
            exec_cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=args.timeout,
        )
        out_bytes = r.stdout or b""
        sys.stdout.buffer.write(out_bytes)
        sys.stdout.buffer.flush()
        rc = r.returncode

        if rc == 0:
            raw_files: set[str] = {os.path.abspath(runner_path)}
            raw_dirs: set[str] = set()
            raw_subprocesses: list[dict] = []
            for a in node_args:
                if a != "--" and not a.startswith("-") and os.path.isfile(a):
                    raw_files.add(os.path.abspath(a))
            dep_loaded = False
            try:
                dep_data = json.loads(Path(dep_path).read_text(encoding="utf-8"))
                if isinstance(dep_data, dict):
                    raw_files.update(dep_data.get("files") or [])
                    raw_dirs.update(dep_data.get("dirs") or [])
                    raw_subprocesses.extend(dep_data.get("subprocesses") or [])
                    dep_loaded = True
            except (OSError, ValueError):
                dep_loaded = False

            # If dependency capture file was not written (e.g. abrupt signal), do not cache blindly!
            if dep_loaded:
                deptrace_trace = None
                extra_ignores: tuple[str, ...] = (dep_path,)
                if deptrace_dir is not None:
                    extra_ignores = (dep_path, deptrace_dir)
                    deptrace_trace = parse_deptrace_logs(deptrace_dir, require_logs=True)
                sc = _PersistentSha256Cache(enabled=True)
                prev_sc = _ACTIVE_STAT_CACHE
                _ACTIVE_STAT_CACHE = sc
                try:
                    deps = finalize_dependencies(
                        repo_root, raw_files, raw_dirs, raw_subprocesses,
                        cache_policy=policy, explicit_tree_roots=tree_roots,
                        deptrace_trace=deptrace_trace,
                        extra_ignore_prefixes=extra_ignores,
                    )
                    out_text = out_bytes.decode("utf-8", "replace")
                    entry = {
                        "version": CACHE_VERSION,
                        "job_id": job_id,
                        "kind": kind,
                        "cmd": cmd,
                        "tool_fingerprint": tool_fingerprint(kind, repo_root),
                        "env_fingerprint": env_fingerprint(kind),
                        "stdout_stderr": out_text,
                        "ran_count": parse_ran_count(kind, out_text),
                        "exit_code": 0,
                        **deps,
                    }
                    write_result_entry(cpath, entry)
                finally:
                    sc.save()
                    _ACTIVE_STAT_CACHE = prev_sc
        return rc
    finally:
        try:
            os.unlink(dep_path)
        except OSError:
            pass
        if deptrace_dir is not None:
            shutil.rmtree(deptrace_dir, ignore_errors=True)


class _SimpleArgs:
    pass


def _parse_fast_cli(argv: list[str]):
    if not argv or argv[0] not in ("prepare", "preflight"):
        return None
    sub = argv[0]
    if any(a in ("-h", "--help") for a in argv[1:]):
        return None
    if sub == "prepare":
        vals = {
            "--repo": ".",
            "--args-dir": "",
            "--cache-dir": "",
            "--nocache": "0",
            "--planner-src": "",
            "--joblist-out": "",
            "--specs-out": "",
            "--jobs-dir": "",
            "--hits-out": "",
            "--misses-out": "",
            "--split-mods": "",
            "--never": "",
            "--tree": "",
            "--scoped-tree": "",
            "--tree-prefixes": "",
        }
        multis = {"--node-tests": [], "--py-mods": []}
        required = (
            "--args-dir", "--planner-src", "--joblist-out", "--specs-out",
            "--jobs-dir", "--hits-out", "--misses-out",
        )
        i = 1
        while i < len(argv):
            a = argv[i]
            if a in multis:
                items = []
                i += 1
                while i < len(argv) and not argv[i].startswith("--"):
                    items.append(argv[i])
                    i += 1
                multis[a] = items
                continue
            if a in vals:
                if i + 1 >= len(argv):
                    return None
                vals[a] = argv[i + 1]
                i += 2
                continue
            return None
        if any(not vals[k] for k in required):
            return None
        args = _SimpleArgs()
        args.repo = vals["--repo"]
        args.args_dir = vals["--args-dir"]
        args.cache_dir = vals["--cache-dir"]
        args.nocache = vals["--nocache"]
        args.planner_src = vals["--planner-src"]
        args.joblist_out = vals["--joblist-out"]
        args.specs_out = vals["--specs-out"]
        args.jobs_dir = vals["--jobs-dir"]
        args.hits_out = vals["--hits-out"]
        args.misses_out = vals["--misses-out"]
        args.node_tests = multis["--node-tests"]
        args.py_mods = multis["--py-mods"]
        args.split_mods = vals["--split-mods"]
        args.never = vals["--never"]
        args.tree = vals["--tree"]
        args.scoped_tree = vals["--scoped-tree"]
        args.tree_prefixes = vals["--tree-prefixes"]
        return args
    vals = {
        "--repo": ".",
        "--specs": "",
        "--jobs-dir": "",
        "--hits-out": "",
        "--misses-out": "",
    }
    explain = False
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--explain-dot-roots":
            explain = True
            i += 1
            continue
        if a in vals:
            if i + 1 >= len(argv):
                return None
            vals[a] = argv[i + 1]
            i += 2
            continue
        return None
    if not (vals["--specs"] and vals["--jobs-dir"] and vals["--hits-out"] and vals["--misses-out"]):
        return None
    args = _SimpleArgs()
    args.repo = vals["--repo"]
    args.specs = vals["--specs"]
    args.jobs_dir = vals["--jobs-dir"]
    args.hits_out = vals["--hits-out"]
    args.misses_out = vals["--misses-out"]
    args.explain_dot_roots = explain
    return args


def main(argv: list[str] | None = None) -> int:
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    fast = _parse_fast_cli(raw_argv)
    if fast is not None:
        if raw_argv[0] == "prepare":
            return cmd_prepare(fast)
        return cmd_preflight(fast)
    import argparse

    parser = argparse.ArgumentParser(description="MacShell check.sh input-hash result cache")
    sub = parser.add_subparsers(dest="subcmd", required=True)

    p_plan = sub.add_parser("plan-splits")
    p_plan.add_argument("--args-dir", required=True)
    p_plan.add_argument("--cache-dir", default="")
    p_plan.add_argument("--nocache", default="0")
    p_plan.add_argument("--planner-src", required=True)
    p_plan.add_argument("mods", nargs="+")

    p_pre = sub.add_parser("preflight")
    p_pre.add_argument("--repo", default=".")
    p_pre.add_argument("--specs", required=True)
    p_pre.add_argument("--jobs-dir", required=True)
    p_pre.add_argument("--hits-out", required=True)
    p_pre.add_argument("--misses-out", required=True)
    p_pre.add_argument("--explain-dot-roots", action="store_true")

    p_prepare = sub.add_parser("prepare")
    p_prepare.add_argument("--repo", default=".")
    p_prepare.add_argument("--args-dir", required=True)
    p_prepare.add_argument("--cache-dir", default="")
    p_prepare.add_argument("--nocache", default="0")
    p_prepare.add_argument("--planner-src", required=True)
    p_prepare.add_argument("--joblist-out", required=True)
    p_prepare.add_argument("--specs-out", required=True)
    p_prepare.add_argument("--jobs-dir", required=True)
    p_prepare.add_argument("--hits-out", required=True)
    p_prepare.add_argument("--misses-out", required=True)
    p_prepare.add_argument("--node-tests", nargs="+", default=[])
    p_prepare.add_argument("--py-mods", nargs="+", default=[])
    p_prepare.add_argument("--split-mods", default="")
    p_prepare.add_argument("--never", default="")
    p_prepare.add_argument("--tree", default="")
    p_prepare.add_argument("--scoped-tree", default="")
    p_prepare.add_argument("--tree-prefixes", default="")

    p_py = sub.add_parser("run-py")
    p_py.add_argument("--repo", default=".")
    p_py.add_argument("--job-id", required=True)
    p_py.add_argument("--cache-policy", choices=("auto", "tree", "never"), default="auto")
    p_py.add_argument("--tree-roots", default="")
    p_py.add_argument("--skip-lookup", action="store_true")
    p_py.add_argument("--hit-marker", default="")
    p_py.add_argument("cmd", nargs=argparse.REMAINDER)

    p_node = sub.add_parser("run-node")
    p_node.add_argument("--repo", default=".")
    p_node.add_argument("--job-id", required=True)
    p_node.add_argument("--kind", choices=("node", "node-batch"), default="node")
    p_node.add_argument("--cache-policy", choices=("auto", "tree", "never"), default="auto")
    p_node.add_argument("--tree-roots", default="")
    p_node.add_argument("--timeout", type=int, default=300)
    p_node.add_argument("--skip-lookup", action="store_true")
    p_node.add_argument("--hit-marker", default="")
    p_node.add_argument("cmd", nargs=argparse.REMAINDER)

    args = parser.parse_args(argv)
    if args.subcmd == "plan-splits":
        return cmd_plan_splits(args)
    if args.subcmd == "preflight":
        return cmd_preflight(args)
    if args.subcmd == "prepare":
        return cmd_prepare(args)
    if args.subcmd == "run-py":
        return cmd_run_py(args)
    if args.subcmd == "run-node":
        return cmd_run_node(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
