import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("appmenu_bridge", ROOT / "MacShell" / "assets" / "appmenu-bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class AppMenuBridgeTests(unittest.TestCase):
    def test_clean_mnemonic(self):
        self.assertEqual(bridge.clean_mnemonic("_File"), "File")
        self.assertEqual(bridge.clean_mnemonic("A__B_C"), "A_BC")

    def test_format_shortcut(self):
        self.assertEqual(bridge.format_shortcut([["Control", "Shift", "t"]]), "Ctrl+Shift+T")
        self.assertEqual(bridge.format_shortcut(["Alt", "F4"]), "Alt+F4")
        self.assertEqual(bridge.format_shortcut(None), "")

    def test_extract_top_menus_and_collapse_separators(self):
        layout = (
            0,
            {},
            [
                (
                    1,
                    {"label": "_File", "enabled": True, "visible": True},
                    [
                        (10, {"type": "separator"}, []),
                        (11, {"label": "_New", "enabled": True, "shortcut": [["Control", "n"]]}, []),
                        (12, {"type": "separator"}, []),
                        (13, {"type": "separator"}, []),
                        (14, {"label": "Hidden", "visible": False}, []),
                        (15, {"label": "Auto _Save", "toggle-type": "checkmark", "toggle-state": 1}, []),
                        (16, {"type": "separator"}, []),
                    ],
                ),
                (2, {"type": "separator"}, []),
                (
                    3,
                    {"label": "_View", "enabled": True},
                    [
                        (
                            30,
                            {"label": "_Zoom"},
                            [
                                (31, {"label": "Zoom _In", "shortcut": [["Control", "plus"]]}, []),
                            ],
                        )
                    ],
                ),
            ],
        )
        menus = bridge.extract_top_menus(layout)
        self.assertEqual([m["label"] for m in menus], ["File", "View"])
        file_items = menus[0]["items"]
        self.assertEqual(len(file_items), 3)  # New, sep, Auto Save
        self.assertEqual(file_items[0]["label"], "New")
        self.assertEqual(file_items[0]["shortcut"], "Ctrl+N")
        self.assertEqual(file_items[1]["kind"], "sep")
        self.assertEqual(file_items[2]["checked"], True)
        zoom = menus[1]["items"][0]
        self.assertEqual(zoom["label"], "Zoom")
        self.assertEqual(zoom["children"][0]["label"], "Zoom In")

    def test_match_registration_by_xid_and_newest_pid(self):
        reg = {
            100: {"xid": 100, "pid": 42, "service": ":1.1", "path": "/menu/1", "ts": 10.0},
            101: {"xid": 101, "pid": 42, "service": ":1.1", "path": "/menu/2", "ts": 20.0},
            200: {"xid": 200, "pid": 99, "service": ":1.2", "path": "/menu/3", "ts": 15.0},
        }
        self.assertEqual(bridge.match_registration(reg, pid=42, xid=100)["path"], "/menu/1")
        self.assertEqual(bridge.match_registration(reg, pid=42)["path"], "/menu/2")
        self.assertIsNone(bridge.match_registration(reg, pid=777))

    def test_split_command_lines_keeps_leftover(self):
        lines, rest, dropping = bridge.split_command_lines("", '{"cmd":"a"}\n{"cmd":"b"}\n{"cmd":"c"}')
        self.assertEqual(lines, ['{"cmd":"a"}', '{"cmd":"b"}'])
        self.assertEqual(rest, '{"cmd":"c"}')
        self.assertFalse(dropping)
        lines2, rest2, dropping2 = bridge.split_command_lines(rest, '\n{"cmd":"d"', dropping=dropping)
        self.assertEqual(lines2, ['{"cmd":"c"}'])
        self.assertEqual(rest2, '{"cmd":"d"')
        self.assertFalse(dropping2)

    def test_overlong_line_tail_is_not_parsed_as_a_command(self):
        overlong = "x" * (bridge.MAX_STDIN_LINE + 100)
        lines, rest, dropping = bridge.split_command_lines("", overlong[:40000])
        self.assertEqual(lines, [])
        self.assertFalse(dropping)
        # The second chunk crosses the 64 KiB limit without a newline: the whole line must be dropped.
        lines, rest, dropping = bridge.split_command_lines(rest, overlong[40000:], dropping=dropping)
        self.assertEqual(lines, [])
        self.assertEqual(rest, "")
        self.assertTrue(dropping)
        # The tail up to the newline is discarded; only the next complete line after it is returned.
        lines, rest, dropping = bridge.split_command_lines(rest, "TAIL\n{\"cmd\":\"ok\"}\n", dropping=dropping)
        self.assertEqual(lines, ['{"cmd":"ok"}'])
        self.assertEqual(rest, "")
        self.assertFalse(dropping)

    def _spawn_bridge(self):
        dbus_run = shutil.which("dbus-run-session")
        if not dbus_run:
            self.skipTest("dbus-run-session not available")
        script = ROOT / "MacShell" / "assets" / "appmenu-bridge.py"
        return subprocess.Popen(
            [dbus_run, "--", "python3", "-I", str(script), "watch"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1,
        )

    def test_two_commands_in_one_write_get_two_answers(self):
        proc = self._spawn_bridge()
        try:
            # two commands in a SINGLE write: the old buffered readline() swallowed the second one
            proc.stdin.write('{"cmd":"query","pid":11111}\n{"cmd":"query","pid":22222}\n')
            proc.stdin.flush()
            got = []
            deadline = 15
            while len([g for g in got if g.get("type") == "menu"]) < 2 and deadline > 0:
                line = proc.stdout.readline()
                if not line:
                    break
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if obj.get("type") == "menu":
                    got.append(obj)
                deadline -= 1
            menus = [g for g in got if g.get("type") == "menu"]
            self.assertGreaterEqual(len(menus), 2, f"expected 2 menu answers, got {menus}")
            self.assertEqual({m["pid"] for m in menus}, {11111, 22222})
        finally:
            proc.stdin.close()
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
