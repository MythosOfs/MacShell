"""Item 1436: native C/C++ edge-case hardening (editor, vec_accel, deptrace)."""
from __future__ import annotations

import array
import ctypes
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VEC_SRC = ROOT / "MacShell" / "assets" / "vec_accel.c"
DEPTRACE_SRC = ROOT / "scripts" / "deptrace" / "deptrace.c"
EDITOR_DIR = ROOT / "apps" / "text"


def _compiler(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise unittest.SkipTest(f"{name} not installed")
    return found


def _build_vec(tmp: Path, name: str, flags: list[str]) -> ctypes.CDLL:
    so = tmp / f"libvec_{name}.so"
    cc = _compiler("gcc")
    r = subprocess.run(
        [cc, "-std=c99", "-O2", *flags, "-fno-math-errno", "-fno-trapping-math",
         "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror", "-pedantic",
         "-o", str(so), str(VEC_SRC), "-lm"],
        capture_output=True, text=True, timeout=120,
    )
    if r.returncode != 0:
        raise AssertionError(f"vec_accel {name} compile failed:\n{r.stderr}")
    return ctypes.CDLL(str(so))


def _anchor_ptr(buf):
    anchor = ctypes.c_char.from_buffer(buf)
    return anchor, ctypes.c_void_p(ctypes.addressof(anchor))


class NativeHardeningW3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory(prefix="cpp-w3-")
        cls.addClassCleanup(cls._td.cleanup)
        cls.tmp = Path(cls._td.name)
        cls.libs = {
            "scalar": _build_vec(cls.tmp, "scalar", ["-mno-avx2"]),
            "avx2": _build_vec(cls.tmp, "avx2", ["-mavx2", "-mfma"]),
        }
        for lib in cls.libs.values():
            lib.quantize_f32_to_i8_batch.argtypes = [
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t,
                ctypes.c_void_p, ctypes.c_void_p,
            ]
            lib.intersect_u32_sorted.argtypes = [
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
            ]
            lib.intersect_u32_sorted.restype = ctypes.c_size_t

    def test_quantize_f32_tiny_rows_do_not_overflow_scale(self):
        # max_abs=1e-37 makes 127/max_abs overflow float; 0*inf would corrupt zeros.
        dim = 8
        rows = array.array("f", [
            1e-37, 0.0, 0.0, 0.0, -1e-37, 0.0, 0.0, 0.0,
            0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
        ])
        expected = {
            0: [127, 0, 0, 0, -127, 0, 0, 0],
            1: [0] * dim,
        }
        for name, lib in self.libs.items():
            out = array.array("b", [0]) * (2 * dim)
            scales = array.array("f", [0.0]) * 2
            ra, rp = _anchor_ptr(rows)
            oa, op = _anchor_ptr(out)
            sa, sp = _anchor_ptr(scales)
            lib.quantize_f32_to_i8_batch(rp, 2, dim, op, sp)
            for row in (0, 1):
                self.assertEqual(list(out[row * dim:(row + 1) * dim]), expected[row], name)
            self.assertTrue(math.isfinite(scales[0]) and scales[0] > 0.0, scales[0])
            self.assertAlmostEqual(scales[0], 1e-37 / 127.0, delta=1e-43)
            self.assertEqual(scales[1], 0.0, name)

        # dim=5 exercises the scalar tail of the AVX2 quantizer too.
        rows5 = array.array("f", [1e-37, 0.0, -1e-37, 0.0, 0.0])
        for name, lib in self.libs.items():
            out = array.array("b", [0]) * 5
            scales = array.array("f", [0.0])
            ra, rp = _anchor_ptr(rows5)
            oa, op = _anchor_ptr(out)
            sa, sp = _anchor_ptr(scales)
            lib.quantize_f32_to_i8_batch(rp, 1, 5, op, sp)
            self.assertEqual(list(out), [127, 0, -127, 0, 0], name)

    def test_intersect_duplicates_matches_scalar_semantics(self):
        a = array.array("I", [0, 0, 0, 2, 2, 2, 2, 2, 3, 3, 4, 5, 5, 5, 5,
                              6, 6, 6, 7, 7, 8, 8, 8, 8, 8, 8, 8])
        b = array.array("I", [2, 2, 2, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 5, 5, 5,
                              6, 6, 6, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 8, 8, 8,
                              8, 8, 8, 8, 8, 8, 8, 8])
        expected = []
        i = j = 0
        while i < len(a) and j < len(b):
            if a[i] == b[j]:
                expected.append(a[i]); i += 1; j += 1
            elif a[i] < b[j]:
                i += 1
            else:
                j += 1
        cap = min(len(a), len(b))
        results = {}
        for name, lib in self.libs.items():
            out = array.array("I", [0xDEADBEEF]) * cap
            aa, ap = _anchor_ptr(a)
            ba, bp = _anchor_ptr(b)
            oa, op = _anchor_ptr(out)
            n = int(lib.intersect_u32_sorted(ap, len(a), bp, len(b), op, cap))
            results[name] = list(out[:n])
        self.assertEqual(results["scalar"], expected)
        self.assertEqual(results["avx2"], expected)

    def test_editor_toggle_comment_keeps_line_boundaries(self):
        gxx = _compiler("g++")
        pkg = shutil.which("pkg-config")
        if not pkg:
            raise unittest.SkipTest("pkg-config not installed")
        qflags = subprocess.run(
            [pkg, "--cflags", "--libs", "Qt6Widgets"],
            capture_output=True, text=True, timeout=30,
        )
        if qflags.returncode != 0:
            raise unittest.SkipTest("Qt6Widgets not installed")
        harness = r'''
#include <QtWidgets>
#include <cstdio>
#include "editor.h"

namespace ui {
const Theme &theme() {
    static Theme t;
    if (!t.text.isValid()) {
        t.text = Qt::white; t.text2 = Qt::gray; t.text3 = Qt::darkGray;
        t.accent = Qt::blue; t.hover = QColor(40, 40, 40); t.danger = Qt::red;
        t.window = Qt::black; t.glass = Qt::black; t.rim = Qt::gray; t.hairline = Qt::gray;
    }
    return t;
}
QString i18n(const char *english) { return QString::fromUtf8(english); }
QFont uiFont(double px, bool semibold) {
    QFont f; f.setPixelSize(std::max(1, int(std::round(px)))); f.setBold(semibold); return f;
}
bool Spring::step(double, double, double) { x = to; v = 0; return false; }
void contextMenu(QWidget *, QPoint, const QList<MenuItem> &) {}
Window::Window(const QString &) : QWidget() {}
Window::~Window() = default;
void Window::animate() {}
void Window::paintBase(QPainter &) {}
bool Window::eventFilter(QObject *, QEvent *) { return false; }
void Window::resizeEvent(QResizeEvent *) {}
void Window::showEvent(QShowEvent *) {}
}

static int failures = 0;
static void check(const char *name, const QString &path, const QString &input,
                  int selStart, int selEnd, const QString &expected) {
    static ui::Window win("test");
    FileData file;
    file.path = path;
    file.text = input;
    Pane pane(&win, file);
    QTextCursor c(pane.edit->document());
    c.setPosition(selStart);
    c.setPosition(selEnd, QTextCursor::KeepAnchor);
    pane.edit->setTextCursor(c);
    pane.edit->toggleComment();
    const QString got = pane.edit->toPlainText();
    if (got != expected) {
        QString gi = input, ge = expected, gg = got;
        gi.replace("\n", "\\n"); ge.replace("\n", "\\n"); gg.replace("\n", "\\n");
        printf("FAIL %s input=[%s] expected=[%s] got=[%s]\n", name,
               gi.toUtf8().constData(), ge.toUtf8().constData(), gg.toUtf8().constData());
        ++failures;
    }
}

int main(int argc, char **argv) {
    QApplication app(argc, argv);
    check("css-empty-block", "/tmp/a.css", "/* */\nNEXT\n", 0, 5, "\nNEXT\n");
    check("css-indented-empty-block", "/tmp/a.css", "  /* */\nNEXT\n", 0, 7, "  \nNEXT\n");
    check("css-empty-block-eof", "/tmp/a.css", "/* */", 0, 5, "");
    check("md-empty-block", "/tmp/a.md", "<!-- -->\nNEXT\n", 0, 8, "\nNEXT\n");
    if (failures) {
        printf("%d editor comment failures\n", failures);
        return 1;
    }
    printf("editor comment checks ok\n");
    return 0;
}
'''
        src = self.tmp / "editor_harness.cpp"
        exe = self.tmp / "editor_harness"
        src.write_text(harness, encoding="utf-8")
        cmd = [
            gxx, "-std=c++20", "-fPIC", f"-I{ROOT / 'apps' / 'common'}", f"-I{EDITOR_DIR}",
            str(src), str(EDITOR_DIR / "editor.cpp"), str(EDITOR_DIR / "highlighter.cpp"),
            str(EDITOR_DIR / "document.cpp"), *qflags.stdout.split(), "-o", str(exe),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, f"editor harness compile failed:\n{r.stderr}")
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def _build_deptrace(self) -> Path:
        cc = _compiler("gcc")
        so = self.tmp / "libdeptrace.so"
        r = subprocess.run(
            [cc, "-O2", "-shared", "-fPIC", "-Wall", "-Wextra",
             "-Wstack-usage=1024", "-Werror=stack-usage=1024",
             "-o", str(so), str(DEPTRACE_SRC), "-ldl", "-pthread"],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, f"deptrace compile failed:\n{r.stderr}")
        return so

    def _compile_helper(self, name: str, source: str) -> Path:
        cc = _compiler("gcc")
        src = self.tmp / f"{name}.c"
        exe = self.tmp / name
        src.write_text(source, encoding="utf-8")
        r = subprocess.run([cc, "-O2", str(src), "-o", str(exe)],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, f"helper compile failed:\n{r.stderr}")
        return exe

    @staticmethod
    def _clean_env(logdir: Path, shim: Path) -> dict[str, str]:
        env = dict(os.environ)
        for k in ("LD_PRELOAD", "MACSHELL_DEPTRACE_MIRROR_DIR", "MACSHELL_DEPTRACE_MIRROR_NESTED"):
            env.pop(k, None)
        env["LD_PRELOAD"] = str(shim)
        env["MACSHELL_DEPTRACE_DIR"] = str(logdir)
        return env

    def test_deptrace_accepts_deep_paths_within_path_max(self):
        shim = self._build_deptrace()
        helper = self._compile_helper("access_deep", r'''
#include <unistd.h>
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    access(argv[1], F_OK);
    return 0;
}
''')
        deep = "/" + "/".join(["d"] * 600)
        self.assertLess(len(deep), os.pathconf(self.tmp, "PC_PATH_MAX"))
        logs = self.tmp / "deep_logs"
        logs.mkdir()
        env = self._clean_env(logs, shim)
        r = subprocess.run([str(helper), deep], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = []
        for lf in logs.glob("*.log"):
            lines.extend(lf.read_text(encoding="utf-8", errors="replace").splitlines())
        self.assertNotIn("E path-too-long", lines)
        self.assertIn(f"S {deep}", lines)

    def test_deptrace_duplicate_ld_preload_uses_last_entry(self):
        shim = self._build_deptrace()
        shim_ident = os.path.realpath(shim)
        env_bin = shutil.which("env")
        if not env_bin:
            raise unittest.SkipTest("env binary not found")
        helper = self._compile_helper("env_dup", f'''
#include <unistd.h>
int main(int argc, char **argv) {{
    char *envp[] = {{
        "LD_PRELOAD=/nonexistent/libA.so",
        "LD_PRELOAD=/nonexistent/libB.so",
        "PATH=/usr/bin:/bin",
        "HOME=/tmp",
        NULL
    }};
    return execve("{env_bin}", argv, envp);
}}
''')
        logs = self.tmp / "dup_logs"
        logs.mkdir()
        env = self._clean_env(logs, shim)
        r = subprocess.run([str(helper)], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        preloads = [ln for ln in r.stdout.splitlines() if ln.startswith("LD_PRELOAD=")]
        self.assertEqual(len(preloads), 1, preloads)
        preload = preloads[0]
        self.assertIn("/nonexistent/libB.so", preload)
        self.assertNotIn("/nonexistent/libA.so", preload)
        self.assertIn(shim_ident, preload)

        # ld.so uses the last duplicate LD_PRELOAD entry; the shim must be merged with libB.
        helper_shim = self._compile_helper("env_dup_shim", f'''
#include <unistd.h>
int main(int argc, char **argv) {{
    char *envp[] = {{
        "LD_PRELOAD={shim_ident}",
        "LD_PRELOAD=/nonexistent/libB.so",
        "PATH=/usr/bin:/bin",
        "HOME=/tmp",
        NULL
    }};
    return execve("{env_bin}", argv, envp);
}}
''')
        logs2 = self.tmp / "dup_shim_logs"
        logs2.mkdir()
        env2 = self._clean_env(logs2, shim)
        r2 = subprocess.run([str(helper_shim)], env=env2, capture_output=True, text=True, timeout=20)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        preloads2 = [ln for ln in r2.stdout.splitlines() if ln.startswith("LD_PRELOAD=")]
        self.assertEqual(len(preloads2), 1, preloads2)
        self.assertIn("/nonexistent/libB.so", preloads2[0])
        self.assertIn(shim_ident, preloads2[0])


if __name__ == "__main__":
    unittest.main()
