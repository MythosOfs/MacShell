"""Unit-level hardening checks for apps/common/ui.cpp (theme reload and empty dialogs)."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "apps" / "common"

HARNESS = r"""
#include <cassert>
#include <iostream>
#include "ui.h"
#include "ui.cpp"

namespace ui {
namespace {

struct ProbeSheet : Sheet {
    using Sheet::Sheet;
    using Sheet::focusNextPrevChild;
    using Sheet::keyPressEvent;
};

void testEmptyObjectResetsTheme(const char *base) {
    qputenv("XDG_CONFIG_HOME", base);
    const QString settings = QString::fromLocal8Bit(base) + "/macbar/settings.json";
    QDir().mkpath(QFileInfo(settings).path());

    auto write = [&](const QByteArray &raw) {
        QFile f(settings);
        assert(f.open(QIODevice::WriteOnly | QIODevice::Truncate));
        assert(f.write(raw) == raw.size());
        f.close();
    };

    write("{\"darkMode\": false, \"language\": \"en\"}");
    assert(ui::loadTheme());
    assert(!ui::theme().dark);

    write("{}");
    assert(ui::loadTheme());
    assert(ui::theme().dark);
}

void testSheetWithoutButtons() {
    Window w("macshell-ui-test");
    auto shade = new QWidget(&w);
    {
        bool called = false;
        int picked = 999;
        auto *sheet = new ProbeSheet(&w, shade, "Title", "Text", QStringList(), [&](int i) {
            called = true;
            picked = i;
        });
        assert(!sheet->focusNextPrevChild(true));
        QKeyEvent ret(QEvent::KeyPress, Qt::Key_Return, Qt::NoModifier);
        sheet->keyPressEvent(&ret);
        QApplication::processEvents();
        assert(called);
        assert(picked == -1);
    }
}

}  // namespace
}  // namespace ui

int main(int argc, char **argv) {
    qputenv("QT_QPA_PLATFORM", "offscreen");
    assert(argc == 2);
    QApplication app(argc, argv);
    ui::testEmptyObjectResetsTheme(argv[1]);
    ui::testSheetWithoutButtons();
    std::cout << "common-ui-hardening: ok\n";
    return 0;
}
"""


class CommonUiHardening(unittest.TestCase):
    def test_theme_reload_and_empty_sheet(self):
        cxx = shutil.which("g++") or shutil.which("clang++")
        self.assertIsNotNone(cxx)
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "Qt6Widgets"], text=True).split()
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "harness.cpp"
            exe = Path(td) / "harness"
            src.write_text(HARNESS, encoding="utf-8")
            cmd = [cxx, "-std=c++20", "-fPIC", "-Wall", "-Wextra",
                   f"-I{UI_DIR}", str(src), *flags, "-o", str(exe)]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            self.assertEqual(res.returncode, 0, res.stderr)
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
            run = subprocess.run([str(exe), td], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("common-ui-hardening: ok", run.stdout)


if __name__ == "__main__":
    unittest.main()
