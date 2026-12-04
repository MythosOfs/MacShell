import json
from pathlib import Path
import re
import subprocess
import unittest
from urllib.parse import unquote, urlparse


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
URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
QML_ASSET_RE = re.compile(r"\.(?:qml|js|frag|qsb)(?:[?#].*)?$")
SHELL_BIN_RE = re.compile(r"(?:/[^\s'\"]*/)?(?:ba|z|da|a|k)?sh$")
LOGIN_SHELL_RE = re.compile(
    r"(?:^|[\s'\"])(?:/[^\s'\"]*/)?(?:env\s+)?(?:ba|z|da|a|k)?sh\s+"
    r"(?:[^\s'\"|;&]+\s+)*(?:-[a-zA-Z]*l[a-zA-Z]*|--login)(?=[\s'\";|&]|$)"
)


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


class RepoInvariantsTest(unittest.TestCase):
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
                # Unquoted QML module import mentioning the other config
                self.assertNotRegex(
                    code,
                    rf'(?m)^\s*import\s+(?!["\'])[^\n]*\b{other_name}\b',
                    f"{rel} imports module {other_name}",
                )
                # Quoted local/relative QML/JS imports: resolve relative to the source file
                for m in QUOTED_IMPORT_RE.finditer(code):
                    imp = m.group(2).strip()
                    if imp.startswith("file:"):
                        resolved = Path(unquote(urlparse(imp).path)).resolve()
                        self.assertTrue(
                            is_within(resolved, src_resolved),
                            f"{rel} imports external file URL {imp!r} -> {resolved}",
                        )
                        continue
                    if URL_SCHEME_RE.match(imp):
                        continue
                    resolved = (path.parent / imp).resolve()
                    self.assertTrue(
                        is_within(resolved, src_resolved),
                        f"{rel} import {imp!r} resolves outside {src_dir.name} ({resolved})",
                    )
                # Quoted file URLs, absolute local paths, or relative paths to QML/JS/shader assets
                for m in QUOTED_STRING_RE.finditer(code):
                    lit = m.group(2).strip()
                    if not QML_ASSET_RE.search(lit):
                        continue
                    clean = re.split(r"[?#]", lit, maxsplit=1)[0]
                    if clean.startswith("file:"):
                        resolved = Path(unquote(urlparse(clean).path)).resolve()
                        self.assertTrue(
                            is_within(resolved, src_resolved),
                            f"{rel} file URL {lit!r} resolves outside {src_dir.name} ({resolved})",
                        )
                    elif URL_SCHEME_RE.match(clean):
                        continue
                    elif clean.startswith("/"):
                        if re.search(r"\+\s*$", code[: m.start()]):
                            continue
                        resolved = Path(clean).resolve()
                        self.assertTrue(
                            is_within(resolved, src_resolved),
                            f"{rel} absolute path {lit!r} resolves outside {src_dir.name} ({resolved})",
                        )
                    elif ".." in clean:
                        resolved = (path.parent / clean).resolve()
                        self.assertTrue(
                            is_within(resolved, src_resolved),
                            f"{rel} path {lit!r} resolves outside {src_dir.name} ({resolved})",
                        )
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
            joined = " ".join(cmd)
            self.assertNotRegex(
                joined,
                LOGIN_SHELL_RE,
                f"Greetd.launch must not wrap session in a login shell (-l/--login): {cmd!r}",
            )
            idx = 1 if len(cmd) >= 2 and Path(cmd[0]).name == "env" else 0
            if len(cmd) > idx + 1 and SHELL_BIN_RE.fullmatch(cmd[idx]):
                for flag in cmd[idx + 1 :]:
                    if flag == "--" or not flag.startswith("-"):
                        break
                    self.assertNotRegex(
                        flag,
                        r"^(?:-[a-zA-Z]*l[a-zA-Z]*|--login)$",
                        f"Greetd.launch must not invoke login shell flag: {cmd!r}",
                    )
                    if re.fullmatch(r"-[a-zA-Z]*c", flag):
                        break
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
