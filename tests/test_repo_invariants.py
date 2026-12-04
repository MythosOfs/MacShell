import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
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
QUOTED_IMPORT_RE = re.compile(r'(?m)^\s*import\s+(["\'])((?:\\.|[^\\])*?)\1')
QUOTED_STRING_RE = re.compile(r'(["\'])((?:\\.|[^\\])*?)\1')
SINGLE_LITERAL_RE = re.compile(r'^\s*(?:"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\')\s*$')
RESOLVED_URL_LITERAL_RE = re.compile(
    r'^\s*Qt\.resolvedUrl\s*\(\s*(?:"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\')\s*\)\s*$'
)
QML_ASSET_RE = re.compile(r"\.(?:qml|js|frag|qsb)(?:[?#].*)?$", re.IGNORECASE)
SHELL_NAMES = frozenset({"sh", "bash", "zsh", "dash", "ash", "ksh"})

# Explicit allowlist for imperative `.source =` on non-Loader Image items (wallpaper & album cover art):
IMPERATIVE_IMAGE_SOURCE_ALLOWLIST = frozenset({
    ("MacShell/MacDock.qml", "wpShown"),
    ("MacLock/LockScreen.qml", "cur"),
    ("MacLock/LockScreen.qml", "(coverIdx === 0 ? coverB : coverA)"),
})

# Explicit allowlist for MacShell/MacWidgets.qml's own `Scope { id: root; function setSource(id, src) }` image-widget setter:
# Strictly requires receiver `root` (verified to be the Scope declaring `function setSource`), NOT any Loader object.
WIDGET_SETSOURCE_FILE = "MacShell/MacWidgets.qml"
WIDGET_SETSOURCE_RECEIVER = "root"

QML_INTERCEPTOR_CPP = r"""
#include <QCoreApplication>
#include <QGuiApplication>
#include <QQmlAbstractUrlInterceptor>
#include <QQmlComponent>
#include <QQmlEngine>
#include <QUrl>
#include <cstdio>
#include <memory>

class AuditInterceptor : public QQmlAbstractUrlInterceptor {
public:
    QString currentFile;
    QUrl intercept(const QUrl &url, DataType type) override {
        QByteArray f = currentFile.toUtf8();
        QByteArray u = url.toString().toUtf8();
        std::printf("URL\t%s\t%d\t%s\n", f.constData(), static_cast<int>(type), u.constData());
        std::fflush(stdout);
        return url;
    }
};

int main(int argc, char **argv) {
    QGuiApplication app(argc, argv);
    QQmlEngine engine;
    AuditInterceptor interceptor;
    engine.addUrlInterceptor(&interceptor);
    QStringList files;
    for (int i = 1; i < argc; ++i) {
        QString a = QString::fromLocal8Bit(argv[i]);
        if (a == "-I" && i + 1 < argc) {
            engine.addImportPath(QString::fromLocal8Bit(argv[++i]));
        } else {
            files.append(a);
        }
    }
    for (const QString &path : files) {
        interceptor.currentFile = path;
        QQmlComponent comp(&engine, QUrl::fromLocalFile(path));
        if (comp.status() == QQmlComponent::Ready) {
            std::unique_ptr<QObject> obj(comp.create());
            QCoreApplication::processEvents();
        }
        engine.clearComponentCache();
    }
    return 0;
}
"""


def strip_qml_comments(src: str) -> str:
    return CODE_TOKEN_RE.sub(
        lambda m: "" if m.group(0).startswith(("//", "/*")) else m.group(0),
        src,
    )


def decode_qml_string(raw: str) -> str:
    """Decode JS/QML string-literal escape sequences (\\uXXXX, \\u{...}, \\xXX, etc.) before QUrl resolution."""
    out: list[str] = []
    i = 0
    n = len(raw)
    simple = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "v": "\v", "\\": "\\", "'": "'", '"': '"', "0": "\0"}
    while i < n:
        ch = raw[i]
        if ch != "\\" or i + 1 >= n:
            out.append(ch)
            i += 1
            continue
        nxt = raw[i + 1]
        if nxt == "u":
            if i + 2 < n and raw[i + 2] == "{":
                end = raw.find("}", i + 3)
                if end > i + 3:
                    try:
                        out.append(chr(int(raw[i + 3 : end], 16)))
                        i = end + 1
                        continue
                    except ValueError:
                        pass
            elif i + 6 <= n:
                try:
                    out.append(chr(int(raw[i + 2 : i + 6], 16)))
                    i += 6
                    continue
                except ValueError:
                    pass
        elif nxt == "x" and i + 4 <= n:
            try:
                out.append(chr(int(raw[i + 2 : i + 4], 16)))
                i += 4
                continue
            except ValueError:
                pass
        elif nxt in simple:
            out.append(simple[nxt])
            i += 2
            continue
        out.append(nxt)
        i += 2
    return "".join(out)


def git_paths(*args: str) -> list[str]:
    out = subprocess.check_output(["git", "-C", str(ROOT), *args])
    return [p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p]


def is_archive(rel_path: str) -> bool:
    lower = rel_path.lower()
    return lower.endswith(ARCHIVE_SUFFIXES) or bool(TAR_VARIANT_RE.search(lower))


def is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def resolve_qml_url(source_file: Path, raw: str) -> tuple[str, Path | None]:
    """Resolve a decoded QML URL/path relative to source_file using Qt's QUrl::resolved semantics."""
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


def split_shell_semicolons(script: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    n = len(script)
    while i < n:
        ch = script[i]
        if quote == "'":
            buf.append(ch)
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote == '"':
            if ch == "\\" and i + 1 < n:
                buf.append(script[i : i + 2])
                i += 2
                continue
            buf.append(ch)
            if ch == '"':
                quote = None
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            buf.append(script[i : i + 2])
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == ";":
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    seg = "".join(buf).strip()
    if seg:
        parts.append(seg)
    return parts


def verify_exec_argv(argv: list[str], expected_exec: str, depth: int = 0) -> str | None:
    """Recursively unwrap exec / env (incl. env -S) / nested shells and enforce no login flags & allowed target."""
    if depth > 8:
        return f"excessive command nesting: {argv!r}"
    if not argv:
        return "empty command"

    i = 0
    while i < len(argv) and argv[i] == "exec":
        i += 1
    argv = argv[i:]
    if not argv:
        return "bare exec without program"

    # Unwrap `env`, including `-S` / `--split-string`
    if Path(argv[0]).name == "env":
        j = 1
        while j < len(argv):
            tok = argv[j]
            if tok == "--":
                j += 1
                break
            if tok in ("-S", "--split-string"):
                if j + 1 >= len(argv):
                    return f"env {tok} missing operand"
                try:
                    expanded = shlex.split(argv[j + 1])
                except ValueError as err:
                    return f"unparseable env -S operand: {err}"
                return verify_exec_argv(expanded + argv[j + 2 :], expected_exec, depth + 1)
            if tok.startswith("--split-string="):
                try:
                    expanded = shlex.split(tok.split("=", 1)[1])
                except ValueError as err:
                    return f"unparseable env --split-string operand: {err}"
                return verify_exec_argv(expanded + argv[j + 1 :], expected_exec, depth + 1)
            if tok.startswith("-S") and len(tok) > 2:
                try:
                    expanded = shlex.split(tok[2:])
                except ValueError as err:
                    return f"unparseable env -S operand: {err}"
                return verify_exec_argv(expanded + argv[j + 1 :], expected_exec, depth + 1)
            if tok in ("-u", "--unset", "-C", "--chdir"):
                j += 2
                continue
            if tok.startswith("-") or ("=" in tok and not tok.startswith("/")):
                j += 1
                continue
            break
        return verify_exec_argv(argv[j:], expected_exec, depth + 1)

    exe = Path(argv[0]).name
    if exe in SHELL_NAMES:
        # Reject any login option before `-c` / operand, and recursively inspect `-c` script
        j = 1
        cmd_script: str | None = None
        while j < len(argv):
            tok = argv[j]
            if tok in ("--", "-") or not tok.startswith("-"):
                break
            if tok == "--login":
                return f"login shell option '--login' in {argv!r}"
            if tok.startswith("--"):
                j += 1
                continue
            flags = tok[1:]
            if "l" in flags:
                return f"login shell option '{tok}' in {argv!r}"
            if "o" in flags:
                if j + 1 < len(argv) and argv[j + 1] == "login":
                    return f"login shell option '-o login' in {argv!r}"
                j += 2
                continue
            if "c" in flags:
                if j + 1 >= len(argv):
                    return f"shell -c missing command operand in {argv!r}"
                cmd_script = argv[j + 1]
                break
            j += 1
        if cmd_script is not None:
            for stmt in split_shell_semicolons(cmd_script):
                try:
                    sub_argv = shlex.split(stmt)
                except ValueError as err:
                    return f"unparseable nested shell command {stmt!r}: {err}"
                err = verify_exec_argv(sub_argv, expected_exec, depth + 1)
                if err:
                    return err
            return f"unexpected nested shell wrapper {argv!r} (expected direct exec of {expected_exec!r})"
        return f"unexpected shell invocation {argv!r}"

    if argv[0] != expected_exec:
        return f"unexpected session executable {argv[0]!r} (expected {expected_exec!r}) in {argv!r}"
    return None


def verify_greeter_launch_allowlist(cmd: list[str], expected_exec: str) -> str | None:
    """Strict allowlist for Greetd.launch: exact `sh -c '<mkdir>; exec <session> >>log 2>&1'` wrapper."""
    if not cmd or not all(isinstance(a, str) for a in cmd):
        return f"invalid Greetd.launch cmd: {cmd!r}"
    if len(cmd) == 1:
        try:
            outer = shlex.split(cmd[0])
        except ValueError as err:
            return f"unparseable Greetd.launch string {cmd[0]!r}: {err}"
    else:
        outer = list(cmd)

    # First check outer executable itself (catches env -S / login shells directly)
    if len(outer) != 3 or Path(outer[0]).name != "sh" or outer[1] != "-c":
        err = verify_exec_argv(outer, expected_exec)
        return err or f"Greetd.launch outer wrapper does not match allowlisted ['sh', '-c', '<inner>']: {outer!r}"

    stmts = split_shell_semicolons(outer[2])
    if not stmts:
        return f"empty inner script in Greetd.launch: {outer!r}"

    idx = 0
    if stmts[0] == 'mkdir -p "$HOME/.cache" 2>/dev/null':
        idx = 1
    if idx != len(stmts) - 1:
        return f"unexpected statements in Greetd.launch wrapper: {stmts!r}"

    final_stmt = stmts[idx]
    log_redir = '>>"$HOME/.cache/macshell-session.log" 2>&1'
    if not final_stmt.startswith("exec ") or not final_stmt.endswith(log_redir):
        return f"Greetd.launch final statement outside allowlist: {final_stmt!r}"

    session_part = final_stmt[len("exec ") : -len(log_redir)].strip()
    if any(op in session_part for op in ("&&", "||", "|", "`", "$(")):
        return f"disallowed shell metacharacters in session command: {session_part!r}"
    try:
        session_argv = shlex.split(session_part)
    except ValueError as err:
        return f"unparseable session command {session_part!r}: {err}"
    return verify_exec_argv(session_argv, expected_exec)


def build_qml_stubs(stubs_dir: Path) -> None:
    qs = stubs_dir / "Quickshell"
    (qs / "Wayland").mkdir(parents=True)
    (qs / "Hyprland").mkdir(parents=True)
    (qs / "Io").mkdir(parents=True)
    (qs / "Widgets").mkdir(parents=True)
    (qs / "Services" / "Mpris").mkdir(parents=True)
    (qs / "Services" / "Notifications").mkdir(parents=True)
    (qs / "Services" / "Pipewire").mkdir(parents=True)
    (qs / "Services" / "SystemTray").mkdir(parents=True)
    (qs / "Services" / "UPower").mkdir(parents=True)
    (qs / "Services" / "Pam").mkdir(parents=True)
    (qs / "Services" / "Greetd").mkdir(parents=True)
    (qs / "qmldir").write_text(
        "module Quickshell\n"
        "singleton Quickshell 1.0 Quickshell.qml\n"
        "Scope 1.0 Scope.qml\n"
        "PanelWindow 1.0 PanelWindow.qml\n"
        "PopupWindow 1.0 PanelWindow.qml\n"
        "FloatingWindow 1.0 PanelWindow.qml\n"
        "Variants 1.0 Variants.qml\n"
        "LazyLoader 1.0 LazyLoader.qml\n"
        "Singleton 1.0 Scope.qml\n"
    )
    (qs / "Quickshell.qml").write_text(
        "pragma Singleton\nimport QtQuick\nQtObject { property var screens: []; property string shellDir: ''; function env(k) { return ''; } function execDetached(c) {} }\n"
    )
    (qs / "Scope.qml").write_text("import QtQuick\nItem {}\n")
    (qs / "PanelWindow.qml").write_text("import QtQuick\nItem { property var screen: null; property color color: 'transparent' }\n")
    (qs / "Variants.qml").write_text("import QtQuick\nItem { property var model: []; default property Component delegate }\n")
    (qs / "LazyLoader.qml").write_text("import QtQuick\nItem { property bool active: false; property Component component; property var item: null }\n")
    (qs / "Io" / "qmldir").write_text(
        "module Quickshell.Io\nProcess 1.0 Stub.qml\nFileView 1.0 Stub.qml\nIpcHandler 1.0 Stub.qml\nStdioCollector 1.0 Stub.qml\nSplitParser 1.0 Stub.qml\n"
    )
    (qs / "Io" / "Stub.qml").write_text("import QtQuick\nQtObject { property var command: []; property bool running: false; property string path: ''; property string target: '' }\n")
    for sub in ("Wayland", "Hyprland", "Widgets", "Services/Mpris", "Services/Notifications",
                "Services/Pipewire", "Services/SystemTray", "Services/UPower", "Services/Pam", "Services/Greetd"):
        mod = "Quickshell." + sub.replace("/", ".")
        (qs / sub / "qmldir").write_text(f"module {mod}\n")


def run_qt_url_interceptor_audit(configs: list[tuple[Path, list[Path]]]) -> list[tuple[Path, Path, int, str]]:
    """Stage A (authoritative runtime): load every QML file via QQmlEngine::addUrlInterceptor offscreen."""
    with tempfile.TemporaryDirectory(prefix="qml-audit-") as td_str:
        td = Path(td_str)
        cpp = td / "qml_url_audit.cpp"
        bin_path = td / "qml_url_audit"
        cpp.write_text(QML_INTERCEPTOR_CPP, encoding="utf-8")

        pkg = subprocess.run(
            ["pkg-config", "--cflags", "--libs", "Qt6Quick", "Qt6Qml"],
            capture_output=True,
            text=True,
            check=True,
            timeout=20,
        )
        flags = shlex.split(pkg.stdout)
        subprocess.run(
            ["g++", "-std=c++17", "-fPIC", "-O1", str(cpp), "-o", str(bin_path), *flags],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        stubs = td / "stubs"
        build_qml_stubs(stubs)
        td_resolved = td.resolve()
        env = {
            "PATH": "/usr/lib/qt6/bin:/usr/bin:/bin",
            "HOME": str(td),
            "XDG_RUNTIME_DIR": str(td),
            "QT_QPA_PLATFORM": "offscreen",
            "QT_QUICK_BACKEND": "software",
            "QML_DISABLE_DISK_CACHE": "1",
        }

        violations: list[tuple[Path, Path, int, str]] = []
        for cfg_dir, qml_files in configs:
            if not qml_files:
                continue
            cfg_resolved = cfg_dir.resolve()
            r = subprocess.run(
                [str(bin_path), "-I", str(stubs), *[str(p.resolve()) for p in qml_files]],
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if r.returncode != 0:
                raise AssertionError(f"qml_url_audit failed (rc={r.returncode}): {r.stderr[:400]}")
            for line in r.stdout.splitlines():
                if not line.startswith("URL\t"):
                    continue
                parts = line.split("\t", 3)
                if len(parts) != 4:
                    continue
                _, src_s, dtype_s, url_s = parts
                dtype = int(dtype_s)
                parsed = urlparse(url_s)
                scheme = parsed.scheme.lower()
                if scheme != "file":
                    continue
                target = Path(unquote(parsed.path)).resolve()
                # Allow system Qt libraries, temporary probe/stub dir, and files inside the same config tree
                if any(
                    is_within(target, allowed)
                    for allowed in (cfg_resolved, td_resolved, Path("/usr"), Path("/lib"), Path("/lib64"))
                ):
                    continue
                violations.append((Path(src_s), target, dtype, url_s))
        return violations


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
        raw_escaped = m.group(1) if m.group(1) is not None else m.group(2)
        decoded = decode_qml_string(raw_escaped)
        self.assert_allowed_qml_url(source_file, decoded, src_resolved, label)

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

        # --- Stage A: Authoritative runtime Qt6 QQmlEngine URL-interceptor audit ---
        runtime_configs = [
            (cfg_dir, sorted(p for p in cfg_dir.rglob("*.qml") if not p.is_symlink()))
            for cfg_dir in (shell_dir, lock_dir)
        ]
        runtime_violations = run_qt_url_interceptor_audit(runtime_configs)
        self.assertEqual(
            runtime_violations,
            [],
            "QQmlEngine URL interceptor observed external local URL(s):\n"
            + "\n".join(f"  {src} -> {url} (resolved {tgt}, dtype={dt})" for src, tgt, dt, url in runtime_violations),
        )

        # --- Stage B: Static deny-by-default audit (catches dormant/uninstantiated paths & qmldir too) ---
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

                # Check qmldir files for external type/script targets
                if path.name == "qmldir" and path.is_file():
                    for lineno, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                        line = raw_line.split("#", 1)[0].strip()
                        if not line:
                            continue
                        toks = line.split()
                        if toks[0] in ("module", "classname", "plugin", "optional", "typeinfo", "depends", "import", "prefer", "designersupported"):
                            continue
                        target_tok = toks[-1]
                        self.assert_allowed_qml_url(path, target_tok, src_resolved, f"{rel}:{lineno} qmldir")
                    continue

                if path.suffix not in (".qml", ".js"):
                    continue

                code = strip_qml_comments(path.read_text(encoding="utf-8"))

                # 1. Unquoted QML module import mentioning the other config
                self.assertNotRegex(
                    code,
                    rf'(?m)^\s*import\s+(?!["\'])[^\n]*\b{other_name}\b',
                    f"{rel} imports module {other_name}",
                )

                # 2. Quoted local/relative QML/JS imports (decoded + QUrl::resolved)
                for m in QUOTED_IMPORT_RE.finditer(code):
                    self.assert_allowed_qml_url(
                        path, decode_qml_string(m.group(2)).strip(), src_resolved, f"{rel} import"
                    )

                # 3. Deny-by-default on Loader, LazyLoader, and derived inline Loader types (`component X: Loader`)
                loader_types = {"Loader", "LazyLoader"}
                for dm in re.finditer(r"\bcomponent\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(Loader|LazyLoader)\b", code):
                    loader_types.add(dm.group(1))
                loader_re = re.compile(r"\b(?:" + "|".join(sorted(loader_types)) + r")\s*\{")
                for m in loader_re.finditer(code):
                    brace = code.index("{", m.start())
                    block, _ = extract_balanced(code, brace, "{", "}")
                    direct = direct_block_props(block)
                    for sm in re.finditer(r"(?m)(?:^|[;\n{])\s*source\s*:\s*([^\n;}]+)", direct):
                        self.assert_literal_component_source(
                            path, sm.group(1), src_resolved, f"{rel} Loader.source"
                        )

                # 4. Deny-by-default on `Binding { ... property: "source" ... value: <expr> }`
                for m in re.finditer(r"\bBinding\s*\{", code):
                    brace = code.index("{", m.start())
                    block, _ = extract_balanced(code, brace, "{", "}")
                    direct = direct_block_props(block)
                    pm = re.search(r'(?m)(?:^|[;\n{])\s*property\s*:\s*(["\'])((?:\\.|[^\\])*?)\1', direct)
                    if pm and decode_qml_string(pm.group(2)) == "source":
                        vm = re.search(r"(?m)(?:^|[;\n{])\s*value\s*:\s*([^\n;}]+)", direct)
                        self.assertIsNotNone(vm, f"{rel} Binding on 'source' missing value")
                        self.assert_literal_component_source(
                            path, vm.group(1), src_resolved, f"{rel} Binding(source)"
                        )

                # 5. Deny-by-default on imperative `<obj>.source = <rhs>` (except allowlisted Image items / empty "")
                for m in re.finditer(r"([A-Za-z0-9_.)]+)\s*\.\s*source\s*=\s*([^;}\n]+)", code):
                    recv = m.group(1).strip()
                    rhs = m.group(2).strip()
                    if rhs in ('""', "''"):
                        continue
                    # Preserve `(coverIdx === 0 ? coverB : coverA)` ternary receiver form
                    if recv.endswith(")"):
                        line_start = code.rfind("\n", 0, m.start()) + 1
                        recv = code[line_start : m.start() + len(m.group(1))].strip()
                    if (rel_str, recv) in IMPERATIVE_IMAGE_SOURCE_ALLOWLIST:
                        continue
                    self.assert_literal_component_source(
                        path, rhs, src_resolved, f"{rel} {recv}.source ="
                    )

                # 6. Deny-by-default on Qt.createComponent / Qt.createQmlObject / .setSource
                has_widget_root_setsource = (
                    rel_str == WIDGET_SETSOURCE_FILE
                    and bool(re.search(r"\bScope\s*\{\s*id\s*:\s*root\b", code))
                    and bool(re.search(r"\bfunction\s+setSource\s*\(", code))
                )
                for m in re.finditer(r"(?:([A-Za-z_][A-Za-z0-9_]*)\s*\.\s*)?\b(?:Qt\.(createComponent|createQmlObject)|(setSource))\s*\(", code):
                    recv = m.group(1) or ""
                    call_name = m.group(2) or m.group(3)
                    if re.search(r"\bfunction\s+$", code[: m.start()]):
                        continue
                    if call_name == "setSource" and has_widget_root_setsource and recv == WIDGET_SETSOURCE_RECEIVER:
                        continue
                    paren = code.index("(", m.start())
                    arg_block, _ = extract_balanced(code, paren, "(", ")")
                    first_arg = first_call_arg(arg_block[1:-1])
                    self.assert_literal_component_source(
                        path, first_arg, src_resolved, f"{rel} {recv + '.' if recv else ''}{call_name}()"
                    )

                # 7. Any quoted string literal referencing a QML/JS/shader asset (decoded + percent-decoded)
                for m in QUOTED_STRING_RE.finditer(code):
                    lit = decode_qml_string(m.group(2)).strip()
                    if not QML_ASSET_RE.search(unquote(lit)):
                        continue
                    if lit.startswith("/") and re.search(r"\+\s*$", code[: m.start()]):
                        continue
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
        for entry, expected in zip(calls, ("start-hyprland", "/usr/bin/sway")):
            err = verify_greeter_launch_allowlist(entry["cmd"], expected)
            self.assertIsNone(err, f"Greetd.launch rejected: {err}")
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
