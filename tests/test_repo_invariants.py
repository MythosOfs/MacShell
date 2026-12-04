from pathlib import Path
import re
import subprocess
import unittest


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


class RepoInvariantsTest(unittest.TestCase):
    def test_version_files_match(self):
        version = (ROOT / "MacShell" / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(version, SEMVER_RE, f"invalid MacShell/VERSION: {version!r}")

        about = (ROOT / "MacShell" / "AboutApp.qml").read_text(encoding="utf-8")
        labels = re.findall(r"MacShell (\d+(?:\.\d+)+)", about)
        self.assertTrue(labels, "MacShell/AboutApp.qml missing 'MacShell <version>' string")
        for found in labels:
            self.assertEqual(
                found,
                version,
                f"MacShell/AboutApp.qml label ({found}) != MacShell/VERSION ({version})",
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
                        resolved == other_resolved or other_resolved in resolved.parents,
                        f"symlink resolves into {other_name}: {rel} -> {target}",
                    )
                    self.assertTrue(
                        resolved == src_resolved or src_resolved in resolved.parents,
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
                self.assertNotRegex(
                    code,
                    rf"(?m)^\s*import\s+[^\n]*\b{other_name}\b",
                    f"{rel} imports from {other_name}",
                )
                self.assertNotRegex(
                    code,
                    r'(?m)^\s*import\s+["\']?\.\.(?:/|["\'\s]|$)',
                    f"{rel} imports QML/JS from parent directory",
                )
                self.assertNotRegex(
                    code,
                    rf"\.\./{other_name}\b",
                    f"{rel} references ../{other_name}",
                )
                self.assertNotRegex(
                    code,
                    r"\.\./[^\s\"']+\.(?:qml|js|frag|qsb)\b",
                    f"{rel} references QML/JS/shader outside {src_dir.name}",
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
        for match in re.finditer(r"Greetd\.launch\s*\(([\s\S]*?)\);", greeter):
            call = match.group(1)
            self.assertNotRegex(
                call,
                r"\b(?:ba|z|da)?sh\s+-[a-zA-Z]*l",
                f"Greetd.launch must not wrap session in a login shell (-l): {call}",
            )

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
