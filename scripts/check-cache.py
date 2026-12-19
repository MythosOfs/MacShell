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

import argparse
import hashlib
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True

CACHE_VERSION = 1
SELF_PATH = Path(__file__).resolve()

ENV_KEYS_ALWAYS = (
    "LANG",
    "LC_ALL",
    "TZ",
    "PATH",
    "QT_QPA_PLATFORM",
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
})

SUBPROCESS_TREE_TOOLS = frozenset({
    "git", "g++", "gcc", "clang++", "clang", "cmake",
    "qml", "qml6", "qs", "quickshell", "sway",
})
SHELL_RUNNERS = frozenset({"bash", "sh", "dash", "zsh", "ksh", "ash"})
SCRIPT_RUNNER_BASES = SHELL_RUNNERS | frozenset({
    "node", "perl", "awk", "gawk", "mawk", "nawk", "ruby",
})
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


def _is_script_runner(cmd_base: str) -> bool:
    return cmd_base in SCRIPT_RUNNER_BASES or cmd_base.startswith("python")


def _unwrap_wrapper_cmd(cmd0: str, args: list[str]) -> tuple[str, list[str], bool]:
    """Unwrap `env` / `timeout` wrappers to find the real inner command.

    Returns (eff_cmd0, eff_args, force_tree_root_dot).
    """
    cur_cmd = cmd0
    cur_args = list(args)
    for _ in range(4):
        base = os.path.basename(cur_cmd)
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


def sha256_file(path: str | Path, memo: dict[str, str | None] | None = None) -> str | None:
    key = str(path)
    if memo is not None and key in memo:
        return memo[key]
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        digest = h.hexdigest()
    except OSError:
        digest = None
    if memo is not None:
        memo[key] = digest
    return digest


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


def env_fingerprint(kind: str, env_override: dict[str, str] | None = None) -> dict[str, str]:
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
        if k.startswith("MACSHELL_") and k not in ENV_IGNORED_MACSHELL:
            fp[k] = v
    return fp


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
        try:
            ver = subprocess.run([node_bin, "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
        except OSError:
            ver = ""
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


def _is_ignored_external(abs_path: str, tmp_prefixes: tuple[str, ...], cache_prefix: str) -> bool:
    if not abs_path.startswith("/"):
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
        cmd = ["git", "-C", repo_real, "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
        if roots != ["."]:
            cmd.append("--")
            cmd.extend(roots)
        r = subprocess.run(cmd, capture_output=True, timeout=30)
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
        seen_set: set[str] = set()
        for root in roots:
            start = repo_real if root == "." else os.path.join(repo_real, root)
            if not os.path.exists(start):
                continue
            if os.path.isfile(start):
                rel = os.path.relpath(start, repo_real).replace(os.sep, "/")
                seen_set.add(rel)
                continue
            for dirpath, dirnames, filenames in os.walk(start):
                dirnames[:] = sorted(d for d in dirnames if d != ".git")
                for fn in sorted(filenames):
                    full = os.path.join(dirpath, fn)
                    rel = os.path.relpath(full, repo_real).replace(os.sep, "/")
                    seen_set.add(rel)
        rel_files = sorted(seen_set)
    else:
        rel_files.sort()

    h = hashlib.sha256()
    h.update(f"roots={roots}\0".encode("utf-8"))
    for rel in rel_files:
        full = os.path.join(repo_real, rel)
        digest = sha256_file(full, file_memo)
        h.update(rel.encode("utf-8", "surrogateescape"))
        h.update(b"\0")
        h.update((digest or "MISSING").encode("ascii"))
        h.update(b"\0")
    out = h.hexdigest()
    if tree_memo is not None:
        tree_memo[mkey] = out
    return out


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
            _trace_qml_file(full, sub_text, repo_real, repo_files, tree_roots, file_memo, visited)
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
                            _trace_qml_file(cand_full, sub_text, repo_real, repo_files, tree_roots, file_memo, visited)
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
                            _trace_qml_file(cand_full, sub_text, repo_real, repo_files, tree_roots, file_memo, visited)
                if not matched:
                    tree_roots.add(rel)

    # Inside a repo directory, trace sibling QML/JS types & quoted relative assets
    if rel_self is not None:
        parent_rel = os.path.dirname(rel_self)
        parent_full = repo_real if not parent_rel else os.path.join(repo_real, parent_rel)
        if has_dynamic:
            tree_roots.add(parent_rel or ".")
            return
        for ident in sorted(set(QML_UPPER_IDENT_RE.findall(qml_text))):
            for ext in (".qml", ".js"):
                sib_full = os.path.join(parent_full, ident + ext)
                if os.path.isfile(sib_full) and os.path.abspath(sib_full) not in visited:
                    try:
                        sub_text = Path(sib_full).read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        sub_text = ""
                    _trace_qml_file(sib_full, sub_text, repo_real, repo_files, tree_roots, file_memo, visited)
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
                    _trace_qml_file(cand_full, sub_text, repo_real, repo_files, tree_roots, file_memo, visited)


def finalize_dependencies(
    repo_root: Path,
    raw_files: set[str],
    raw_dirs: set[str],
    raw_subprocesses: list[dict],
    cache_policy: str = "auto",
    explicit_tree_roots: list[str] | None = None,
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

    repo_files: dict[str, str | None] = {}
    repo_dirs: dict[str, list[str] | None] = {}
    external_files: dict[str, dict | None] = {}
    tree_roots: set[str] = set(explicit_tree_roots or [])
    if cache_policy == "tree" and not tree_roots:
        tree_roots.add(".")

    file_memo: dict[str, str | None] = {}
    stat_memo: dict[str, dict | None] = {}
    dir_memo: dict[str, list[str] | None] = {}

    def record_any_path(p: str, track_external_always: bool = False) -> None:
        if not p:
            return
        abs_p = os.path.abspath(p)
        rel = _rel_in_repo(abs_p, repo_real)
        if rel is not None:
            full = repo_real if rel == "." else os.path.join(repo_real, rel)
            if (rel.endswith((".pyc", ".pyo")) or "/__pycache__/" in f"/{rel}") and not os.path.lexists(full):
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

    for p in raw_files:
        record_any_path(p, track_external_always=False)

    for d in raw_dirs:
        if not d:
            continue
        abs_d = os.path.abspath(d)
        rel = _rel_in_repo(abs_d, repo_real)
        if rel is not None:
            full = repo_real if rel == "." else os.path.join(repo_real, rel)
            if os.path.isdir(full):
                repo_dirs[rel] = listdir_sorted(full, dir_memo)
            else:
                repo_dirs[rel] = None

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
        if wrapper_force_dot:
            tree_roots.add(".")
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
                safe_dir = _is_safe_repo_script_subdir(rel_exe)
                if safe_dir is None:
                    tree_roots.add(".")
                else:
                    tree_roots.add(safe_dir)
            else:
                real_exe = os.path.realpath(exe_resolved)
                if any(real_exe == tp or real_exe.startswith(tp + "/") for tp in tmp_prefixes) or real_exe.startswith("/tmp/"):
                    # Direct execution of a temporary harness/script can source/import arbitrary repo files.
                    tree_roots.add(".")
                else:
                    record_any_path(exe_resolved, track_external_always=True)

        # Conservative rule for script runners (bash/sh/dash/zsh/python*/node/perl/awk/ruby, including via env):
        # require an explicit script strictly inside a safe isolated repo subdir with no inline code (-c/-e/-m)
        # and no external/TMPDIR harness script; otherwise fall back to hashing the whole repo tree ('.').
        if _is_script_runner(cmd_base):
            force_dot, safe_dir, rel_script = _classify_script_runner_call(cmd_base, eff_args, abs_cwd, repo_real)
            if rel_script is not None:
                full_s = os.path.join(repo_real, rel_script)
                if os.path.isfile(full_s):
                    repo_files[rel_script] = sha256_file(full_s, file_memo)
            if force_dot:
                tree_roots.add(".")
            elif safe_dir is not None:
                tree_roots.add(safe_dir)

        # Inspect subprocess arguments
        git_target_dir: str | None = None
        git_subcmd: str = ""
        saw_repo_dir_arg = False
        cmake_has_explicit_dir = False
        for i, a in enumerate(eff_args):
            if cmd_base == "git":
                if a == "-C" and i + 1 < len(eff_args):
                    git_target_dir = os.path.abspath(os.path.join(abs_cwd, eff_args[i + 1]))
                elif not git_subcmd and not a.startswith("-") and (i == 0 or eff_args[i - 1] not in ("-C", "-c", "--git-dir", "--work-tree")):
                    git_subcmd = a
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
                        tree_roots.add(rel)
                        saw_repo_dir_arg = True
                    elif os.path.isfile(full):
                        repo_files[rel] = sha256_file(full, file_memo)
                        parent = os.path.dirname(rel)
                        if cmd_base in QML_TOOLS and parent:
                            top = parent.split("/", 1)[0]
                            tree_roots.add(top if top in ("MacShell", "MacLock", "MacGreeter", "shared") else parent)
                            saw_repo_dir_arg = True
                        elif cmd_base in ("g++", "gcc", "clang++", "clang", "cmake"):
                            safe_dir = _is_safe_repo_script_subdir(rel)
                            tree_roots.add(safe_dir if safe_dir is not None else ".")
                            saw_repo_dir_arg = True
                else:
                    record_any_path(joined, track_external_always=True)

        qml_entry = sp.get("qml_entry")
        if qml_entry and cmd_base in QML_TOOLS:
            qpath, qtext, proj_links = qml_entry
            _trace_qml_file(qpath, qtext, repo_real, repo_files, tree_roots, file_memo, set())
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
                        _trace_qml_file(full_t, stext, repo_real, repo_files, tree_roots, file_memo, set())
            saw_repo_dir_arg = True

        if cmd_base == "git":
            target = git_target_dir or abs_cwd
            if _rel_in_repo(target, repo_real) is not None:
                if not git_subcmd or git_subcmd in GIT_WORKTREE_SUBCMDS:
                    tree_roots.add(".")
                else:
                    # Commit-object/ref queries (e.g. `git show <rev>:<path>`, `git rev-parse`): track git HEAD
                    head_p = os.path.join(repo_real, ".git", "HEAD")
                    if os.path.isfile(head_p):
                        external_files[head_p] = stat_sig(head_p, stat_memo)
        elif cmd_base in ("qs", "quickshell"):
            if not saw_repo_dir_arg and _rel_in_repo(abs_cwd, repo_real) is not None:
                tree_roots.add(".")
        elif cmd_base == "cmake" and not saw_repo_dir_arg and not cmake_has_explicit_dir:
            cwd_rel = _rel_in_repo(abs_cwd, repo_real)
            if cwd_rel is not None:
                tree_roots.add(cwd_rel)

    norm_roots = normalize_tree_roots(tree_roots)
    tree_hashed = bool(norm_roots)
    tree_digest = compute_tree_digest(repo_root, norm_roots, file_memo) if tree_hashed else ""

    return {
        "tree_hashed": tree_hashed,
        "tree_roots": norm_roots,
        "tree_digest": tree_digest,
        "repo_files": repo_files,
        "repo_dirs": repo_dirs,
        "external_files": external_files,
    }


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
    if entry.get("env_fingerprint") != env_fingerprint(kind, env_override):
        return False

    repo_real = os.path.realpath(repo_root)

    if entry.get("tree_hashed"):
        roots = entry.get("tree_roots") or []
        if not roots:
            return False
        if compute_tree_digest(repo_root, roots, file_memo, tree_memo) != entry.get("tree_digest"):
            return False

    repo_files = entry.get("repo_files") or {}
    for rel, expected in repo_files.items():
        full = os.path.join(repo_real, rel)
        if expected is None:
            if os.path.lexists(full):
                return False
        else:
            if sha256_file(full, file_memo) != expected:
                return False

    repo_dirs = entry.get("repo_dirs") or {}
    for rel, expected in repo_dirs.items():
        full = repo_real if rel == "." else os.path.join(repo_real, rel)
        if expected is None:
            if os.path.isdir(full):
                return False
        else:
            if listdir_sorted(full, dir_memo) != expected:
                return False

    external_files = entry.get("external_files") or {}
    for ext_path, expected in external_files.items():
        if expected is None:
            if os.path.lexists(ext_path):
                return False
        else:
            if stat_sig(ext_path, stat_memo) != expected:
                return False

    return True


def write_cache_entry(cache_path: Path, entry: dict) -> None:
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


def load_cache_entry(cache_path: Path) -> dict | None:
    try:
        with open(cache_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def parse_ran_count(kind: str, output: str) -> int | None:
    if kind == "python":
        last = None
        for m in re.finditer(r"^Ran (\d+) tests? in ", output, re.M):
            last = int(m.group(1))
        return last
    if kind == "node-batch":
        m = re.search(r"^NODE_BATCH_RAN (\d+) files$", output, re.M)
        return int(m.group(1)) if m else None
    if kind == "node":
        return 1
    return None


def cmd_preflight(args: argparse.Namespace) -> int:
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
    file_memo: dict[str, str | None] = {}
    stat_memo: dict[str, dict | None] = {}
    dir_memo: dict[str, list[str] | None] = {}
    tree_memo: dict[tuple[str, ...], str] = {}
    tool_memo: dict[str, str] = {}

    for spec in specs:
        job_id = spec["job_id"]
        kind = spec["kind"]
        cmd = spec["cmd"]
        policy = spec.get("cache_policy", "auto")
        if policy == "never":
            misses.append(job_id)
            continue
        cpath = rdir / f"{job_cache_key(job_id, kind, cmd)}.json"
        entry = load_cache_entry(cpath)
        if entry is not None and validate_entry(
            entry, repo_root, job_id, kind, cmd, policy,
            file_memo, stat_memo, dir_memo, tree_memo, tool_memo,
            env_override=spec.get("env"),
        ):
            (jobs_dir / f"{job_id}.log").write_text(entry.get("stdout_stderr", ""), encoding="utf-8")
            (jobs_dir / f"{job_id}.rc").write_text("0\n", encoding="utf-8")
            (jobs_dir / f"{job_id}.cached").write_text("1\n", encoding="utf-8")
            hits.append(job_id)
        else:
            misses.append(job_id)

    Path(args.hits_out).write_text("\n".join(hits) + ("\n" if hits else ""), encoding="utf-8")
    Path(args.misses_out).write_text("\n".join(misses) + ("\n" if misses else ""), encoding="utf-8")
    return 0


def cmd_run_py(args: argparse.Namespace) -> int:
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
        entry = load_cache_entry(cpath)
        if entry is not None and validate_entry(
            entry, repo_root, job_id, "python", cmd, policy, {}, {}, {}, {}, {},
        ):
            sys.stdout.write(entry.get("stdout_stderr", ""))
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
    raw_subprocesses: list[dict] = []
    recording = True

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

    def audit_hook(event: str, ev_args: tuple) -> None:
        nonlocal recording
        if not recording:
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
                            if os.path.isfile(cand):
                                qp = cand
                        elif idx_a > 0 and sp_args[idx_a - 1] in ("-p", "--path"):
                            cand = a if os.path.isabs(a) else os.path.join(cwd_s, a)
                            if os.path.isdir(cand) and os.path.isfile(os.path.join(cand, "shell.qml")):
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
            sys.stdout.flush()
            sys.stderr.flush()
            os.dup2(saved_stdout, 1)
            os.dup2(saved_stderr, 2)
    finally:
        recording = False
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

    if rc == 0:
        # Belt-and-suspenders: also record every imported module file under repo_root
        for mod in list(sys.modules.values()):
            mf = getattr(mod, "__file__", None)
            if isinstance(mf, str) and mf:
                raw_files.add(os.path.abspath(mf))
        deps = finalize_dependencies(
            repo_root, raw_files, raw_dirs, raw_subprocesses,
            cache_policy=policy, explicit_tree_roots=tree_roots,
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
        write_cache_entry(cpath, entry)

    return rc


def cmd_run_node(args: argparse.Namespace) -> int:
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
        entry = load_cache_entry(cpath)
        if entry is not None and validate_entry(
            entry, repo_root, job_id, kind, cmd, policy, {}, {}, {}, {}, {},
        ):
            sys.stdout.write(entry.get("stdout_stderr", ""))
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
                deps = finalize_dependencies(
                    repo_root, raw_files, raw_dirs, raw_subprocesses,
                    cache_policy=policy, explicit_tree_roots=tree_roots,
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
                write_cache_entry(cpath, entry)
        return rc
    finally:
        try:
            os.unlink(dep_path)
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MacShell check.sh input-hash result cache")
    sub = parser.add_subparsers(dest="subcmd", required=True)

    p_pre = sub.add_parser("preflight")
    p_pre.add_argument("--repo", default=".")
    p_pre.add_argument("--specs", required=True)
    p_pre.add_argument("--jobs-dir", required=True)
    p_pre.add_argument("--hits-out", required=True)
    p_pre.add_argument("--misses-out", required=True)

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
    if args.subcmd == "preflight":
        return cmd_preflight(args)
    if args.subcmd == "run-py":
        return cmd_run_py(args)
    if args.subcmd == "run-node":
        return cmd_run_node(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
