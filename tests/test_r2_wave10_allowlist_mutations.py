"""R2-Wave 10 (R2-PERF-012) strict mutation gate for the 5 QML AST auditor rules.

Verifies that every tightening rule added to tests/test_repo_invariants.py's
QML_AUDIT_CPP auditor keeps dangerous counterexamples strictly RED (rejected
as violations with an empty allowlist), while accepting only the provably
harmless syntactic forms.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import test_repo_invariants as tri  # noqa: E402


class TestR2Wave10AllowlistMutations(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._td_obj = tempfile.TemporaryDirectory(prefix="r2-wave10-mut-")
        cls.td = Path(cls._td_obj.name)
        cls.bin_path = tri._compile_qml_audit(cls.td)
        cls.sinks_inv = tri.derive_qml_sinks_inventory()
        cls.sinks_tsv = tri._write_sinks_tsv(cls.td, cls.sinks_inv)
        cls.empty_tsv = cls.td / "empty_allow.tsv"
        cls.empty_tsv.write_text("", encoding="utf-8")
        cls.mod_root = cls.td / "MacShell"
        cls.mod_root.mkdir(parents=True)
        # Provide local dummy assets so Qt.resolvedUrl() positive controls stay in-module.
        (cls.mod_root / "ok.svg").write_text("<svg/>\n", encoding="utf-8")
        (cls.mod_root / "a.svg").write_text("<svg/>\n", encoding="utf-8")
        (cls.mod_root / "b.svg").write_text("<svg/>\n", encoding="utf-8")
        cls._case_seq = 0

    @classmethod
    def tearDownClass(cls) -> None:
        cls._td_obj.cleanup()

    def _audit_snippet(self, qml_source: str, suffix: str = ".qml") -> subprocess.CompletedProcess[str]:
        type(self)._case_seq += 1
        p = self.mod_root / f"case_{self._case_seq}{suffix}"
        p.write_text(qml_source, encoding="utf-8")
        return subprocess.run(
            [
                str(self.bin_path),
                "--ast",
                str(self.mod_root.resolve()),
                "MacLock",
                str(self.td.resolve()),
                str(self.sinks_tsv),
                str(self.empty_tsv),
                str(p.resolve()),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def _assert_rejected(self, label: str, src: str, expected_substr: str, suffix: str = ".qml") -> None:
        with self.subTest(case=label):
            r = self._audit_snippet(src, suffix=suffix)
            self.assertEqual(
                r.returncode,
                1,
                f"DANGEROUS mutation {label!r} was falsely GREEN!\nstdout={r.stdout}\nstderr={r.stderr}",
            )
            self.assertIn("VIOLATION\t", r.stdout, f"missing VIOLATION prefix for {label!r}: {r.stdout}")
            self.assertIn(
                expected_substr,
                r.stdout,
                f"mutation {label!r} failed for unexpected reason.\nexpected={expected_substr!r}\nstdout={r.stdout}",
            )

    def _assert_allowed(self, label: str, src: str, suffix: str = ".qml") -> None:
        with self.subTest(case=label):
            r = self._audit_snippet(src, suffix=suffix)
            self.assertEqual(
                r.returncode,
                0,
                f"Harmless positive control {label!r} was falsely REJECTED!\nstdout={r.stdout}\nstderr={r.stderr}",
            )

    # ── Allowlist integrity gate ─────────────────────────────────────────────
    def test_allowlist_reduced_and_strictly_pinned(self) -> None:
        entries = json.loads(tri.ALLOWLIST_PATH.read_text(encoding="utf-8"))
        self.assertEqual(len(entries), 28, f"allowlist must be exactly 28 entries, got {len(entries)}")
        self.assertEqual(len(entries), tri.EXPECTED_ALLOWLIST_COUNT)
        wrappers = [(e["file"], e["object_type"], e["property"], e["expr_preview"]) for e in entries if ".fileUrl(" in e.get("expr_preview", "")]
        self.assertEqual(wrappers, [], "FileUrl.fromPath conversions must remove every wrapper allowlist entry")
        for e in entries:
            self.assertNotIn("localFileUrl(", e.get("expr_preview", ""))
            if e["file"] == "MacShell/ExtraWidgets.qml":
                self.fail(f"migrated wrapper call site still allowlisted: {e}")
            if e["object_type"] == "MediaPlayer":
                self.fail(f"MediaPlayer source entry still allowlisted: {e}")
        lines, counts = tri.load_and_validate_allowlist(tri.ALLOWLIST_PATH, check_pinned_integrity=True)
        self.assertEqual(len(lines), len(entries))
        self.assertEqual(len(counts), len(entries))
        for idx, e in enumerate(entries):
            for field in ("file", "object_type", "enclosing_scope", "property"):
                self.assertNotIn("*", e[field], f"wildcard forbidden in allowlist[{idx}].{field}")

    # ── Rule 1: Item-Referenz (MultiEffect/ShaderEffect/Item source:) ────────
    def test_rule1_item_source_ref_mutations_stay_red(self) -> None:
        cases = [
            (
                "multieffect_dynamic_property_source",
                "import QtQuick\nimport QtQuick.Effects\nItem { property var dynSrc: null; MultiEffect { source: dynSrc } }\n",
                "MultiEffect.source: non-literal URL-sink binding rejected",
            ),
            (
                "multieffect_ternary_with_component_forbidden",
                "import QtQuick\nimport QtQuick.Effects\nItem { property bool c: true; Item { id: a } Component { id: comp } MultiEffect { source: c ? a : comp } }\n",
                "MultiEffect.source: non-literal URL-sink binding rejected",
            ),
            (
                "multieffect_ternary_with_fileview_forbidden",
                "import QtQuick\nimport QtQuick.Effects\nItem { property bool c: true; FileView { id: fv } Item { id: b } MultiEffect { source: c ? fv : b } }\n",
                "MultiEffect.source: non-literal URL-sink binding rejected",
            ),
            (
                "multieffect_ternary_with_dyn_var_forbidden",
                "import QtQuick\nimport QtQuick.Effects\nItem { property bool c: true; property var dyn: null; Item { id: b } MultiEffect { source: c ? dyn : b } }\n",
                "MultiEffect.source: non-literal URL-sink binding rejected",
            ),
            (
                "multieffect_shadowed_item_prop_forbidden",
                "import QtQuick\nimport QtQuick.Effects\nItem { property Item img: null; MultiEffect { property var img: null; source: img } }\n",
                "MultiEffect.source: non-literal URL-sink binding rejected",
            ),
            (
                "multieffect_ancestor_item_prop_forbidden",
                "import QtQuick\nimport QtQuick.Effects\nItem { property Item img: null; MultiEffect { source: img } }\n",
                "MultiEffect.source: non-literal URL-sink binding rejected",
            ),
            (
                "multieffect_inner_string_shadows_id_forbidden",
                'import QtQuick\nimport QtQuick.Effects\nItem { Item { id: a } MultiEffect { property string a: "file:///etc/passwd"; source: a } }\n',
                "MultiEffect.source: non-literal URL-sink binding rejected",
            ),
            (
                "multieffect_enclosing_string_shadows_id_forbidden",
                'import QtQuick\nimport QtQuick.Effects\nItem { Item { id: a } Item { property string a: "file:///etc/passwd"; MultiEffect { source: a } } }\n',
                "MultiEffect.source: non-literal URL-sink binding rejected",
            ),
            (
                "multieffect_nested_component_shadows_outer_item_prop_forbidden",
                'import QtQuick\nimport QtQuick.Effects\nItem { property Item img: null; Component { Item { property string img: "file:///etc/passwd"; MultiEffect { source: img } } } }\n',
                "MultiEffect.source: non-literal URL-sink binding rejected",
            ),
            (
                "loader_ternary_item_ids_forbidden",
                "import QtQuick\nItem { property bool c: true; Item { id: a } Item { id: b } Loader { source: c ? a : b } }\n",
                "Loader.source: non-literal URL-sink binding rejected",
            ),
            (
                "loader_bare_id_source_forbidden",
                "import QtQuick\nItem { Item { id: localItem } Loader { source: localItem } }\n",
                "Loader.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_glassSrc_forbidden",
                "import QtQuick\nItem { property Item glassSrc: null; Item { id: ui } Image { source: ui.glassSrc } }\n",
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "item_non_glassSrc_member_forbidden",
                "import QtQuick\nItem { Item { id: ui } Item { source: ui.evilSrc } }\n",
                "Item.source: non-literal URL-sink binding rejected",
            ),
            (
                "item_string_typed_glassSrc_forbidden",
                'import QtQuick\nItem { id: ui; property string glassSrc: "../evil.qml"; Item { source: ui.glassSrc } }\n',
                "Item.source: non-literal URL-sink binding rejected",
            ),
            (
                "multieffect_component_id_forbidden",
                "import QtQuick\nimport QtQuick.Effects\nItem { Component { id: comp } MultiEffect { source: comp } }\n",
                "MultiEffect.source: non-literal URL-sink binding rejected",
            ),
            (
                "multieffect_fileview_id_forbidden",
                "import QtQuick\nimport QtQuick.Effects\nItem { FileView { id: fv } MultiEffect { source: fv } }\n",
                "MultiEffect.source: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_rule1_item_source_ref_positive_controls(self) -> None:
        self._assert_allowed(
            "multieffect_bare_item_id",
            "import QtQuick\nimport QtQuick.Effects\nItem { Item { id: src } MultiEffect { source: src } }\n",
        )
        self._assert_allowed(
            "shadereffect_bare_item_id",
            "import QtQuick\nItem { Item { id: src } ShaderEffect { source: src } }\n",
        )
        self._assert_allowed(
            "multieffect_ternary_expression_source",
            "import QtQuick\nimport QtQuick.Effects\nItem { property bool c: true; Item { id: a } Item { id: b } MultiEffect { source: c ? a : b } }\n",
        )
        self._assert_allowed(
            "multieffect_typed_item_property",
            "import QtQuick\nimport QtQuick.Effects\nItem { Item { id: a } Item { id: b } MultiEffect { readonly property Item img: a; source: img } }\n",
        )
        self._assert_allowed(
            "item_glassSrc_typed_item",
            "import QtQuick\nItem { id: ui; property Item glassSrc: null; Item { source: ui.glassSrc } }\n",
        )

    # ── Rule 2: Literal-Config-Pfad (FileView.path) ──────────────────────────
    def test_rule2_literal_config_path_mutations_stay_red(self) -> None:
        cases = [
            (
                "fileview_home_plus_user_input",
                'import QtQuick\nItem { property string userInput: "x"; FileView { path: HOME + "/" + userInput } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "fileview_root_home_plus_var_segment",
                'import QtQuick\nItem { id: root; readonly property string home: Quickshell.env("HOME"); property string name: "x"; FileView { path: root.home + "/.config/" + name } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "fileview_configdir_traversal",
                'import QtQuick\nItem { id: root; readonly property string configDir: Quickshell.env("HOME") + "/.config/app"; FileView { path: root.configDir + "/../secret.json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "fileview_home_qml_asset_suffix",
                'import QtQuick\nItem { id: root; readonly property string home: Quickshell.env("HOME"); FileView { path: root.home + "/evil.qml" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "fileview_arbitrary_env_var",
                'import QtQuick\nItem { FileView { path: Quickshell.env("EVIL_DIR") + "/a.json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "loader_source_config_path_forbidden",
                'import QtQuick\nItem { id: root; readonly property string home: Quickshell.env("HOME"); Loader { source: root.home + "/.config/a.json" } }\n',
                "Loader.source: non-literal URL-sink binding rejected",
            ),
            (
                "fileview_foreign_base_object",
                'import QtQuick\nItem { FileView { path: other.home + "/.config/a.json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "fileview_unknown_root_property",
                'import QtQuick\nItem { id: root; property string arbitraryDir: "/tmp"; FileView { path: root.arbitraryDir + "/a.json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "fileview_scheme_colon_in_literal",
                'import QtQuick\nItem { id: root; readonly property string home: Quickshell.env("HOME"); FileView { path: root.home + "/file:///etc/passwd" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "fileview_shadowed_home_property",
                'import QtQuick\nItem { property string HOME: "/tmp"; FileView { path: HOME + "/a.json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_rule2_literal_config_path_positive_controls(self) -> None:
        self._assert_allowed(
            "fileview_quickshell_home_literal",
            'import QtQuick\nItem { FileView { path: Quickshell.env("HOME") + "/.config/macshell/a.json" } }\n',
        )
        self._assert_allowed(
            "fileview_root_configdir_literal",
            'import QtQuick\nItem { id: root; readonly property string configDir: Quickshell.env("HOME") + "/.config/macshell"; FileView { path: root.configDir + "/settings.json" } }\n',
        )
        self._assert_allowed(
            "fileview_bare_home_literal",
            'import QtQuick\nItem { FileView { path: HOME + "/.config/macshell/b.json" } }\n',
        )

    # ── Rule 3: Literale Qt.resolvedUrl("…") / Quickshell.iconPath("…") ─────
    def test_rule3_resolved_url_and_icon_path_mutations_stay_red(self) -> None:
        cases = [
            (
                "resolved_url_dynamic_var",
                "import QtQuick\nItem { property string dynVar: 'a.svg'; Image { source: Qt.resolvedUrl(dynVar) } }\n",
                "Qt.resolvedUrl(): non-literal argument rejected",
            ),
            (
                "resolved_url_ternary_with_dynamic_branch",
                'import QtQuick\nItem { property bool c: true; property string dynVar: "b.svg"; Image { source: Qt.resolvedUrl(c ? "a.svg" : dynVar) } }\n',
                "Qt.resolvedUrl(): non-literal argument rejected",
            ),
            (
                "resolved_url_ternary_module_escape",
                'import QtQuick\nItem { property bool c: true; Image { source: Qt.resolvedUrl(c ? "a.svg" : "../../evil.qml") } }\n',
                "URL escapes module",
            ),
            (
                "ternary_resolved_url_vs_dynamic_branch",
                'import QtQuick\nItem { property bool c: true; property string dynVar: "x"; Image { source: c ? Qt.resolvedUrl("a.svg") : dynVar } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_dynamic_var",
                'import QtQuick\nItem { property string userIcon: "folder"; Image { source: Quickshell.iconPath(userIcon) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_concat_with_var",
                'import QtQuick\nItem { property string tint: "blue"; Image { source: Quickshell.iconPath("folder_color_" + tint, true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_traversal_qml",
                'import QtQuick\nItem { Image { source: Quickshell.iconPath("../evil.qml") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_dynamic_fallback",
                'import QtQuick\nItem { property string fb: "folder"; Image { source: Quickshell.iconPath("ok-icon", fb) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_slash_in_name",
                'import QtQuick\nItem { Image { source: Quickshell.iconPath("dir/traversal") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_rule3_resolved_url_and_icon_path_positive_controls(self) -> None:
        self._assert_allowed(
            "resolved_url_literal",
            'import QtQuick\nItem { Image { source: Qt.resolvedUrl("ok.svg") } }\n',
        )
        self._assert_allowed(
            "resolved_url_ternary_literals",
            'import QtQuick\nItem { property bool c: true; Image { source: Qt.resolvedUrl(c ? "a.svg" : "b.svg") } }\n',
        )
        self._assert_allowed(
            "ternary_of_resolved_url_literals",
            'import QtQuick\nItem { property bool c: true; Image { source: c ? Qt.resolvedUrl("a.svg") : Qt.resolvedUrl("b.svg") } }\n',
        )
        self._assert_allowed(
            "icon_path_literal_and_fallback_literal",
            'import QtQuick\nItem { Image { source: Quickshell.iconPath("application-x-alpm-package", "package-x-generic") } }\n',
        )
        self._assert_allowed(
            "icon_path_literal_and_bool",
            'import QtQuick\nItem { Image { source: Quickshell.iconPath("folder", true) } }\n',
        )

    # ── Rule 4: Object.assign({}, …) in frisches {} Literal ──────────────────
    def test_rule4_object_assign_mutations_stay_red(self) -> None:
        cases = [
            (
                "object_assign_existing_loader",
                'import QtQuick\nItem { Loader { id: existingLoader } function f() { Object.assign(existingLoader, { source: "evil.qml" }); } }\n',
                "Object.assign rejected",
            ),
            (
                "object_assign_existing_js_object",
                "import QtQuick\nItem { function f(patch) { var existingObj = {}; Object.assign(existingObj, patch); } }\n",
                "Object.assign rejected",
            ),
            (
                "object_assign_non_empty_literal_target",
                "import QtQuick\nItem { function f(patch) { return Object.assign({ a: 1 }, patch); } }\n",
                "Object.assign rejected",
            ),
            (
                "object_assign_conditional_target",
                "import QtQuick\nItem { function f(c, existingObj, patch) { return Object.assign(c ? {} : existingObj, patch); } }\n",
                "Object.assign rejected",
            ),
            (
                "object_assign_fresh_target_with_dynamic_url_sink_prop",
                "import QtQuick\nItem { function f(dynVar) { return Object.assign({}, { source: dynVar }); } }\n",
                "Object.assign() { source: ... }: non-literal expression rejected",
            ),
            (
                "object_assign_fresh_target_with_computed_key",
                'import QtQuick\nItem { function f(dynKey) { return Object.assign({}, { [dynKey]: "x" }); } }\n',
                "computed property key",
            ),
            (
                "object_assign_uncalled_alias",
                "import QtQuick\nItem { function f(patch) { var oa = Object.assign; return oa({}, patch); } }\n",
                "Object.assign rejected",
            ),
            (
                "object_assign_bracket_access",
                'import QtQuick\nItem { function f(patch) { return Object["assign"]({}, patch); } }\n',
                "computed member access on Object rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_rule4_object_assign_positive_controls(self) -> None:
        self._assert_allowed(
            "object_assign_fresh_empty_literal",
            "import QtQuick\nItem { function f(src) { return Object.assign({}, src); } }\n",
        )
        self._assert_allowed(
            "object_assign_fresh_empty_literal_safe_props",
            'import QtQuick\nItem { function f(src) { return Object.assign({}, src, { label: "ok" }); } }\n',
        )

    # ── Rule 5: COMP_ASSIGN in funktionslokales {}/[] Literal ────────────────
    def test_rule5_comp_assign_mutations_stay_red(self) -> None:
        cases = [
            (
                "comp_assign_qml_property_target",
                "import QtQuick\nItem { property var cache: ({}); function f(k, v) { cache[k] = v; } }\n",
                "computed member assignment rejected",
            ),
            (
                "comp_assign_outer_root_target",
                "import QtQuick\nItem { id: root; function f(k, v) { root[k] = v; } }\n",
                "computed member assignment rejected",
            ),
            (
                "comp_assign_block_var_escaped_outer_scope",
                "import QtQuick\nItem { function f(c, k, v) { if (c) { var m = {}; } m[k] = v; } }\n",
                "computed member assignment rejected",
            ),
            (
                "comp_assign_block_var_sibling_block",
                "import QtQuick\nItem { function f(a, b, k, v) { if (a) { var m = {}; } if (b) { m[k] = v; } } }\n",
                "computed member assignment rejected",
            ),
            (
                "comp_assign_block_var_shadows_qml_property",
                "import QtQuick\nItem { property var m: ({}); function f(k, v) { if (true) { var m = {}; m[k] = v; } } }\n",
                "computed member assignment rejected",
            ),
            (
                "comp_assign_block_var_shadows_qml_id",
                "import QtQuick\nItem { Loader { id: m } function f(k, v) { if (true) { var m = {}; m[k] = v; } } }\n",
                "computed member assignment rejected",
            ),
            (
                "comp_assign_block_var_rebound_later",
                "import QtQuick\nItem { id: root; function f(c, k, v) { if (c) { var m = {}; m[k] = v; } m = root; } }\n",
                "computed member assignment rejected",
            ),
            (
                "comp_assign_block_var_declared_twice",
                "import QtQuick\nItem { function f(a, b, k, v) { if (a) { var m = {}; m[k] = v; } if (b) { var m = {}; } } }\n",
                "computed member assignment rejected",
            ),
            (
                "comp_assign_block_var_aliased_init",
                "import QtQuick\nItem { function f(c, existingObj, k, v) { if (c) { var m = existingObj; m[k] = v; } } }\n",
                "computed member assignment rejected",
            ),
            (
                "comp_assign_block_var_in_hoisted_func_decl",
                "import QtQuick\nItem { function f(c, k, v) { if (c) { inner(); var m = {}; function inner() { m[k] = v; } } } }\n",
                "computed member assignment rejected",
            ),
            (
                "comp_assign_block_let_not_allowed",
                "import QtQuick\nItem { function f(c, k, v) { if (c) { let m = {}; m[k] = v; } } }\n",
                "computed member assignment rejected",
            ),
            (
                "comp_assign_switch_case_fallthrough",
                "import QtQuick\nItem { function f(x, k, v) { switch (x) { case 1: var m = {}; break; case 2: m[k] = v; break; } } }\n",
                "computed member assignment rejected",
            ),
            (
                "comp_assign_before_block_var_decl",
                "import QtQuick\nItem { function f(c, k, v) { if (c) { m[k] = v; var m = {}; } } }\n",
                "computed member assignment rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_rule5_comp_assign_positive_controls(self) -> None:
        self._assert_allowed(
            "comp_assign_block_local_object_literal",
            "import QtQuick\nItem { function f(c, k, v) { if (c) { var m = {}; m[k] = v; return m; } return null; } }\n",
        )
        self._assert_allowed(
            "comp_assign_block_local_array_literal",
            "import QtQuick\nItem { function f(c, i, v) { if (c) { var arr = []; arr[i] = v; return arr; } return null; } }\n",
        )
        self._assert_allowed(
            "comp_assign_block_local_object_assign_empty",
            "import QtQuick\nItem { function f(c, src, k, v) { if (c) { var copy = Object.assign({}, src); copy[k] = v; return copy; } return null; } }\n",
        )
        self._assert_allowed(
            "comp_assign_block_local_callback_closure",
            "import QtQuick\nItem { function f(c, xs) { if (c) { var m = {}; xs.forEach(function (x) { m[x] = true; }); return m; } return null; } }\n",
        )

    # ── R3-Wave 2: type-aware PathSvg.path rule (SVG data string, never URL/file sink) ──
    def test_r3_wave2_pathsvg_path_mutations_stay_red(self) -> None:
        cases = [
            (
                "fileview_dynamic_path_stays_red",
                'import QtQuick\nimport Quickshell.Io\nItem { property string p: "/etc/passwd"; FileView { path: p } }\n',
                "non-literal URL-sink binding rejected",
            ),
            (
                "socket_dynamic_path_stays_red",
                'import QtQuick\nimport Quickshell.Io\nItem { property string s: "/tmp/x.sock"; Socket { path: s } }\n',
                "non-literal URL-sink binding rejected",
            ),
            (
                "loader_dynamic_source_stays_red",
                'import QtQuick\nItem { property string u: "../MacLock/Evil.qml"; Loader { source: u } }\n',
                "non-literal URL-sink binding rejected",
            ),
            (
                "pathsvg_qml_asset_literal_stays_red",
                'import QtQuick\nimport QtQuick.Shapes\nShape { ShapePath { PathSvg { path: "../MacLock/Evil.qml" } } }\n',
                "asset literal:",
            ),
            (
                "pathsvg_resolved_url_escape_stays_red",
                'import QtQuick\nimport QtQuick.Shapes\nShape { ShapePath { PathSvg { path: Qt.resolvedUrl("../MacLock/Evil.qml") } } }\n',
                "Qt.resolvedUrl():",
            ),
            (
                "pathsvg_imperative_assign_stays_red",
                'import QtQuick\nimport QtQuick.Shapes\nItem { property string d: "M 0 0"; Shape { ShapePath { PathSvg { id: ps } } } Component.onCompleted: ps.path = d }\n',
                "non-literal assignment rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_r3_wave2_pathsvg_path_positive_controls(self) -> None:
        self._assert_allowed(
            "pathsvg_dynamic_svg_data_binding",
            'import QtQuick\nimport QtQuick.Shapes\nItem { property string notePath: "M 0 0 L 10 10"; Shape { ShapePath { PathSvg { path: "M 0 0 " + notePath } } } }\n',
        )


    # ── R5-Wave 3: FontLoader static font path & Socket XDG_RUNTIME_DIR path ──
    def test_r5_wave3_font_and_socket_mutations_stay_red(self) -> None:
        cases = [
            (
                "fontloader_qml_suffix_rejected",
                'import QtQuick\nFontLoader { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.local/share/fonts/evil.qml") }\n',
                "FontLoader.source: non-literal URL-sink binding rejected",
            ),
            (
                "fontloader_traversal_rejected",
                'import QtQuick\nFontLoader { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.local/share/fonts/../evil.ttf") }\n',
                "FontLoader.source: non-literal URL-sink binding rejected",
            ),
            (
                "fontloader_wrong_dir_rejected",
                'import QtQuick\nFontLoader { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.config/evil.ttf") }\n',
                "FontLoader.source: non-literal URL-sink binding rejected",
            ),
            (
                "fontloader_evil_env_rejected",
                'import QtQuick\nFontLoader { source: FileUrl.fromPath(Quickshell.env("EVIL_DIR") + "/.local/share/fonts/a.ttf") }\n',
                "FontLoader.source: non-literal URL-sink binding rejected",
            ),
            (
                "fontloader_shadowed_fileurl_rejected",
                'import QtQuick\nItem { function f() { var FileUrl = null; } FontLoader { readonly property var FileUrl: null; source: FileUrl.fromPath(Quickshell.env("HOME") + "/.local/share/fonts/a.ttf") } }\n',
                "FontLoader.source: non-literal URL-sink binding rejected",
            ),
            (
                "fontloader_non_font_on_loader_rejected",
                'import QtQuick\nLoader { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.local/share/fonts/a.ttf") }\n',
                "Loader.source: non-literal URL-sink binding rejected",
            ),
            (
                "socket_traversal_rejected",
                'import QtQuick\nimport Quickshell.Io\nSocket { path: Quickshell.env("XDG_RUNTIME_DIR") + "/../evil.sock" }\n',
                "Socket.path: non-literal URL-sink binding rejected",
            ),
            (
                "socket_qml_suffix_rejected",
                'import QtQuick\nimport Quickshell.Io\nSocket { path: Quickshell.env("XDG_RUNTIME_DIR") + "/evil.qml" }\n',
                "Socket.path: non-literal URL-sink binding rejected",
            ),
            (
                "socket_arbitrary_env_rejected",
                'import QtQuick\nimport Quickshell.Io\nSocket { path: Quickshell.env("EVIL_DIR") + "/a.sock" }\n',
                "Socket.path: non-literal URL-sink binding rejected",
            ),
            (
                "loader_runtime_dir_rejected",
                'import QtQuick\nLoader { source: Quickshell.env("XDG_RUNTIME_DIR") + "/a.sock" }\n',
                "Loader.source: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_r5_wave3_font_and_socket_positive_controls(self) -> None:
        self._assert_allowed(
            "fontloader_static_ttf",
            'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nFontLoader { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.local/share/fonts/Nunito/Nunito.ttf") }\n',
        )
        self._assert_allowed(
            "fontloader_static_otf",
            'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nFontLoader { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.local/share/fonts/OpenRunde/OpenRunde.otf") }\n',
        )
        self._assert_allowed(
            "socket_xdg_runtime_ternary",
            'import QtQuick\nimport Quickshell.Io\nSocket { path: Quickshell.env("XDG_RUNTIME_DIR") ? Quickshell.env("XDG_RUNTIME_DIR") + "/macshell-helium-audio.sock" : "" }\n',
        )


    # ── R6-Wave 5: XDG_STATE_HOME config base, strict face & icon fallback ──
    def test_r6_wave5_xdg_state_home_base_mutations_stay_red(self) -> None:
        cases = [
            (
                "xdg_state_dynamic_suffix",
                'import QtQuick\nimport Quickshell.Io\nItem { property string tail: "settings.toml"; FileView { path: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/noctalia/" + tail } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "xdg_state_traversal_literal",
                'import QtQuick\nimport Quickshell.Io\nItem { FileView { path: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/../secret.toml" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "xdg_state_wrong_fallback_suffix",
                'import QtQuick\nimport Quickshell.Io\nItem { FileView { path: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/other")) + "/noctalia/settings.toml" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "xdg_state_wrong_env_or",
                'import QtQuick\nimport Quickshell.Io\nItem { FileView { path: (Quickshell.env("EVIL_STATE") || (Quickshell.env("HOME") + "/.local/state")) + "/noctalia/settings.toml" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "xdg_state_dynamic_fallback_segment",
                'import QtQuick\nimport Quickshell.Io\nItem { property string seg: "state"; FileView { path: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + seg)) + "/noctalia/settings.toml" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "xdg_state_reversed_or",
                'import QtQuick\nimport Quickshell.Io\nItem { FileView { path: ((Quickshell.env("HOME") + "/.local/state") || Quickshell.env("XDG_STATE_HOME")) + "/noctalia/settings.toml" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "xdg_state_shadowed_quickshell_property",
                'import QtQuick\nimport Quickshell.Io\nItem { property var Quickshell: ({ env: function(x) { return x; } }); FileView { path: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/noctalia/settings.toml" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "config_base_property_var_root_shadow",
                'import QtQuick\nimport Quickshell.Io\nItem { property var root: ({ home: "/tmp" }); FileView { path: root.home + "/a.json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_r6_wave5_xdg_state_home_base_positive_controls(self) -> None:
        self._assert_allowed(
            "xdg_state_exact_fallback",
            'import QtQuick\nimport Quickshell.Io\nItem { FileView { path: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/noctalia/settings.toml" } }\n',
        )

    def test_r6_wave5_dynamic_genie_rejected_without_allowlist(self) -> None:
        cases = [
            (
                "genie_exact_dynamic_expression_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; readonly property string genieRuntime: "/run/user/1000"; property var win: ({ modelData: { name: "App" } }); FileView { path: root.genieRuntime + "/macshell-dock-rects-" + String(win.modelData.name).replace(/[^a-zA-Z0-9_.-]/g, "_") + ".json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "genie_property_var_root_shadow_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { property var root: ({ genieRuntime: "/etc" }); property var win: ({ modelData: { name: "App" } }); FileView { path: root.genieRuntime + "/macshell-dock-rects-" + String(win.modelData.name).replace(/[^a-zA-Z0-9_.-]/g, "_") + ".json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_r6_wave5_home_face_source_mutations_stay_red(self) -> None:
        cases = [
            (
                "face_wrong_literal_suffix",
                'import QtQuick\nItem { property var upic: ({ ver: 1 }); Image { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.bashrc") + "?" + upic.ver } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "face_traversal_literal",
                'import QtQuick\nItem { property var upic: ({ ver: 1 }); Image { source: FileUrl.fromPath(Quickshell.env("HOME") + "/../.face") + "?" + upic.ver } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "face_arbitrary_env",
                'import QtQuick\nItem { property var upic: ({ ver: 1 }); Image { source: FileUrl.fromPath(Quickshell.env("EVIL") + "/.face") + "?" + upic.ver } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "face_query_dynamic_call",
                'import QtQuick\nItem { property var upic: ({ ver: 1 }); Image { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.face") + "?" + String(upic.ver) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "face_query_concat_expression",
                'import QtQuick\nItem { property var upic: ({ ver: 1 }); property string extra: "x"; Image { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.face") + "?" + (upic.ver + extra) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "face_arbitrary_concat_suffix",
                'import QtQuick\nItem { property string dyn: "/etc/passwd"; Image { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.face") + dyn } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "face_shadowed_fileurl",
                'import QtQuick\nItem { property var FileUrl: ({ fromPath: function(x) { return x; } }); property var upic: ({ ver: 1 }); Image { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.face") + "?" + upic.ver } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "face_shadowed_quickshell_property",
                'import QtQuick\nItem { property var Quickshell: ({ env: function(x) { return x; } }); property var upic: ({ ver: 1 }); Image { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.face") + "?" + upic.ver } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_r6_wave5_home_face_source_positive_controls(self) -> None:
        self._assert_allowed(
            "face_exact_query_cachebuster",
            'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { property var upic: ({ ver: 1 }); Image { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.face") + "?" + upic.ver } }\n',
        )
        self._assert_allowed(
            "face_direct_from_path_source",
            'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { Image { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.face") } }\n',
        )

    def test_r6_wave5_icon_path_string_fallback_mutations_stay_red(self) -> None:
        cases = [
            (
                "icon_path_dynamic_second_arg",
                'import QtQuick\nItem { property string fb: "folder"; Image { source: Quickshell.iconPath("folder", fb) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_call_second_arg",
                'import QtQuick\nItem { function fb() { return "folder"; } Image { source: Quickshell.iconPath("folder", fb()) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_traversal_second_arg",
                'import QtQuick\nItem { Image { source: Quickshell.iconPath("folder", "../evil") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_file_url_second_arg",
                'import QtQuick\nItem { Image { source: Quickshell.iconPath("folder", "file:///etc/passwd") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_slash_second_arg",
                'import QtQuick\nItem { Image { source: Quickshell.iconPath("folder", "dir/evil") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_shadowed_quickshell_property",
                'import QtQuick\nItem { property var Quickshell: ({ iconPath: function(a, b) { return b; } }); Image { source: Quickshell.iconPath("folder", "application-x-executable") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_r6_wave5_literal_ternary_icon_path_positive_control(self) -> None:
        self._assert_allowed(
            "image_ternary_literal_icon_paths_string_fallback",
            'import QtQuick\nItem { property bool isDir: true; Image { source: isDir ? Quickshell.iconPath("folder", "application-x-executable") : Quickshell.iconPath("text-x-generic", "application-x-executable") } }\n',
        )
        self._assert_allowed(
            "icon_path_literal_string_fallback",
            'import QtQuick\nItem { Image { source: Quickshell.iconPath("folder", "application-x-executable") } }\n',
        )
        self._assert_allowed(
            "icon_path_literal_check_only_forms",
            'import QtQuick\nItem { property bool isDir: true; Image { source: isDir ? Quickshell.iconPath("folder", true) : Quickshell.iconPath("text-x-generic", true) } }\n',
        )



    def test_media_fileurl_source_mutations_stay_red(self) -> None:
        cases = [
            (
                "loader_source_frompath_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { property string p: "/tmp/a.svg"; Loader { source: FileUrl.fromPath(p) } }\n',
                "Loader.source: non-literal URL-sink binding rejected",
            ),
            (
                "item_source_frompath_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { property string p: "/tmp/a.svg"; Item { source: FileUrl.fromPath(p) } }\n',
                "Item.source: non-literal URL-sink binding rejected",
            ),
            (
                "fontloader_source_frompath_nonfont_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nFontLoader { source: FileUrl.fromPath("/tmp/a.ttf") }\n',
                "FontLoader.source: non-literal URL-sink binding rejected",
            ),
            (
                "socket_path_frompath_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nimport Quickshell.Io\nItem { property string p: "/tmp/a.sock"; Socket { path: FileUrl.fromPath(p) } }\n',
                "Socket.path: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_shadowed_fileurl_property_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { property var FileUrl: ({ fromPath: function(x) { return x; } }); Image { source: FileUrl.fromPath("/etc/passwd") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_shadowed_fileurl_string_property_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { property string FileUrl: "x"; Image { source: FileUrl.fromPath("/etc/passwd") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_shadowed_fileurl_id_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { FileUrl { id: FileUrl } Image { source: FileUrl.fromPath("/etc/passwd") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_ternary_wrong_false_literal_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { Image { source: true ? FileUrl.fromPath("/tmp/a.png") : "x" } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_ternary_missing_false_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { Image { source: true ? FileUrl.fromPath("/tmp/a.png") : null } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_ternary_nested_cond_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { property bool c: true; Image { source: c ? (c ? FileUrl.fromPath("/tmp/a.png") : "") : "" } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_wrapper_call_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { function fileUrl(p) { return FileUrl.fromPath(p); } Image { source: fileUrl("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_added_suffix_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { Image { source: FileUrl.fromPath("/tmp/a.png") + "?v=1" } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_method_alias_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { Image { source: FileUrl["fromPath"]("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "mediaplayer_source_ternary_second_frompath_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { property bool c: true; MediaPlayer { source: c ? FileUrl.fromPath("/tmp/a.mp3") : FileUrl.fromPath("/tmp/b.mp3") } }\n',
                "MediaPlayer.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_missing_fileurl_import_rejected",
                'import QtQuick\nItem { Image { source: FileUrl.fromPath("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_wrong_fileurl_import_rejected",
                'import QtQuick\nimport "shared/Other.js" as FileUrl\nItem { Image { source: FileUrl.fromPath("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_qml_method_fileurl_shadow_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { function FileUrl() { return ""; } Image { source: FileUrl.fromPath("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_evil_prefix_fileurl_import_rejected",
                'import QtQuick\nimport "evil/shared/FileUrl.js" as FileUrl\nItem { Image { source: FileUrl.fromPath("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_duplicate_fileurl_import_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nimport "shared/FileUrl.js" as FileUrl\nItem { Image { source: FileUrl.fromPath("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "image_source_duplicate_canonical_and_evil_fileurl_import_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nimport "evil/shared/FileUrl.js" as FileUrl\nItem { Image { source: FileUrl.fromPath("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "local_fileurl_child_object_wrapper_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { id: root; Item { function localFileUrl(path) { return FileUrl.fromPath(path); } } Image { source: root.localFileUrl("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "local_fileurl_shadowed_fileurl_property_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { id: root; property var FileUrl: ({ fromPath: function(x) { return x; } }); function localFileUrl(path) { return FileUrl.fromPath(path); } Image { source: root.localFileUrl("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "local_fileurl_shadowed_fileurl_id_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { id: root; function localFileUrl(path) { return FileUrl.fromPath(path); } Item { id: FileUrl } Image { source: root.localFileUrl("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "local_fileurl_shadowed_rootid_property_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { id: root; property string root: "x"; function localFileUrl(path) { return FileUrl.fromPath(path); } Image { source: root.localFileUrl("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "local_fileurl_root_property_rejected",
                'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { id: root; property string localFileUrl: "x"; function localFileUrl(path) { return FileUrl.fromPath(path); } Image { source: root.localFileUrl("/tmp/a.png") } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_media_fileurl_source_positive_controls(self) -> None:
        for label, typ in (("image", "Image"), ("animated_image", "AnimatedImage"), ("media_player", "MediaPlayer")):
            self._assert_allowed(
                f"{label}_direct_frompath",
                f'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem {{ property string p: "/tmp/a.png"; {typ} {{ source: FileUrl.fromPath(p) }} }}\n',
            )
            self._assert_allowed(
                f"{label}_ternary_frompath_empty",
                f'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem {{ property bool c: true; property string p: "/tmp/a.png"; {typ} {{ source: c ? FileUrl.fromPath(p) : "" }} }}\n',
            )
        self._assert_allowed(
            "image_direct_parent_relative_fileurl_import",
            'import QtQuick\nimport "../shared/FileUrl.js" as FileUrl\nItem { property string p: "/tmp/a.png"; Image { source: FileUrl.fromPath(p) } }\n',
        )
        self._assert_allowed(
            "image_root_local_fileurl_wrapper",
            'import QtQuick\nimport "shared/FileUrl.js" as FileUrl\nItem { id: root; function localFileUrl(path) { return FileUrl.fromPath(path); } Image { source: root.localFileUrl("/tmp/a.png") } }\n',
        )

    def test_sysfs_backlight_path_mutations_stay_red(self) -> None:
        cases = [
            (
                "sysfs_wrong_prefix_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string brightDev: "intel"; FileView { path: root.brightDev ? "/sys/class/leds/" + root.brightDev + "/brightness" : "" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sysfs_wrong_suffix_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string brightDev: "intel"; FileView { path: root.brightDev ? "/sys/class/backlight/" + root.brightDev + "/uevent" : "" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sysfs_suffix_prefix_extension_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string brightDev: "intel"; FileView { path: root.brightDev ? "/sys/class/backlight/" + root.brightDev + "/brightness_x" : "" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sysfs_nonempty_else_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string brightDev: "intel"; FileView { path: root.brightDev ? "/sys/class/backlight/" + root.brightDev + "/brightness" : "/tmp/x" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sysfs_dynamic_chain_call_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string brightDev: "intel"; function dev() { return root.brightDev; } FileView { path: dev() ? "/sys/class/backlight/" + dev() + "/brightness" : "" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sysfs_chain_binary_expression_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string brightDev: "intel"; FileView { path: root.brightDev ? "/sys/class/backlight/" + (root.brightDev + "") + "/brightness" : "" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sysfs_chain_bracket_access_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property var devs: ({ a: "intel" }); property string brightDev: "intel"; FileView { path: root.brightDev ? "/sys/class/backlight/" + devs["a"] + "/brightness" : "" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sysfs_shadowed_root_property_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { property var root: ({ brightDev: "intel" }); FileView { path: root.brightDev ? "/sys/class/backlight/" + root.brightDev + "/brightness" : "" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sysfs_socket_not_fileview_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string brightDev: "intel"; Socket { path: root.brightDev ? "/sys/class/backlight/" + root.brightDev + "/brightness" : "" } }\n',
                "Socket.path: non-literal URL-sink binding rejected",
            ),
            (
                "sysfs_reversed_ternary_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string brightDev: "intel"; FileView { path: root.brightDev === "" ? "" : "/sys/class/backlight/" + root.brightDev + "/brightness" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

    def test_sysfs_backlight_path_positive_controls(self) -> None:
        for suffix in ("/brightness", "/max_brightness"):
            self._assert_allowed(
                f"sysfs_root_brightdev{suffix.replace('/', '_')}",
                f'import QtQuick\nimport Quickshell.Io\nItem {{ id: root; property string brightDev: "intel_backlight"; FileView {{ path: root.brightDev ? "/sys/class/backlight/" + root.brightDev + "{suffix}" : "" }} }}\n',
            )
        self._assert_allowed(
            "sysfs_member_chain_brightdev",
            'import QtQuick\nimport Quickshell.Io\nItem { id: root; readonly property var backlight: ({ dev: "intel_backlight" }); FileView { path: root.backlight.dev ? "/sys/class/backlight/" + root.backlight.dev + "/brightness" : "" } }\n',
        )
    def test_icon_path_check_only_and_sanitized_icon_name_mutations_stay_red(self) -> None:
        cases = [
            (
                "icon_path_dynamic_check_only_arg",
                'import QtQuick\nItem { property bool b: true; Image { source: Quickshell.iconPath("folder", b) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_number_check_only_arg",
                'import QtQuick\nItem { Image { source: Quickshell.iconPath("folder", 1) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_dynamic_unsanitized_name",
                'import QtQuick\nItem { property string name: "x"; Image { source: Quickshell.iconPath("folder_color_" + name, true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_sanitized_wrong_regex",
                'import QtQuick\nItem { property string name: "x"; Image { source: Quickshell.iconPath(("folder_color_" + name).replace(/[^A-Za-z0-9_]/g, "_"), true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_sanitized_missing_global_flag",
                'import QtQuick\nItem { property string name: "x"; Image { source: Quickshell.iconPath(("folder_color_" + name).replace(/[^A-Za-z0-9_-]/, "_"), true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_sanitized_wrong_replacement",
                'import QtQuick\nItem { property string name: "x"; Image { source: Quickshell.iconPath(("folder_color_" + name).replace(/[^A-Za-z0-9_-]/g, "-"), true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_sanitized_authority_slash_literal_part",
                'import QtQuick\nItem { Image { source: Quickshell.iconPath(("folder_color_" + "dir/evil").replace(/[^A-Za-z0-9_-]/g, "_"), true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_sanitized_dotdot_literal_part",
                'import QtQuick\nItem { Image { source: Quickshell.iconPath(("folder_color_" + "..").replace(/[^A-Za-z0-9_-]/g, "_"), true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_sanitized_qml_literal_part",
                'import QtQuick\nItem { Image { source: Quickshell.iconPath(("folder_color_" + "evil.qml").replace(/[^A-Za-z0-9_-]/g, "_"), true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_sanitized_shadowed_name",
                'import QtQuick\nItem { property string name: "x"; property string root: "x"; Image { source: Quickshell.iconPath(("folder_color_" + root.name).replace(/[^A-Za-z0-9_-]/g, "_"), true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_literal_traversal",
                'import QtQuick\nItem { Image { source: Quickshell.iconPath("../evil", true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_literal_qml_suffix",
                'import QtQuick\nItem { Image { source: Quickshell.iconPath("evil.qml", true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_sanitized_bare_member_without_coercion",
                'import QtQuick\nItem { QtObject { id: obj; property var name: ({ replace: function() { return ""; } }) } Image { source: Quickshell.iconPath(obj.name.replace(/[^A-Za-z0-9_-]/g, "_"), true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_sanitized_bare_string_property_without_coercion",
                'import QtQuick\nItem { QtObject { id: obj; property string name: "x" } Image { source: Quickshell.iconPath(obj.name.replace(/[^A-Za-z0-9_-]/g, "_"), true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_sanitized_add_without_string_coercion",
                'import QtQuick\nItem { QtObject { id: obj; property string a: "folder_color_"; property string b: "x" } Image { source: Quickshell.iconPath((obj.a + obj.b).replace(/[^A-Za-z0-9_-]/g, "_"), true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_sanitized_shadowed_string_method",
                'import QtQuick\nItem { function String(v) { return ({ replace: function() { return v; } }); } QtObject { id: obj; property string name: "x" } Image { source: Quickshell.iconPath(String(obj.name).replace(/[^A-Za-z0-9_-]/g, "_"), true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_conditional_dynamic_ok_check_only_ko",
                'import QtQuick\nItem { property bool b: true; property string dynSrc: "file:///etc/passwd"; Image { source: b ? dynSrc : Quickshell.iconPath("folder", true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
            (
                "icon_path_conditional_literal_escape_ok_check_only_ko",
                'import QtQuick\nItem { property bool b: true; Image { source: b ? "/etc/passwd" : Quickshell.iconPath("folder", true) } }\n',
                "Image.source: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)
        self._assert_allowed(
            "icon_path_sanitized_dynamic_member_chain",
            'import QtQuick\nItem { id: root; Item { id: glyphSheet; property string tint: "blue" } Image { source: Quickshell.iconPath(("folder_color_" + (glyphSheet.tint || "blue")).replace(/[^A-Za-z0-9_-]/g, "_"), true) } }\n',
        )
        self._assert_allowed(
            "icon_path_sanitized_string_call_coercion",
            'import QtQuick\nItem { QtObject { id: obj; property string name: "folder_color_x" } Image { source: Quickshell.iconPath(String(obj.name).replace(/[^A-Za-z0-9_-]/g, "_"), true) } }\n',
        )
        self._assert_allowed(
            "icon_path_sanitized_empty_string_add_coercion",
            'import QtQuick\nItem { QtObject { id: obj; property string name: "folder_color_x" } Image { source: Quickshell.iconPath(("" + obj.name).replace(/[^A-Za-z0-9_-]/g, "_"), true) } }\n',
        )

    def test_sysfs_sensor_path_mutations_stay_red(self) -> None:
        cases = [
            (
                "sensor_wrong_prefix_drm",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string zone: "0"; FileView { path: "/sys/class/leds/" + root.zone + "/temp" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sensor_wrong_suffix_thermal",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string zone: "0"; FileView { path: "/sys/class/thermal/thermal_zone" + root.zone + "/temp_x" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sensor_dynamic_chain_call",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string zone: "0"; function z() { return root.zone; } FileView { path: "/sys/class/thermal/thermal_zone" + z() + "/temp" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sensor_binary_chain_not_pure",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string zone: "0"; FileView { path: "/sys/class/thermal/thermal_zone" + (root.zone + "") + "/temp" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sensor_bracket_chain_rejected",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property var zones: ["0"]; FileView { path: "/sys/class/thermal/thermal_zone" + root.zones[0] + "/temp" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sensor_shadowed_root_property",
                'import QtQuick\nimport Quickshell.Io\nItem { property var root: ({ gpuPath: "card0" }); FileView { path: "/sys/class/drm/" + root.gpuPath } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sensor_modeldata_shadowed_on_delegate",
                'import QtQuick\nimport Quickshell.Io\nItem { Instantiator { delegate: FileView { required property string modelData; path: "/sys/class/thermal/thermal_zone" + modelData + "/temp" } } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sensor_modeldata_shadowed_on_root",
                'import QtQuick\nimport Quickshell.Io\nItem { property string modelData: "0"; Instantiator { delegate: FileView { path: "/sys/class/thermal/thermal_zone" + modelData + "/temp" } } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "sensor_nonempty_else",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string p: "card0"; FileView { path: root.p ? "/sys/class/drm/" + root.p : "/tmp/x" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)
        self._assert_allowed(
            "sensor_thermal_modeldata_delegate",
            'import QtQuick\nimport Quickshell.Io\nItem { id: root; Instantiator { model: root ? ["0", "1"] : []; delegate: FileView { path: "/sys/class/thermal/thermal_zone" + modelData + "/temp" } } }\n',
        )
        self._assert_allowed(
            "sensor_drm_root_chain",
            'import QtQuick\nimport Quickshell.Io\nItem { id: root; property var src: ({ gpu: "RC6", gpuPath: "card0" }); FileView { path: root.src && root.src.gpu !== "NVIDIA" ? "/sys/class/drm/" + root.src.gpuPath : "" } }\n',
        )

    def test_sanitized_runtime_json_path_mutations_stay_red(self) -> None:
        good = 'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string genieRuntime: "/run/user/1000"; QtObject { id: win; property var modelData: ({ name: "a/b" }) }\nFileView { path: root.genieRuntime + "/macshell-dock-rects-" + String(win.modelData.name).replace(/[^a-zA-Z0-9_.-]/g, "_") + ".json" } }\n'
        self._assert_allowed("runtime_json_sanitized_exact_form", good)
        self._assert_allowed(
            "runtime_json_sanitized_empty_literal_coercion",
            'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string genieRuntime: "/run/user/1000"; QtObject { id: win; property var modelData: ({ name: "a/b" }) }\nFileView { path: root.genieRuntime + "/macshell-dock-rects-" + ("" + win.modelData.name).replace(/[^a-zA-Z0-9_.-]/g, "_") + ".json" } }\n',
        )
        cases = [
            (
                "runtime_json_unsanitized_name",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string genieRuntime: "/run/user/1000"; property var win: ({ name: "a/b" }); FileView { path: root.genieRuntime + "/macshell-dock-rects-" + win.name + ".json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "runtime_json_regex_allows_slash",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string genieRuntime: "/run/user/1000"; property var win: ({ name: "a/b" }); FileView { path: root.genieRuntime + "/macshell-dock-rects-" + String(win.name).replace(/[^a-zA-Z0-9_.-]/g, "_") + ".qml" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "runtime_json_wrong_regex_dot_allowed_only",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string genieRuntime: "/run/user/1000"; property var win: ({ name: "a/b" }); FileView { path: root.genieRuntime + "/macshell-dock-rects-" + String(win.name).replace(/[^a-zA-Z0-9_]/g, "_") + ".json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "runtime_json_wrong_replacement",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string genieRuntime: "/run/user/1000"; property var win: ({ name: "a/b" }); FileView { path: root.genieRuntime + "/macshell-dock-rects-" + String(win.name).replace(/[^a-zA-Z0-9_.-]/g, "-") + ".json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "runtime_json_traversal_prefix",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string genieRuntime: "/run/user/1000"; property var win: ({ name: "a" }); FileView { path: root.genieRuntime + "/../macshell-dock-rects-" + String(win.name).replace(/[^a-zA-Z0-9_.-]/g, "_") + ".json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "runtime_json_shadowed_root",
                'import QtQuick\nimport Quickshell.Io\nItem { property var root: ({ genieRuntime: "/tmp" }); property var win: ({ name: "a" }); FileView { path: root.genieRuntime + "/macshell-dock-rects-" + String(win.name).replace(/[^a-zA-Z0-9_.-]/g, "_") + ".json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "runtime_json_shadowed_name",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string genieRuntime: "/run/user/1000"; property string name: "a"; FileView { path: root.genieRuntime + "/macshell-dock-rects-" + String(name).replace(/[^a-zA-Z0-9_.-]/g, "_") + ".json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "runtime_json_wrong_runtime_base",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string runtimeDir: "/run/user/1000"; property var win: ({ name: "a" }); FileView { path: root.runtimeDir + "/macshell-dock-rects-" + String(win.name).replace(/[^a-zA-Z0-9_.-]/g, "_") + ".json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "runtime_json_dynamic_replacement",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string genieRuntime: "/run/user/1000"; property var win: ({ name: "a" }); property string r: "_"; FileView { path: root.genieRuntime + "/macshell-dock-rects-" + String(win.name).replace(/[^a-zA-Z0-9_.-]/g, root.r) + ".json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "runtime_json_bare_member_without_coercion",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string genieRuntime: "/run/user/1000"; QtObject { id: win; property var modelData: ({ name: ({ replace: function() { return "x"; } }) }) } FileView { path: root.genieRuntime + "/macshell-dock-rects-" + win.modelData.name.replace(/[^a-zA-Z0-9_.-]/g, "_") + ".json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
            (
                "runtime_json_add_without_string_literal_coercion",
                'import QtQuick\nimport Quickshell.Io\nItem { id: root; property string genieRuntime: "/run/user/1000"; QtObject { id: win; property var modelData: ({ name: "a" }) } FileView { path: root.genieRuntime + "/macshell-dock-rects-" + (win.modelData.name + win.modelData.name).replace(/[^a-zA-Z0-9_.-]/g, "_") + ".json" } }\n',
                "FileView.path: non-literal URL-sink binding rejected",
            ),
        ]
        for label, src, msg in cases:
            self._assert_rejected(label, src, msg)

if __name__ == "__main__":
    unittest.main()
