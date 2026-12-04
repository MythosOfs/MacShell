import json
from pathlib import Path
import re
import shlex
import subprocess
import unittest
from urllib.parse import unquote, urlparse

try:
    from PyQt6.QtCore import QUrl as _QUrl
except Exception:
    _QUrl = None


ROOT = Path(__file__).resolve().parents[1]
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[.-][0-9A-Za-z]+)*$")
TAR_VARIANT_RE = re.compile(r"\.tar\.[^/]+$")
ARCHIVE_SUFFIXES = (
    ".tar",
    ".tgz",
    ".tbz2",
    ".txz",
    ".zip",
    ".7z",
    ".rar",
    ".gz",
    ".xz",
    ".zst",
    ".lzma",
)
BYTECODE_SUFFIXES = (".pyc", ".pyo", ".pyd")
CODE_TOKEN_RE = re.compile(
    r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|/\*[\s\S]*?\*/|//[^\n]*'
)
QUOTED_IMPORT_RE = re.compile(r'(?m)^\s*import\s+(["\'])([^"\']+)\1')
QUOTED_STRING_RE = re.compile(r'(["\'])((?:\\.|[^\\])*?)\1')
SINGLE_LITERAL_RE = re.compile(r'^\s*(?:"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\')\s*$')
RESOLVED_URL_LITERAL_RE = re.compile(
    r'^\s*Qt\.resolvedUrl\s*\(\s*(?:"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\')\s*\)\s*$'
)
QML_ASSET_RE = re.compile(r"\.(?:qml|js|frag|qsb)(?:[?#].*)?$", re.IGNORECASE)
SHELL_NAMES = frozenset({"sh", "bash", "zsh", "dash", "ash", "ksh"})

# Explicit allowlist for non-component calls sharing a component-loader name:
# MacShell/MacWidgets.qml defines its own `function setSource(id, src)` for Image/GIF widget media paths.
COMPONENT_CALL_ALLOWLIST = frozenset({
    ("MacShell/MacWidgets.qml", "setSource"),
})


def strip_qml_comments(src: str) -> str:
    return CODE_TOKEN_RE.sub(
        lambda m: "" if m.group(0).startswith(("//", "/*")) else m.group(0),
        src,
    )


def git_paths(*args: str) -> list[str]:
    out = subprocess.check_output(["git", "-C", str(ROOT), *args])
    return [p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p]


def is_archive(rel_path: str) -> bool:
    lower = rel_path.lower()
    return lower.endswith(ARCHIVE_SUFFIXES) or bool(TAR_VARIANT_RE.search(lower))


def is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def resolve_qml_url(source_file: Path, raw: str) -> tuple[str, Path | None]:
    """Resolve a QML URL/path relative to source_file using Qt's QUrl::resolved semantics."""
    if _QUrl is not None:
        base = _QUrl.fromLocalFile(str(source_file.resolve()))
        resolved = base.resolved(_QUrl(raw))
        if not resolved.isValid():
            return ("invalid", None)
        scheme = resolved.scheme().lower()
        if scheme == "file":
            return ("file", Path(resolved.toLocalFile()).resolve())
        return (scheme, None)

    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    if scheme == "file":
        return ("file", Path(unquote(parsed.path)).resolve())
    if scheme:
        return (scheme, None)
    clean_path = unquote(parsed.path)
    if clean_path.startswith("/"):
        return ("file", Path(clean_path).resolve())
    return ("file", (source_file.parent / clean_path).resolve())


def extract_balanced(src: str, open_pos: int, open_ch: str, close_ch: str) -> tuple[str, int]:
    depth = 1
    i = open_pos + 1
    n = len(src)
    while i < n and depth > 0:
        ch = src[i]
        if ch in ('"', "'"):
            q = ch
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == q:
                    i += 1
                    break
                i += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
        i += 1
    return src[open_pos:i], i


def direct_block_props(block: str) -> str:
    """Return direct top-level text of a QML { ... } block with nested { ... } bodies blanked out."""
    out: list[str] = []
    depth = 0
    i = 0
    n = len(block)
    while i < n:
        ch = block[i]
        if ch in ('"', "'"):
            q = ch
            start = i
            i += 1
            while i < n:
                if block[i] == "\\":
                    i += 2
                    continue
                if block[i] == q:
                    i += 1
                    break
                i += 1
            if depth == 1:
                out.append(block[start:i])
            continue
        if ch == "{":
            depth += 1
            if depth == 1:
                out.append(ch)
        elif ch == "}":
            if depth == 1:
                out.append(ch)
            depth -= 1
        elif depth == 1:
            out.append(ch)
        elif ch == "\n":
            out.append("\n")
        i += 1
    return "".join(out)


def first_call_arg(args_inside: str) -> str:
    depth = 0
    i = 0
    n = len(args_inside)
    while i < n:
        ch = args_inside[i]
        if ch in ('"', "'"):
            q = ch
            i += 1
            while i < n:
                if args_inside[i] == "\\":
                    i += 2
                    continue
                if args_inside[i] == q:
                    i += 1
                    break
                i += 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            return args_inside[:i].strip()
        i += 1
    return args_inside.strip()


def extract_js_function(src: str, name: str) -> str:
    m = re.search(rf"\bfunction\s+{re.escape(name)}\s*\([^)]*\)\s*\{{", src)
    if not m:
        raise AssertionError(f"function {name}() not found")
    brace = src.index("{", m.start())
    depth = 1
    i = brace + 1
    while i < len(src) and depth > 0:
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
        i += 1
    return src[m.start() : i]


def shell_login_option_error(cmd: list[str]) -> str | None:
    """Return an error message if cmd invokes a POSIX shell with a login flag (-l/--login) before -c/operand."""
    if len(cmd) == 1:
        try:
            argv = shlex.split(cmd[0])
        except ValueError as err:
            return f"unparseable shell command {cmd[0]!r}: {err}"
    else:
        argv = list(cmd)
    if not argv:
        return "empty Greetd.launch command"

    i = 0
    # Unwrap optional `env` prefix (env flags and KEY=VAL assignments)
    if Path(argv[0]).name == "env":
        i = 1
        while i < len(argv):
            tok = argv[i]
            if tok == "--":
                i += 1
                break
            if tok in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string"):
                i += 2
                continue
            if tok.startswith("-") or ("=" in tok and not tok.startswith("/")):
                i += 1
                continue
            break
    if i >= len(argv):
        return f"command has no executable after env: {cmd!r}"

    exe = Path(argv[i]).name
    if exe not in SHELL_NAMES:
        return None

    # Parse shell options ONLY until `--`, `-`, first non-option operand, or `-c` (inclusive)
    j = i + 1
    while j < len(argv):
        tok = argv[j]
        if tok in ("--", "-") or not tok.startswith("-"):
            break
        if tok == "--login":
            return f"login shell option '--login' in {cmd!r}"
        if tok.startswith("--"):
            j += 1
            continue
        flags = tok[1:]
        if "l" in flags:
            return f"login shell option '{tok}' in {cmd!r}"
        if "o" in flags:
            if j + 1 < len(argv) and argv[j + 1] == "login":
                return f"login shell option '-o login' in {cmd!r}"
            j += 2
            continue
        if "c" in flags:
            # Remaining tokens are the `-c` command string and positional parameters ($0, $1, ...)
            break
        j += 1
    return None


class RepoInvariantsTest(unittest.TestCase):
    def assert_allowed_qml_url(self, source_file: Path, raw: str, src_resolved: Path, label: str):
        if raw == "":
            return
        scheme, target = resolve_qml_url(source_file, raw)
        if scheme == "qrc":
            return
        if scheme == "file" and target is not None:
            self.assertTrue(
                is_within(target, src_resolved),
                f"{label}: {raw!r} resolves outside {src_resolved.name} ({target})",
            )
            return
        self.fail(f"{label}: disallowed or invalid URL scheme {scheme!r} for {raw!r}")

    def assert_literal_component_source(self, source_file: Path, expr: str, src_resolved: Path, label: str):
        s = expr.strip().rstrip(";").strip()
        m = SINGLE_LITERAL_RE.match(s) or RESOLVED_URL_LITERAL_RE.match(s)
        if not m:
            self.fail(f"{label}: non-literal component source expression rejected (deny-by-default): {s!r}")
        raw = m.group(1) if m.group(1) is not None else m.group(2)
        self.assert_allowed_qml_url(source_file, raw, src_resolved, label)

    def test_version_files_match(self):
        version = (ROOT / "MacShell" / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(version, SEMVER_RE, f"invalid MacShell/VERSION: {version!r}")

        about_raw = (ROOT / "MacShell" / "AboutApp.qml").read_text(encoding="utf-8")
        about_code = strip_qml_comments(about_raw)
        code_labels = re.findall(r"MacShell (\d+(?:\.\d+)+)", about_code)
        self.assertTrue(code_labels, "MacShell/AboutApp.qml missing 'MacShell <version>' display string")
        for found in code_labels:
            self.assertEqual(
                found,
                version,
                f"MacShell/AboutApp.qml display label ({found}) != MacShell/VERSION ({version})",
            )

        # Match install.sh:1245-1248 qml_ver() & check-update.sh:22 about_ver(): first raw match in AboutApp.qml.
        first_raw = re.search(r"MacShell (\d+(?:\.\d+)+)", about_raw)
        self.assertIsNotNone(first_raw, "install.sh qml_ver pattern matched nothing in MacShell/AboutApp.qml")
        self.assertEqual(
            first_raw.group(1),
            version,
            f"first raw 'MacShell <ver>' in AboutApp.qml ({first_raw.group(1)}) != MacShell/VERSION ({version})",
        )

    def test_macshell_and_maclock_configs_isolated(self):
        shell_dir = ROOT / "MacShell"
        lock_dir = ROOT / "MacLock"
        for cfg in (shell_dir, lock_dir):
            entry = cfg / "shell.qml"
            self.assertTrue(entry.is_file() and not entry.is_symlink(), f"{entry} must be a regular file")

        seen_inodes: dict[tuple[int, int], tuple[str, Path]] = {}
        pairs = ((shell_dir, lock_dir, "MacLock"), (lock_dir, shell_dir, "MacShell"))
        for src_dir, other_dir, other_name in pairs:
            src_resolved = src_dir.resolve()
            other_resolved = other_dir.resolve()
            for path in sorted(src_dir.rglob("*")):
                rel = path.relative_to(ROOT)
                rel_str = rel.as_posix()
                if path.is_symlink():
                    target = path.readlink()
                    resolved = (path.parent / target).resolve()
                    self.assertNotIn(
                        other_name,
                        target.parts,
                        f"symlink crosses configs: {rel} -> {target}",
                    )
                    self.assertFalse(
                        is_within(resolved, other_resolved),
                        f"symlink resolves into {other_name}: {rel} -> {target}",
                    )
                    self.assertTrue(
                        is_within(resolved, src_resolved),
                        f"symlink escapes {src_dir.name}: {rel} -> {target}",
                    )
                    continue
                if path.is_file():
                    st = path.stat()
                    key = (st.st_dev, st.st_ino)
                    prev = seen_inodes.get(key)
                    if prev is not None and prev[0] != src_dir.name:
                        self.fail(f"hardlinked file shared across configs: {prev[1]} and {rel}")
                    seen_inodes[key] = (src_dir.name, rel)
                if path.suffix not in (".qml", ".js"):
                    continue

                code = strip_qml_comments(path.read_text(encoding="utf-8"))

                # 1. Unquoted QML module import mentioning the other config
                self.assertNotRegex(
                    code,
                    rf'(?m)^\s*import\s+(?!["\'])[^\n]*\b{other_name}\b',
                    f"{rel} imports module {other_name}",
                )

                # 2. Quoted local/relative QML/JS imports (Qt QUrl::resolved)
                for m in QUOTED_IMPORT_RE.finditer(code):
                    self.assert_allowed_qml_url(path, m.group(2).strip(), src_resolved, f"{rel} import")

                # 3. Deny-by-default on Loader / LazyLoader direct `source:` bindings
                for m in re.finditer(r"\b(?:Loader|LazyLoader)\s*\{", code):
                    brace = code.index("{", m.start())
                    block, _ = extract_balanced(code, brace, "{", "}")
                    direct = direct_block_props(block)
                    for sm in re.finditer(r"(?m)(?:^|[;\n{])\s*source\s*:\s*([^\n;}]+)", direct):
                        self.assert_literal_component_source(
                            path, sm.group(1), src_resolved, f"{rel} Loader.source"
                        )

                # 4. Deny-by-default on Qt.createComponent / Qt.createQmlObject / Loader.setSource
                for m in re.finditer(r"\b(?:Qt\.(createComponent|createQmlObject)|(setSource))\s*\(", code):
                    call_name = m.group(1) or m.group(2)
                    if (rel_str, call_name) in COMPONENT_CALL_ALLOWLIST:
                        continue
                    # Skip function declarations `function setSource(...)`
                    if re.search(r"\bfunction\s+$", code[: m.start()]):
                        continue
                    paren = code.index("(", m.start())
                    arg_block, _ = extract_balanced(code, paren, "(", ")")
                    first_arg = first_call_arg(arg_block[1:-1])
                    self.assert_literal_component_source(
                        path, first_arg, src_resolved, f"{rel} {call_name}()"
                    )

                # 5. Any quoted string literal referencing a QML/JS/shader asset (after percent-decoding)
                for m in QUOTED_STRING_RE.finditer(code):
                    lit = m.group(2).strip()
                    if not QML_ASSET_RE.search(unquote(lit)):
                        continue
                    # Skip suffix concatenation onto a runtime dir (e.g. `configDir + "/liquidglass.frag.qsb"`)
                    if lit.startswith("/") and re.search(r"\+\s*$", code[: m.start()]):
                        continue
                    # Skip shell command strings (contain whitespace / shell redirects, not QML URLs)
                    if any(ch.isspace() for ch in lit) and not lit.lower().startswith("file:"):
                        continue
                    self.assert_allowed_qml_url(path, lit, src_resolved, f"{rel} asset literal")

                if other_name == "MacShell":
                    self.assertNotRegex(code, r"\bMacShell/", f"{rel} references MacShell/ path")
                else:
                    self.assertNotRegex(
                        code,
                        r"\bMacLock/[^\s\"']+\.(?:qml|js|frag|qsb)\b",
                        f"{rel} references MacLock QML/JS/shader path",
                    )

    def test_greeter_launch_no_login_shell(self):
        greeter = strip_qml_comments((ROOT / "MacGreeter" / "shell.qml").read_text(encoding="utf-8"))
        fn_src = extract_js_function(greeter, "launchSession")
        harness = (
            "const calls = [];\n"
            "const Quickshell = { execDetached() {} };\n"
            "const Greetd = { launch(cmd, env) { calls.push({ cmd, env }); } };\n"
            "const stateRoot = '/tmp/greeter-state', loginUser = 'alice';\n"
            "const sessions = [{ name: 'Hyprland', exec: 'Hyprland' }, { name: 'Sway', exec: '/usr/bin/sway %u' }];\n"
            "let sessionIdx = 0;\n"
            f"{fn_src}\n"
            "launchSession();\n"
            "sessionIdx = 1;\n"
            "launchSession();\n"
            "console.log(JSON.stringify(calls));\n"
        )
        r = subprocess.run(["node", "-e", harness], capture_output=True, text=True, check=True, timeout=20)
        calls = json.loads(r.stdout)
        self.assertEqual(len(calls), 2)
        for entry in calls:
            cmd = entry["cmd"]
            self.assertIsInstance(cmd, list)
            self.assertTrue(cmd and all(isinstance(arg, str) for arg in cmd))
            err = shell_login_option_error(cmd)
            self.assertIsNone(err, f"Greetd.launch rejected: {err}")
        self.assertIn("start-hyprland", " ".join(calls[0]["cmd"]))
        self.assertNotIn("%u", " ".join(calls[1]["cmd"]))

    def test_no_bytecode_or_archives(self):
        tracked = git_paths("ls-files", "-z")
        untracked = git_paths("ls-files", "--others", "--exclude-standard", "-z")
        bad: list[str] = []
        for rel in sorted(set(tracked) | set(untracked)):
            lower = rel.lower()
            parts = Path(rel).parts
            if "__pycache__" in parts or lower.endswith(BYTECODE_SUFFIXES):
                bad.append(f"bytecode: {rel}")
            elif is_archive(rel):
                bad.append(f"archive: {rel}")

        for path in ROOT.rglob("*"):
            if ".git" in path.parts:
                continue
            if path.name == "__pycache__" or path.name.lower().endswith(BYTECODE_SUFFIXES):
                bad.append(f"working-tree bytecode: {path.relative_to(ROOT)}")

        self.assertEqual(bad, [], "disallowed bytecode or archive files found:\n" + "\n".join(bad))


if __name__ == "__main__":
    unittest.main()
