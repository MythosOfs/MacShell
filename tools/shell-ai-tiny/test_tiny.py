"""Unit tests for the shell-ai tiny-model pipeline artifacts.

Run standalone:      python3 tools/shell-ai-tiny/test_tiny.py
Run via repo gate:   python3 -m unittest discover -s tests   (via tests/test_shell_ai_tiny.py)

These tests are the ground-truth contract for Phase 1:
  * the mirrored schema never drifts from MacShell/assets/shell-ai.py,
  * the GBNF grammar accepts every eval target and rejects malformed output,
  * the wire parser round-trips and validates exactly like shell-ai.py,
  * the eval harness scores the oracle at 100% and catches wrong predictions.
"""

from __future__ import annotations

import json
import math
import os
import sys
import unittest
from unittest import mock
from pathlib import Path

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import benchmark_cpu  # noqa: E402
import eval as eval_mod  # noqa: E402
import gbnf  # noqa: E402
import generate_data  # noqa: E402
import phase2c_data  # noqa: E402
import phase2d_prefs  # noqa: E402
import schema  # noqa: E402
import wire  # noqa: E402

GRAMMAR_PATH = os.path.join(HERE, "shell_ai.gbnf")
EVAL_SET = os.path.join(HERE, "eval_set.jsonl")


class TestSchemaDrift(unittest.TestCase):
    def test_tool_names_match_shell_ai(self):
        ref = schema.load_reference_tools()
        self.assertEqual(set(schema.TOOLS), set(ref))

    def test_params_match_shell_ai(self):
        ref = schema.load_reference_tools()
        for name, spec in schema.TOOLS.items():
            self.assertEqual(spec["params"], ref[name]["params"], f"params drift for {name}")


class TestGrammar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.grammar = gbnf.load(GRAMMAR_PATH)

    def test_grammar_mentions_every_tool_and_arg(self):
        with open(GRAMMAR_PATH, encoding="utf-8") as f:
            text = f.read()
        for name, spec in schema.TOOLS.items():
            self.assertIn(f'"{name}"', text, f"grammar missing tool {name}")
            for param in spec["params"]:
                self.assertIn(f'"{param}="', text, f"grammar missing arg {name}.{param}")

    def test_accepts_all_eval_targets(self):
        items = eval_mod.load_eval(EVAL_SET)
        self.assertGreaterEqual(len(items), 200)
        for it in items:
            target = wire.serialize(it["expect"])
            self.assertTrue(self.grammar.accepts(target),
                            f"{it['id']}: grammar rejected {target!r}")

    def test_accepts_canonical_examples(self):
        for good in [
            "chat",
            "set_volume percent=50",
            "set_brightness percent=100",
            'open_app name="Visual Studio Code"',
            'start_timer minutes=5, label="Nudeln"',
            "start_timer minutes=0.5",
            "list_reminders",
            "set_volume percent=30\nopen_app name=\"Spotify\"",
            "set_brightness percent=100\nset_volume percent=0\nlist_reminders\n",
            'search_files query="a, b"',
        ]:
            self.assertTrue(self.grammar.accepts(good), repr(good))

    def test_rejects_malformed(self):
        for bad in [
            "rm -rf",
            "set_volume percent=101",
            "set_appearance mode=blue",
            "open_app name=terminal",          # string arg must be quoted
            "set_volume",                       # missing required arg
            "chat now",
            "set_volume percent=30 ",           # trailing space
            "",
            "\n",
            "foo",
            "set_volume percent=30\nopen_app name=\"a\"\nset_dnd on=true\nlist_reminders",
        ]:
            self.assertFalse(self.grammar.accepts(bad), repr(bad))


class TestWire(unittest.TestCase):
    def test_roundtrip_all_items(self):
        for it in eval_mod.load_eval(EVAL_SET):
            target = wire.serialize(it["expect"])
            parsed = wire.parse(target)
            if it["expect"].get("chat"):
                self.assertEqual(parsed["kind"], "chat", it["id"])
            else:
                self.assertEqual(parsed["kind"], "actions", it["id"])
                self.assertEqual(len(parsed["actions"]), len(it["expect"]["actions"]), it["id"])

    def test_parse_clamps_and_normalizes(self):
        parsed = wire.parse("set_volume percent=250")   # grammar rejects, but parser clamps
        self.assertEqual(parsed["actions"][0]["args"]["percent"], 100)

    def test_optional_label(self):
        with_label = wire.parse('start_timer minutes=5, label="Fokus"')
        self.assertEqual(with_label["actions"][0]["args"], {"minutes": 5, "label": "Fokus"})
        without = wire.parse("start_timer minutes=5")
        self.assertEqual(without["actions"][0]["args"], {"minutes": 5})

    def test_parse_escaped_quotes(self):
        parsed = wire.parse('open_app name="a \\"b\\" c"')
        self.assertEqual(parsed["actions"][0]["args"]["name"], 'a "b" c')

    def test_rejects_bad(self):
        for bad in [
            "set_volume percent=50 ",            # trailing whitespace
            "open_app name=terminal",           # unquoted string
        ]:
            with self.assertRaises(wire.WireError):
                wire.parse(bad)
        with self.assertRaises(wire.WireError):
            wire.parse("list_reminders extra=1")
        with self.assertRaises(wire.WireError):
            wire.parse("a\nb\nc\nd")

    def test_trailing_newline_ok(self):
        self.assertEqual(wire.parse("chat\n")["kind"], "chat")
        self.assertEqual(wire.parse("list_reminders\n")["actions"][0]["tool"], "list_reminders")

    def test_adversarial_roundtrip_control_chars(self):
        # AI5-BUG-019: newline/CR/tab/control chars must serialize to a string parse accepts again.
        cases = [
            "line1\nline2",
            "carriage\rreturn",
            "tab\tseparated",
            "ctrl\x00\x01\x1f\x7fchars",
            'quote " and backslash \\ mixed\n\t',
        ]
        for raw in cases:
            expect = {"actions": [{"tool": "open_app", "args": {"name": raw}}]}
            target = wire.serialize(expect)
            self.assertNotIn("\n", target)   # no raw newline injected into the action line
            self.assertNotIn("\r", target)
            self.assertNotIn("\t", target)
            for ch in target[target.index('"'):]:
                if ch not in '"':
                    self.assertGreaterEqual(ord(ch), 0x20, repr(target))
                    self.assertNotEqual(ord(ch), 0x7F, repr(target))
            parsed = wire.parse(target)
            self.assertEqual(parsed["actions"][0]["tool"], "open_app")
            self.assertTrue(parsed["actions"][0]["args"]["name"])

    def test_quote_uses_wire_escapes(self):
        quoted = wire._quote("a\nb\rc\td")
        self.assertEqual(quoted, '"a\\nb\\rc\\td"')
        self.assertEqual(wire._unescape_string(quoted), "a\nb\rc\td")

    def test_non_finite_numbers_raise_value_error(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            expect = {"actions": [{"tool": "set_volume", "args": {"percent": bad}}]}
            with self.assertRaises(ValueError):
                wire.serialize(expect)
            expect2 = {"actions": [{"tool": "start_timer", "args": {"minutes": bad}}]}
            with self.assertRaises(ValueError):
                wire.serialize(expect2)


class TestEvalHarness(unittest.TestCase):
    def test_oracle_scores_perfect(self):
        items = eval_mod.load_eval(EVAL_SET)
        grammar = gbnf.load(GRAMMAR_PATH)
        preds = eval_mod.predict_oracle(items)
        results = [eval_mod.score_item(it, preds[it["id"]], grammar) for it in items]
        summary = eval_mod.summarize(results)
        self.assertEqual(summary["semantic_ok"], 1.0)
        self.assertEqual(summary["grammar_ok"], 1.0)
        self.assertEqual(summary["route_ok"], 1.0)

    def test_wrong_prediction_is_caught(self):
        grammar = gbnf.load(GRAMMAR_PATH)
        item = {"id": "x", "lang": "de", "category": "set_volume", "input": "x",
                "expect": {"actions": [{"tool": "set_volume", "args": {"percent": 30}}]}}
        self.assertFalse(eval_mod.score_item(item, "set_volume percent=99", grammar)["semantic_ok"])
        self.assertFalse(eval_mod.score_item(item, "chat", grammar)["semantic_ok"])
        self.assertTrue(eval_mod.score_item(item, "set_volume percent=30", grammar)["semantic_ok"])

    def test_string_args_compared_loosely(self):
        grammar = gbnf.load(GRAMMAR_PATH)
        item = {"id": "x", "lang": "en", "category": "open_app", "input": "x",
                "expect": {"actions": [{"tool": "open_app", "args": {"name": "Visual Studio Code"}}]}}
        self.assertTrue(eval_mod.score_item(item, 'open_app name="visual studio code"', grammar)["semantic_ok"])

    def test_multi_order_strict_vs_loose(self):
        grammar = gbnf.load(GRAMMAR_PATH)
        item = {"id": "x", "lang": "de", "category": "multi", "input": "x",
                "expect": {"actions": [{"tool": "set_volume", "args": {"percent": 30}},
                                       {"tool": "open_app", "args": {"name": "Spotify"}}]}}
        swapped = 'open_app name="Spotify"\nset_volume percent=30'
        r = eval_mod.score_item(item, swapped, grammar)
        self.assertTrue(r["semantic_ok"])       # order-insensitive match
        self.assertFalse(r["exact_seq_ok"])     # but not the exact sequence


class TestBenchmarkCpuHygiene(unittest.TestCase):
    def test_server_cmd_is_cpu_only_and_never_gpu_job(self):
        cmd = benchmark_cpu.build_server_cmd("M.gguf", 8123, 512, 4, "grammar.gbnf")
        joined = " ".join(cmd)
        self.assertNotIn("gpu-job", joined)
        self.assertEqual(cmd[:len(benchmark_cpu.AI_CORE.cpu_llama_prefix())],
                         benchmark_cpu.AI_CORE.cpu_llama_prefix())
        i = cmd.index("-ngl")
        self.assertEqual(cmd[i + 1], "0")
        j = cmd.index("--device")
        self.assertEqual(cmd[j + 1], "none")
        self.assertIn("--grammar-file", cmd)

    def test_benchmark_source_uses_safe_log_and_process_group(self):
        src = Path(os.path.join(HERE, "benchmark_cpu.py")).read_text(encoding="utf-8")
        self.assertIn("tempfile.NamedTemporaryFile(prefix=\"macshell-tiny-bench-\"", src)
        self.assertIn("delete=True", src)
        self.assertIn("start_new_session=True", src)
        self.assertIn("os.killpg", src)
        self.assertIn("signal.SIGTERM", src)
        self.assertIn("HTTPConnection", src)
        self.assertNotIn('f"bench-{args.name}.log"', src)
        self.assertNotIn('os.path.join("/tmp"', src)


class TestEvalEndpointHygiene(unittest.TestCase):
    def test_loopback_guard(self):
        for good in ("http://127.0.0.1:8080", "http://localhost:8080",
                     "http://[::1]:8080", "https://127.0.0.1:9"):
            self.assertTrue(eval_mod.is_loopback_endpoint(good), good)
        for bad in ("http://10.0.0.5:8080", "http://example.com:8080",
                    "http://192.168.1.2:8080", "ftp://127.0.0.1", ""):
            self.assertFalse(eval_mod.is_loopback_endpoint(bad), bad)
        items = [{"id": "x", "input": "hallo"}]
        with self.assertRaises(ValueError):
            eval_mod.predict_endpoint(items, "http://10.0.0.5:8080", "m", use_grammar=False)

    def test_errors_counter_and_keepalive_connection(self):
        items = [{"id": "a", "input": "eins"}, {"id": "b", "input": "zwei"}]
        made = []

        class FakeConn:
            def __init__(self, host, port, timeout=60):
                self.host, self.port, self.timeout = host, port, timeout
                self.closed = False
                made.append(self)

            def request(self, method, path, body=None, headers=None):
                raise OSError("boom")

            def close(self):
                self.closed = True

        with mock.patch.object(eval_mod.http.client, "HTTPConnection", FakeConn):
            preds, errors = eval_mod.predict_endpoint(
                items, "http://127.0.0.1:8080", "m", use_grammar=False)
        self.assertEqual(errors, 2)
        self.assertEqual(preds, {"a": "", "b": ""})
        self.assertGreaterEqual(len(made), 1)
        self.assertTrue(all(c.closed for c in made))

        summary = eval_mod.summarize([
            {"id": "a", "category": "c", "lang": "de", "grammar_ok": False,
             "route_ok": False, "semantic_ok": False, "exact_seq_ok": False}
        ], errors=2)
        self.assertEqual(summary["errors"], 2)

    def test_predict_endpoint_reuses_connection(self):
        items = [{"id": "a", "input": "eins"}, {"id": "b", "input": "zwei"}]
        made = []

        class FakeResp:
            status = 200

            def read(self):
                return b'{"choices":[{"message":{"content":"chat"}}]}'

        class FakeConn:
            def __init__(self, host, port, timeout=60):
                made.append(self)

            def request(self, method, path, body=None, headers=None):
                pass

            def getresponse(self):
                return FakeResp()

            def close(self):
                pass

        with mock.patch.object(eval_mod.http.client, "HTTPConnection", FakeConn):
            preds, errors = eval_mod.predict_endpoint(
                items, "http://localhost:8080", "m", use_grammar=False)
        self.assertEqual(errors, 0)
        self.assertEqual(preds, {"a": "chat", "b": "chat"})
        self.assertEqual(len(made), 1)


class TestTeacherPrompts(unittest.TestCase):
    def test_all_prompt_targets_are_grammar_valid(self):
        grammar = gbnf.load(GRAMMAR_PATH)
        prompts = generate_data.build_prompt_set()
        self.assertGreater(len(prompts), 500)
        for p in prompts:
            self.assertTrue(grammar.accepts(p["target"]), p["target"])
            self.assertTrue(p["prompt"].strip())


class TestEvalSet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = eval_mod.load_eval(EVAL_SET)

    def test_size_and_unique_ids(self):
        self.assertGreaterEqual(len(self.items), 200)
        ids = [it["id"] for it in self.items]
        self.assertEqual(len(ids), len(set(ids)))

    def test_covers_all_tools_multi_chat_edge(self):
        cats = {it["category"] for it in self.items}
        for tool in schema.TOOLS:
            self.assertIn(tool, cats, f"no eval items for {tool}")
        for extra in ("multi", "chat", "edge"):
            self.assertIn(extra, cats)

    def test_languages(self):
        langs = {it["lang"] for it in self.items}
        self.assertTrue(langs <= {"de", "en", "mix"})
        self.assertEqual(langs, {"de", "en", "mix"})

    def test_expect_shape(self):
        for it in self.items:
            exp = it["expect"]
            self.assertTrue(exp.get("chat") or exp.get("actions"), it["id"])
            if exp.get("chat"):
                self.assertNotIn("actions", exp, it["id"])
            else:
                self.assertLessEqual(len(exp["actions"]), 3, it["id"])


class TestPhase2cData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import random
        cls.grammar = gbnf.load(GRAMMAR_PATH)
        cls.items = eval_mod.load_eval(EVAL_SET)
        cls.rng = random.Random(7)
        cls.rows, cls.stats = phase2c_data.build_phase2c(
            [], cls.items, cls.grammar, cls.rng, n_chat=60, n_edge=60, n_multi2=60, n_multi3=30)

    def test_generated_rows_are_balanced_and_grammar_valid(self):
        self.assertGreater(len(self.rows), 150)
        buckets = {phase2c_data._bucket(r["output"]) for r in self.rows}
        self.assertEqual(buckets, {"chat", "multi"})
        for r in self.rows:
            self.assertTrue(self.grammar.accepts(r["output"]), r["output"])
            self.assertLessEqual(len(r["output"].splitlines()), 3, r["output"])

    def test_no_eval_leakage(self):
        for r in self.rows:
            close = max(phase2c_data.similarity(r["input"], it["input"]) for it in self.items)
            self.assertLess(close, phase2c_data.NEAR_DUP,
                            f"leaked eval-like row: {r['input']!r} ({close:.2f})")
        self.assertGreater(self.stats["removed_eval_like"], 0)

    def test_dedupe_removes_exact_and_paraphrase(self):
        ev = [{"id": "x", "input": "stell die lautstärke auf 30"}]
        rows = [{"input": "stell die lautstärke auf 30", "output": "set_volume percent=30"},
                {"input": "bitte stell die lautstärke auf 30", "output": "set_volume percent=30"},
                {"input": "öffne spotify", "output": 'open_app name="Spotify"'}]
        kept, removed = phase2c_data.dedupe_against_eval(rows, ev)
        self.assertEqual([r["input"] for r in kept], ["öffne spotify"])
        self.assertEqual(len(removed), 2)


class TestPhase2dPrefs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import random
        cls.grammar = gbnf.load(GRAMMAR_PATH)
        cls.items = eval_mod.load_eval(EVAL_SET)
        cls.rng = random.Random(11)
        cls.rows, cls.stats = phase2d_prefs.build_preferences(
            cls.items, cls.grammar, cls.rng, n_edge=80, n_app_chat=60, n_multi=60,
            anchor_scale=0.15)

    def test_pairs_are_grammar_valid_and_distinct(self):
        self.assertGreater(len(self.rows), 80)
        for r in self.rows:
            self.assertNotEqual(r["chosen"], r["rejected"], r["input"])
            self.assertTrue(self.grammar.accepts(r["chosen"]), r["chosen"])
            self.assertTrue(self.grammar.accepts(r["rejected"]), r["rejected"])
            self.assertLessEqual(len(r["chosen"].splitlines()), 3)
            self.assertLessEqual(len(r["rejected"].splitlines()), 3)

    def test_covers_all_four_families(self):
        self.assertGreater(self.stats["families"]["edge"], 0)
        self.assertGreater(self.stats["families"]["app_chat"], 0)
        self.assertGreater(self.stats["families"]["multi"], 0)
        anchor_total = sum(v for k, v in self.stats["families"].items() if k.startswith("anchor_"))
        self.assertGreater(anchor_total, 0)
        # multi pairs must teach completeness: chosen has more lines than rejected
        multis = [r for r in self.rows if "\n" in r["chosen"]]
        self.assertTrue(multis)
        for r in multis:
            n_chosen = len(r["chosen"].splitlines())
            n_rejected = len(r["rejected"].splitlines())
            self.assertIn(n_chosen, (2, 3))
            self.assertEqual(n_rejected, 1)

    def test_no_eval_leakage(self):
        for r in self.rows:
            close = max(phase2c_data.similarity(r["input"], it["input"]) for it in self.items)
            self.assertLess(close, phase2c_data.NEAR_DUP,
                            f"leaked eval-like prompt: {r['input']!r} ({close:.2f})")
        self.assertGreater(self.stats["removed_eval_like"], 0)

    def test_no_unfilled_template_placeholders(self):
        import random
        edge_pairs = phase2d_prefs.build_edge_pairs(random.Random(7), self.grammar, 600)
        for r in self.rows + edge_pairs:
            for field in ("input", "chosen", "rejected"):
                self.assertNotRegex(r[field], r"\{[^}]*\}",
                                    f"unfilled template placeholder in {field}: {r[field]!r}")

    def test_strict_guard_catches_character_paraphrase(self):
        ev = [{"id": "app-007", "input": "nachtmodus einschalten"}]
        rows = [{"input": "can you nachtmodus einschalten please", "chosen": "chat",
                 "rejected": 'open_app name="Settings"'}]
        kept, removed = phase2d_prefs.strict_eval_guard(rows, ev)
        self.assertEqual(kept, [])
        self.assertEqual(len(removed), 1)


class TestRuntimeParity(unittest.TestCase):
    """The shipped MacShell/assets/shell-ai.py parser and grammar must match this pipeline exactly."""

    @classmethod
    def setUpClass(cls):
        cls.runtime = schema.load_shell_ai_module()
        cls.grammar = gbnf.load(GRAMMAR_PATH)

    def test_grammar_is_the_shipped_copy(self):
        shipped = schema.REPO_ROOT / "MacShell" / "assets" / "shell-ai.gbnf"
        self.assertTrue(shipped.is_file(), "MacShell/assets/shell-ai.gbnf is missing")
        self.assertEqual(shipped.read_text(encoding="utf-8"), Path(GRAMMAR_PATH).read_text(encoding="utf-8"))

    def test_commands_the_router_never_learned_go_to_the_chat_model(self):
        new = {"close_window", "arrange_window", "switch_workspace", "move_to_workspace", "media_control", "set_wifi", "set_bluetooth"}
        for it in eval_mod.load_eval(EVAL_SET):
            tools = {a["tool"] for a in it["expect"].get("actions", [])}
            if tools:
                self.assertEqual(self.runtime.router_untrained(it["input"]), bool(tools & new), it["input"])

    def test_new_tools_in_grammar_and_parser(self):
        for good, action in [
            ("close_window", {"tool": "close_window", "args": {}}),
            ('close_window query="firefox"', {"tool": "close_window", "args": {"query": "firefox"}}),
            ("arrange_window layout=maximize", {"tool": "arrange_window", "args": {"layout": "maximize"}}),
            ("switch_workspace number=99", {"tool": "switch_workspace", "args": {"number": 99}}),
            ("move_to_workspace number=1", {"tool": "move_to_workspace", "args": {"number": 1}}),
            ("media_control action=play_pause", {"tool": "media_control", "args": {"action": "play_pause"}}),
            ("set_wifi on=false", {"tool": "set_wifi", "args": {"on": False}}),
            ("set_bluetooth on=true", {"tool": "set_bluetooth", "args": {"on": True}}),
        ]:
            self.assertTrue(self.grammar.accepts(good), good)
            self.assertEqual(self.runtime.parse_wire(good)["actions"], [action], good)
        for bad in ["arrange_window", "arrange_window layout=diagonal", "switch_workspace number=0", "switch_workspace number=100",
                    "media_control action=stop", "set_wifi on=maybe", "close_window title=x"]:
            self.assertFalse(self.grammar.accepts(bad), bad)

    def test_runtime_wire_parser_matches_pipeline(self):
        self.assertEqual(self.runtime.CHAT_TOKEN, wire.CHAT)
        for it in eval_mod.load_eval(EVAL_SET):
            target = wire.serialize(it["expect"])
            self.assertEqual(self.runtime.parse_wire(target), wire.parse(target), it["id"])

    def test_runtime_parser_accepts_grammar_and_rejects_garbage(self):
        for good in ["chat", "set_volume percent=50", 'start_timer minutes=5, label="Nudeln"',
                     "set_volume percent=30\nopen_app name=\"Spotify\""]:
            self.assertTrue(self.grammar.accepts(good), good)
            self.runtime.parse_wire(good)
        for bad in ["rm -rf", "set_volume", "open_app name=terminal", "a\nb\nc\nd"]:
            with self.assertRaises(self.runtime.WireError, msg=bad):
                self.runtime.parse_wire(bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
