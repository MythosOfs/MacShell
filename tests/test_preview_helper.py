"""Native Quick Look preview helper: build, parity with spotlight_search_core.read_preview, security, sanitizers."""
import importlib.util
import json
import os
import pathlib
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "MacShell" / "assets" / "preview_helper.c"
BUILD = ROOT / "scripts" / "build-preview-helper.sh"
CORE_PATH = ROOT / "MacShell" / "assets" / "spotlight_search_core.py"


def load_core():
    spec = importlib.util.spec_from_file_location("preview_core_ref", CORE_PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod


core = load_core()


def compile_cmd(cc, out, sanitize=False):
    cmd = [cc, "-std=c99", "-Wall", "-Wextra", "-Werror"]
    if sanitize:
        cmd += ["-O1", "-g", "-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
    else:
        cmd += ["-O2"]
    cmd += ["-o", str(out), str(SRC)]
    return cmd


class PreviewHelperBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.TemporaryDirectory(prefix="macshell-preview-test-")
        cls.tmp = pathlib.Path(cls.td.name)
        cc = shutil.which(os.environ.get("CC", "cc")) or shutil.which("gcc") or shutil.which("clang")
        if not cc:
            raise unittest.SkipTest("no C compiler available")
        cls.cc = cc
        cls.prefix = cls.tmp / "prefix"
        cp = subprocess.run(
            ["bash", str(BUILD), "--prefix", str(cls.prefix), "--cc", cc],
            capture_output=True, text=True, timeout=60,
        )
        if cp.returncode != 0:
            raise AssertionError(f"build-preview-helper.sh failed:\n{cp.stdout}\n{cp.stderr}")
        cls.helper = cls.prefix / "macshell-preview"
        assert cls.helper.is_file() and os.access(cls.helper, os.X_OK), cls.helper
        cls.asan = cls.tmp / "macshell-preview-asan"
        cp = subprocess.run(compile_cmd(cc, cls.asan, sanitize=True), capture_output=True, text=True, timeout=60)
        cls.asan_ok = cp.returncode == 0
        cls.asan_err = cp.stderr

    @classmethod
    def tearDownClass(cls):
        cls.td.cleanup()

    def run_helper(self, path, *args, binary=None, cwd=None):
        exe = str(binary or self.helper)
        cp = subprocess.run(
            [exe, "preview", str(path), *[str(a) for a in args]],
            capture_output=True, text=True, timeout=8, cwd=cwd,
        )
        self.assertEqual(cp.returncode, 0, f"helper rc={cp.returncode} stderr={cp.stderr!r}")
        self.assertEqual(cp.stderr, "", f"helper wrote stderr: {cp.stderr!r}")
        return cp.stdout

    def ref_json(self, path, max_chars=None):
        if max_chars is None:
            res = core.read_preview(str(path))
        else:
            res = core.read_preview(str(path), max_chars=max_chars)
        return core.dumps(res), res

    def assert_parity(self, path, *args, max_chars=None, binary=None, cwd=None):
        raw = self.run_helper(path, *args, binary=binary, cwd=cwd)
        ref_raw, ref = self.ref_json(path, max_chars=max_chars)
        self.assertEqual(json.loads(raw), ref, f"JSON value differs for {path}: {raw!r} vs {ref_raw!r}")
        self.assertEqual(raw, ref_raw, f"JSON bytes differ for {path}: {raw!r} vs {ref_raw!r}")
        return json.loads(raw), raw


class BuildAndCliTest(PreviewHelperBase):
    def test_build_script_is_executable_and_idempotent(self):
        self.assertTrue(os.access(BUILD, os.X_OK))
        cp = subprocess.run(["bash", str(BUILD), "--help"], capture_output=True, text=True, timeout=10)
        self.assertEqual(cp.returncode, 0)
        self.assertIn("macshell-preview", cp.stdout)
        cp = subprocess.run(["bash", str(BUILD), "--prefix", str(self.prefix), "--cc", self.cc],
                            capture_output=True, text=True, timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertTrue(self.helper.is_file())

    def test_missing_compiler_is_reported_not_ignored(self):
        cp = subprocess.run(["bash", str(BUILD), "--prefix", str(self.tmp / "nocc"), "--cc", "/nonexistent/cc"],
                            capture_output=True, text=True, timeout=10)
        self.assertNotEqual(cp.returncode, 0)
        self.assertIn("compiler", cp.stderr.lower())

    def test_usage_and_cli(self):
        cp = subprocess.run([str(self.helper)], capture_output=True, text=True, timeout=5)
        self.assertEqual(cp.returncode, 2)
        cp = subprocess.run([str(self.helper), "preview"], capture_output=True, text=True, timeout=5)
        self.assertEqual(cp.returncode, 2)
        p = self.tmp / "cli.txt"
        p.write_text("cli", encoding="utf-8")
        raw = self.run_helper(p)
        self.assertTrue(json.loads(raw)["ok"])
        # invalid --max-chars falls back to the default 24 000, like the QML client
        big = self.tmp / "cli-big.txt"
        big.write_text("a" * 30000, encoding="utf-8")
        data = json.loads(self.run_helper(big, "--max-chars", "abc"))
        self.assertEqual(len(data["text"]), 24000)
        self.assertTrue(data["truncated"])


class ParityTest(PreviewHelperBase):
    def test_text_utf8_controls_and_json_escaping(self):
        p = self.tmp / "escapes.txt"
        text = 'hello äöü ß 😀 "quotes" \\ slash\nline2\t\x01\x1f\x7f\r\b\f/end'
        p.write_text(text, encoding="utf-8")
        data, raw = self.assert_parity(p)
        self.assertEqual(data["kind"], "text")
        self.assertFalse(data["truncated"])
        self.assertEqual(data["text"], text)
        self.assertTrue(raw.isascii(), "JSON output must be pure ASCII")
        for token in ("\\u00e4", "\\u00f6", "\\u00fc", "\\ud83d\\ude00", '\\"', "\\\\", "\\u0001", "\\u007f", "\\n", "\\t"):
            self.assertIn(token, raw)

    def test_text_size_thresholds_and_truncation(self):
        small = self.tmp / "small.txt"
        small.write_text("x" * 24000, encoding="utf-8")
        data, _ = self.assert_parity(small)
        self.assertEqual(len(data["text"]), 24000)
        self.assertFalse(data["truncated"])

        over = self.tmp / "over.txt"
        over.write_text("a" * 24001, encoding="utf-8")
        data, _ = self.assert_parity(over)
        self.assertEqual(len(data["text"]), 24000)
        self.assertTrue(data["truncated"])

        huge = self.tmp / "huge.txt"
        huge.write_text("b" * 70000, encoding="utf-8")
        data, _ = self.assert_parity(huge)
        self.assertEqual(len(data["text"]), 24000)
        self.assertTrue(data["truncated"])
        self.assertEqual(data["size"], 70000)

        data, _ = self.assert_parity(huge, "--max-chars", "65536", max_chars=65536)
        self.assertEqual(len(data["text"]), 65536)
        self.assertTrue(data["truncated"])

        # client clamps maxChars to 64..65536
        data, _ = self.assert_parity(huge, "--max-chars", "10", max_chars=64)
        self.assertEqual(len(data["text"]), 64)
        data, _ = self.assert_parity(huge, "--max-chars", "999999", max_chars=65536)
        self.assertEqual(len(data["text"]), 65536)

    def test_utf8_codepoint_truncation(self):
        p = self.tmp / "emoji.txt"
        p.write_text("😀" * 100, encoding="utf-8")
        # read_preview reads max_chars*2 bytes, then counts decoded characters: 128 bytes = 32 emoji here.
        data, _ = self.assert_parity(p, "--max-chars", "64", max_chars=64)
        self.assertEqual(len(data["text"]), 32)
        self.assertNotIn("\ufffd", data["text"])
        self.assertTrue(data["truncated"])

    def test_invalid_utf8_replacement_matches_python(self):
        p = self.tmp / "invalid.txt"
        p.write_bytes(b"ok \xff \xc3\x28 \xe2\x82 \xf0\x9f\x98 end")
        data, _ = self.assert_parity(p)
        self.assertIn("\ufffd", data["text"])

    def test_integer_mtime_json_matches_python_repr(self):
        p = self.tmp / "mtime.txt"
        p.write_text("clock", encoding="utf-8")
        for sec, nsec in ((1735689600, 0), (1735689600, 500000000), (1700000000, 0)):
            t = sec * 1_000_000_000 + nsec
            os.utime(p, ns=(t, t))
            data, raw = self.assert_parity(p)
            expected = core.dumps(core.read_preview(str(p)))
            self.assertEqual(raw, expected)
            self.assertIn(f'"mtime":{repr(sec + nsec / 1e9)}', raw)

    def test_empty_file(self):
        p = self.tmp / "empty.txt"
        p.write_text("", encoding="utf-8")
        data, _ = self.assert_parity(p)
        self.assertEqual(data["text"], "")
        self.assertFalse(data["truncated"])

    def test_binary_nul_fallback_and_prefix_rule(self):
        p = self.tmp / "binary.txt"
        p.write_bytes(b"abc\x00def")
        data, _ = self.assert_parity(p)
        self.assertEqual(data["kind"], "file")
        self.assertEqual(data["text"], "")

        # >=64 non-space bytes before NUL are previewed as text
        p64 = self.tmp / "prefix64.txt"
        p64.write_bytes(b"A" * 64 + b"\x00" + b"B" * 10)
        data, _ = self.assert_parity(p64)
        self.assertEqual(data["kind"], "text")
        self.assertEqual(data["text"], "A" * 64)
        self.assertFalse(data["truncated"])

        # whitespace-only prefix before NUL falls back to a file card
        pws = self.tmp / "space64.txt"
        pws.write_bytes(b" " * 64 + b"\x00data")
        data, _ = self.assert_parity(pws)
        self.assertEqual(data["kind"], "file")
        self.assertEqual(data["text"], "")

    def test_extension_rules(self):
        # no extension and >64 KiB -> file card
        noext = self.tmp / "noext"
        noext.write_text("z" * 70000, encoding="utf-8")
        data, _ = self.assert_parity(noext)
        self.assertEqual(data["kind"], "file")
        self.assertEqual(data["text"], "")

        # text extension >64 KiB is still read/truncated; extension comparison is case-insensitive
        upper = self.tmp / "UPPER.TXT"
        upper.write_text("q" * 70000, encoding="utf-8")
        data, _ = self.assert_parity(upper)
        self.assertEqual(data["kind"], "text")
        self.assertTrue(data["truncated"])

        # dotfile name has no extension: small file still previews via size condition
        dot = self.tmp / ".bashrc"
        dot.write_text("export X=1\n", encoding="utf-8")
        data, _ = self.assert_parity(dot)
        self.assertEqual(data["kind"], "text")
        self.assertEqual(data["text"], "export X=1\n")

    def test_directory_listing(self):
        d = self.tmp / "dirlist"
        d.mkdir()
        for name in ("z.txt", "a.txt", "m.txt", ".hidden", "b.txt"):
            (d / name).write_text(name, encoding="utf-8")
        data, _ = self.assert_parity(d)
        self.assertEqual(data["kind"], "dir")
        self.assertEqual(data["count"], 4)
        self.assertEqual(data["text"], "a.txt\nb.txt\nm.txt\nz.txt")

        d2 = self.tmp / "dir16"
        d2.mkdir()
        for i in range(25):
            (d2 / f"f{i:02d}.txt").write_text("x", encoding="utf-8")
        data, _ = self.assert_parity(d2)
        self.assertEqual(data["count"], 16)
        self.assertEqual(data["text"].split("\n"), [f"f{i:02d}.txt" for i in range(16)])

        empty = self.tmp / "empty-dir"
        empty.mkdir()
        data, _ = self.assert_parity(empty)
        self.assertEqual(data["text"], "")
        self.assertEqual(data["count"], 0)

    def test_pdf_fallback_and_no_shell_injection(self):
        pdf = self.tmp / "broken.pdf"
        pdf.write_bytes(b"not a pdf")
        data, _ = self.assert_parity(pdf)
        self.assertEqual(data["kind"], "pdf")
        self.assertEqual(data["text"], "")
        self.assertEqual(data["size"], 9)
        self.assertEqual("truncated" in data, shutil.which("pdftotext") is not None)

        marker = self.tmp / "pwned"
        evil = self.tmp / "evil;touch pwned.pdf"
        evil.write_bytes(b"not a pdf")
        cp = subprocess.run([str(self.helper), "preview", str(evil)], capture_output=True, text=True, timeout=8)
        self.assertEqual(cp.returncode, 0)
        self.assertFalse(marker.exists(), "PDF helper must not spawn through a shell")

    def test_path_starting_with_dash_after_preview_verb(self):
        p = self.tmp / "-dash.txt"
        p.write_text("dash", encoding="utf-8")
        raw = self.run_helper("-dash.txt", cwd=self.tmp)
        self.assertEqual(json.loads(raw)["text"], "dash")

    def test_missing_and_system_files(self):
        data, _ = self.assert_parity(self.tmp / "does-not-exist.txt")
        self.assertEqual(data, {"ok": False, "error": "missing"})

        data, _ = self.assert_parity("/etc/passwd")
        self.assertEqual(data, {"ok": False, "error": "forbidden"})
        data, _ = self.assert_parity("/proc/self/status")
        self.assertEqual(data, {"ok": False, "error": "forbidden"})
        # missing inside a forbidden prefix is still "missing": lstat fails before containment
        data, _ = self.assert_parity("/etc/macshell-definitely-missing-preview-file")
        self.assertEqual(data, {"ok": False, "error": "missing"})

    def test_fifo_and_socket_do_not_block(self):
        fifo = self.tmp / "pipe.txt"
        os.mkfifo(fifo)
        data, _ = self.assert_parity(fifo)
        self.assertEqual(data["kind"], "file")
        self.assertEqual(data["size"], 0)
        self.assertEqual(data["text"], "")

        sock_path = self.tmp / "sock.txt"
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.bind(str(sock_path))
            data, _ = self.assert_parity(sock_path)
        finally:
            s.close()
        self.assertEqual(data["kind"], "file")
        self.assertEqual(data["size"], 0)
        self.assertEqual(data["text"], "")


class SecurityTest(PreviewHelperBase):
    def test_sensitive_directory_parts(self):
        home = self.tmp / "sechome"
        for part in (".ssh", ".gnupg", ".pki", ".aws", ".password-store", ".kube"):
            d = home / part
            d.mkdir(parents=True, exist_ok=True)
            f = d / "note.txt"
            f.write_text("secret", encoding="utf-8")
            data = json.loads(self.run_helper(f))
            self.assertEqual(data, {"ok": False, "error": "forbidden"}, f"{part} must be refused")
            _, ref = self.ref_json(f)
            self.assertEqual(data, ref)

    def test_sensitive_substrings(self):
        home = self.tmp / "subhome"
        for rel in (".local/share/keyrings/item.txt", ".mozilla/profile/prefs.txt",
                    ".config/chromium/Default/Login.txt", ".config/google-chrome/Default/Login.txt"):
            f = home / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("secret", encoding="utf-8")
            data = json.loads(self.run_helper(f))
            self.assertEqual(data, {"ok": False, "error": "forbidden"}, rel)

    def test_symlink_rules(self):
        d = self.tmp / "symlink-case"
        d.mkdir()
        target = d / "real.txt"
        target.write_text("hello", encoding="utf-8")
        link = d / "link.txt"
        link.symlink_to(target)
        data, _ = self.assert_parity(link)
        self.assertEqual(data, {"ok": False, "error": "forbidden"})

        dangling = d / "dangling.txt"
        dangling.symlink_to(d / "missing-target.txt")
        data, _ = self.assert_parity(dangling)
        self.assertEqual(data, {"ok": False, "error": "forbidden"})

        # parent symlink to a safe directory is resolved and allowed
        parent_target = d / "parent-target"
        parent_target.mkdir()
        (parent_target / "inside.txt").write_text("inside", encoding="utf-8")
        parent_link = d / "parent-link"
        parent_link.symlink_to(parent_target)
        data, _ = self.assert_parity(parent_link / "inside.txt")
        self.assertEqual(data["ok"], True)
        self.assertEqual(data["text"], "inside")

        # parent symlink escaping into /etc is refused after realpath
        etc_link = d / "etc-link"
        etc_link.symlink_to("/etc")
        data, _ = self.assert_parity(etc_link / "passwd")
        self.assertEqual(data, {"ok": False, "error": "forbidden"})

    def test_unreadable_file_falls_back_without_leaking_content(self):
        if os.geteuid() == 0:
            self.skipTest("root can read chmod 000 files")
        p = self.tmp / "unreadable.txt"
        p.write_text("secret", encoding="utf-8")
        p.chmod(0)
        try:
            data, _ = self.assert_parity(p)
        finally:
            p.chmod(stat.S_IRUSR | stat.S_IWUSR)
        self.assertEqual(data["kind"], "file")
        self.assertEqual(data["text"], "")


class SanitizerTest(PreviewHelperBase):
    def test_asan_ubsan_smoke(self):
        if not self.asan_ok:
            self.skipTest(f"sanitizer build unavailable: {self.asan_err[:400]}")
        cases = []
        text = self.tmp / "asan.txt"
        text.write_text('ä😀 " \\ \x01' + "x" * 100, encoding="utf-8")
        cases.append((text, []))
        big = self.tmp / "asan-big.txt"
        big.write_text("y" * 70000, encoding="utf-8")
        cases.append((big, ["--max-chars", "64"]))
        binary = self.tmp / "asan.bin"
        binary.write_bytes(b"A" * 64 + b"\x00" + b"B" * 100)
        cases.append((binary, []))
        d = self.tmp / "asan-dir"
        d.mkdir()
        (d / "x.txt").write_text("x", encoding="utf-8")
        cases.append((d, []))
        pdf = self.tmp / "asan.pdf"
        pdf.write_bytes(b"not a pdf")
        cases.append((pdf, []))
        cases.append((self.tmp / "asan-missing", []))
        cases.append((pathlib.Path("/etc/passwd"), []))
        link = self.tmp / "asan-link.txt"
        link.symlink_to(text)
        cases.append((link, []))
        env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1:halt_on_error=1:abort_on_error=1",
                   UBSAN_OPTIONS="halt_on_error=1:print_stacktrace=1")
        for path, args in cases:
            cp = subprocess.run([str(self.asan), "preview", str(path), *args], capture_output=True,
                                text=True, timeout=15, env=env)
            self.assertEqual(cp.returncode, 0, f"{path}: rc={cp.returncode}\n{cp.stderr}")
            self.assertNotIn("AddressSanitizer", cp.stderr)
            self.assertNotIn("LeakSanitizer", cp.stderr)
            self.assertNotIn("runtime error:", cp.stderr)
            self.assertEqual(cp.stderr, "", f"{path}: sanitizer output: {cp.stderr}")
            self.assertTrue(json.loads(cp.stdout)["ok"] is not None)


if __name__ == "__main__":
    unittest.main()
