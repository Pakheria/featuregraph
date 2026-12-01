import json
import tempfile
import unittest
from pathlib import Path

from featuregraph.core.dependency_resolver import DependencyResolver
from featuregraph.core.graph import FeatureGraph
from featuregraph.core.parser_generic import GenericFeatureParser
from featuregraph.core.parser_ts import TypeScriptFeatureParser
from featuregraph.core.scanner import WorkspaceScanner
from featuregraph.formatters.json_formatter import JSONFormatter


def _scan(files: dict[str, str]):
    """Scan a temp tree built from {rel_path: text}; returns (graph_dict, scanner)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        for name, text in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        scanner = WorkspaceScanner(root)
        return scanner.scan().to_dict(), scanner


class TestPythonImportAliases(unittest.TestCase):
    def test_module_alias_call_resolves_original_symbol(self):
        data, _ = _scan({
            "auth_mod.py": "# @feature [AUTH-01] Guard\ndef require_admin(): pass\n",
            "api.py": (
                "import auth_mod as auth\n"
                "\n"
                "# @feature [API-01] Route\n"
                "def route():\n"
                "    return auth.require_admin()\n"
            ),
        })
        self.assertIn("AUTH-01", data["API-01"].get("depends_on", []))

    def test_from_import_alias_call_resolves_original_symbol(self):
        data, _ = _scan({
            "auth_mod.py": "# @feature [AUTH-01] Guard\ndef require_admin(): pass\n",
            "api.py": (
                "from auth_mod import require_admin as guard\n"
                "\n"
                "# @feature [API-01] Route\n"
                "def route():\n"
                "    return guard()\n"
            ),
        })
        self.assertIn("AUTH-01", data["API-01"].get("depends_on", []))


class TestPythonDependencyInjection(unittest.TestCase):
    def test_depends_argument_resolves_dependency(self):
        data, _ = _scan({
            "auth.py": "# @feature [AUTH-01] Guard\ndef require_admin(): pass\n",
            "api.py": (
                "from fastapi import Depends\n"
                "from auth import require_admin\n"
                "\n"
                "# @feature [API-01] Route\n"
                "def route(user=Depends(require_admin)):\n"
                "    pass\n"
            ),
        })
        self.assertIn("AUTH-01", data["API-01"].get("depends_on", []))

    def test_qualified_fastapi_depends_argument_resolves_dependency(self):
        data, _ = _scan({
            "auth.py": "# @feature [SEC-01] Guard\ndef require_admin(): pass\n",
            "api.py": (
                "import fastapi\n"
                "from auth import require_admin\n"
                "\n"
                "# @feature [API-01] Route\n"
                "def route(user=fastapi.Depends(require_admin)):\n"
                "    pass\n"
            ),
        })
        self.assertIn("SEC-01", data["API-01"].get("depends_on", []))

    def test_security_wrapper_argument_resolves_dependency(self):
        data, _ = _scan({
            "auth.py": "# @feature [SEC-01] Guard\ndef require_admin(): pass\n",
            "api.py": (
                "from fastapi import Security\n"
                "from auth import require_admin\n"
                "\n"
                "# @feature [API-01] Route\n"
                "def route(user=Security(require_admin)):\n"
                "    pass\n"
            ),
        })
        self.assertIn("SEC-01", data["API-01"].get("depends_on", []))


class TestPythonDecoratorsAndBases(unittest.TestCase):
    def test_bare_decorator_wires_dependency_through_tag_span(self):
        data, _ = _scan({
            "auth.py": "# @feature [AUTH-01] Guard\ndef require_auth(): pass\n",
            "api.py": (
                "from auth import require_auth\n"
                "\n"
                "# @feature [API-01] Route\n"
                "@require_auth\n"
                "def route():\n"
                "    pass\n"
            ),
        })
        self.assertIn("AUTH-01", data["API-01"].get("depends_on", []))

    def test_decorator_call_wires_dependency(self):
        data, _ = _scan({
            "rbac.py": "# @feature [RBAC-01] Role gate\ndef require_role(role): pass\n",
            "api.py": (
                "from rbac import require_role\n"
                "\n"
                "# @feature [API-01] Route\n"
                "@require_role(\"admin\")\n"
                "def route():\n"
                "    pass\n"
            ),
        })
        self.assertIn("RBAC-01", data["API-01"].get("depends_on", []))

    def test_class_base_wires_dependency(self):
        data, _ = _scan({
            "mixins.py": "# @feature [MIX-01] Auth mixin\nclass AuthMixin: pass\n",
            "views.py": (
                "from mixins import AuthMixin\n"
                "\n"
                "# @feature [VIEW-01] Admin view\n"
                "class AdminView(AuthMixin):\n"
                "    pass\n"
            ),
        })
        self.assertIn("MIX-01", data["VIEW-01"].get("depends_on", []))
        self.assertIn("MIX-01", data["VIEW-01"].get("depends_on", []))


class TestPythonSyntaxErrorFallback(unittest.TestCase):
    def test_fallback_keeps_path_affinity(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "pkg_a").mkdir()
            (root / "pkg_b").mkdir()
            (root / "pkg_a" / "target.py").write_text("def target(): pass\n")
            (root / "pkg_b" / "target.py").write_text("def target(): pass\n")
            broken = root / "pkg_a" / "broken.py"
            broken.write_text("# @feature [CALLER-01] Caller\ndef caller(:\n    target()\n")

            resolver = DependencyResolver()
            resolver.register_feature_symbols([
                {"feature_id": "A-TARGET", "symbol": "target", "file": str(root / "pkg_a" / "target.py")},
                {"feature_id": "B-TARGET", "symbol": "target", "file": str(root / "pkg_b" / "target.py")},
            ])
            deps = resolver.resolve_file_dependencies(
                broken, [{"feature_id": "CALLER-01", "start_line": 1, "end_line": 3}]
            )
            self.assertEqual(deps["CALLER-01"], {"A-TARGET"})


class TestNonPythonTokenResolution(unittest.TestCase):
    def test_typescript_local_variable_is_not_a_dependency(self):
        data, _ = _scan({
            "helper.ts": "// @feature [HELPER-01] Helper\nexport function helper() { return 1; }\n",
            "use.tsx": (
                "// @feature [USE-01] Use\n"
                "export function useIt() {\n"
                "  const helper = 2;\n"
                "  return helper;\n"
                "}\n"
            ),
        })
        self.assertNotIn("depends_on", data["USE-01"])
        self.assertFalse(data["HELPER-01"].get("called_by"))

    def test_jsx_component_tag_wires_dependency(self):
        data, _ = _scan({
            "Avatar.tsx": "// @feature [UI-AVATAR] Avatar\nexport const Avatar = () => <img />;\n",
            "Profile.tsx": (
                "// @feature [PAGE-01] Profile\n"
                "export const Profile = () => <section><Avatar /></section>;\n"
            ),
        })
        self.assertIn("UI-AVATAR", data["PAGE-01"].get("depends_on", []))

    def test_explicit_import_binding_reference_wires_dependency(self):
        data, _ = _scan({
            "tokens.ts": "// @feature [COLOR-01] Color\nexport const COLOR = 'red';\n",
            "theme.ts": (
                "import { COLOR } from './tokens';\n"
                "// @feature [THEME-01] Theme\n"
                "export const theme = COLOR;\n"
            ),
        })
        self.assertIn("COLOR-01", data["THEME-01"].get("depends_on", []))

    def test_commonjs_require_binding_reference_wires_dependency(self):
        data, _ = _scan({
            "tokens.js": "// @feature [COLOR-01] Color\nexport const COLOR = 'red';\n",
            "theme.js": (
                "const { COLOR } = require('./tokens');\n"
                "// @feature [THEME-01] Theme\n"
                "const theme = COLOR;\n"
            ),
        })
        self.assertIn("COLOR-01", data["THEME-01"].get("depends_on", []))

    def test_extends_class_wires_dependency(self):
        data, _ = _scan({
            "Widget.tsx": "// @feature [WIDGET-01] Widget\nexport class Widget {}\n",
            "Panel.tsx": (
                "// @feature [PANEL-01] Panel\n"
                "export class Panel extends Widget {}\n"
            ),
        })
        self.assertIn("WIDGET-01", data["PANEL-01"].get("depends_on", []))

    def test_go_call_site_wires_dependency(self):
        data, _ = _scan({
            "util.go": "// @feature [GO-UTIL] Util\npackage a\n\nfunc ParseConfig() int { return 1 }\n",
            "boot.go": "// @feature [GO-BOOT] Boot\npackage b\n\nfunc Boot() int { return ParseConfig() }\n",
        })
        self.assertIn("GO-UTIL", data["GO-BOOT"].get("depends_on", []))

    def test_rust_call_site_wires_dependency(self):
        data, _ = _scan({
            "engine.rs": "// @feature [RS-UTIL] Util\npub fn solve() -> i32 { 1 }\n",
            "boot.rs": "// @feature [RS-BOOT] Boot\npub fn run() -> i32 { solve() }\n",
        })
        self.assertIn("RS-UTIL", data["RS-BOOT"].get("depends_on", []))


class TestAutoItemsWiredIntoGraph(unittest.TestCase):
    def test_auto_model_dependency_edge(self):
        data, _ = _scan({
            "tenants/models.py": (
                "class Organization(models.Model):\n"
                "    name = models.CharField(max_length=1)\n"
            ),
            "tenants/views.py": (
                "# @feature [ORG-LIST] List\n"
                "def list_orgs():\n"
                "    return Organization.objects.all()\n"
            ),
        })
        self.assertIn("MODEL-TENANTS-ORGANIZATION", data["ORG-LIST"].get("depends_on", []))

    def test_auto_commonjs_function_dependency_edge(self):
        data, _ = _scan({
            "engine.js": "function loadAll() { return 1; }\n",
            "svc.py": "# @feature [SVC-01] Svc\ndef run():\n    return loadAll()\n",
        })
        self.assertIn("CJS-ENGINE-LOADALL", data["SVC-01"].get("depends_on", []))

    def test_file_level_items_stay_out_of_dependency_inference(self):
        data, _ = _scan({
            "target.sh": "function target() {}\n",
            "svc.py": "# @feature [SVC-01] Svc\ndef run():\n    return target()\n",
        })
        self.assertFalse(data["SVC-01"].get("depends_on"))


class TestTypeScriptExportPatterns(unittest.TestCase):
    def _symbol(self, source: str) -> str:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "thing.tsx"
            path.write_text(source)
            return TypeScriptFeatureParser.parse_file(path)[0]["symbol"]

    def test_default_async_function_export(self):
        self.assertEqual(
            self._symbol("// @feature [A-01] A\nexport default async function Home() {}\n"),
            "Home",
        )

    def test_function_export(self):
        self.assertEqual(self._symbol("// @feature [A-01] A\nexport function Helper() {}\n"), "Helper")

    def test_const_export(self):
        self.assertEqual(self._symbol("// @feature [A-01] A\nexport const Card = () => <div />;\n"), "Card")

    def test_let_export(self):
        self.assertEqual(self._symbol("// @feature [A-01] A\nexport let Counter = 0;\n"), "Counter")

    def test_class_export(self):
        self.assertEqual(self._symbol("// @feature [A-01] A\nexport class Store {}\n"), "Store")

    def test_type_export(self):
        self.assertEqual(self._symbol("// @feature [A-01] A\nexport type Props = {};\n"), "Props")

    def test_interface_export(self):
        self.assertEqual(self._symbol("// @feature [A-01] A\nexport interface Shape {}\n"), "Shape")

    def test_enum_export(self):
        self.assertEqual(self._symbol("// @feature [A-01] A\nexport enum Mode { A }\n"), "Mode")


class TestTypeScriptJsxArrowSpan(unittest.TestCase):
    def test_jsx_arrow_span_tracks_balanced_parentheses(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "card.tsx"
            path.write_text(
                "// @feature [CARD-01] Card\n"
                "export const Card = () => (\n"
                "  <div>\n"
                "    {title}\n"
                "  </div>\n"
                ");\n"
                "const after = 1;\n"
            )
            item = TypeScriptFeatureParser.parse_file(path)[0]
            self.assertEqual((item["start_line"], item["end_line"]), (1, 6))


class TestAutoIndexingTsFiles(unittest.TestCase):
    def test_untagged_tsx_uses_ts_prefix(self):
        data, scanner = _scan({"widgets.tsx": "export const Widget = () => <div />;\n"})
        self.assertIn("TS-WIDGETS-WIDGET", data)
        self.assertEqual(scanner.scan_meta()["file_level_files"], 0)

    def test_untagged_ts_uses_ts_prefix(self):
        data, _ = _scan({"engine.ts": "export function boot() { return 1; }\n"})
        self.assertIn("TS-ENGINE-BOOT", data)

    def test_untagged_jsx_uses_ts_prefix(self):
        data, _ = _scan({"card.jsx": "export const Card = () => <div />;\n"})
        self.assertIn("TS-CARD-CARD", data)

    def test_untagged_ts_preserves_declaration_spans(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "blocks.tsx"
            path.write_text(
                "export async function loader(): Promise<void> { return; }\n"
                "export class Store {}\n"
                "export const Panel = () => {\n"
                "  return <div>{1}</div>;\n"
                "};\n"
            )
            spans = {
                item["symbol"]: (item["start_line"], item["end_line"])
                for item in TypeScriptFeatureParser.parse_file(path)
            }
            self.assertEqual(spans["loader"], (1, 1))
            self.assertEqual(spans["Store"], (2, 2))
            self.assertEqual(spans["Panel"], (3, 5))

    def test_untagged_js_still_uses_cjs_prefix(self):
        data, _ = _scan({"engine.js": "function loadAll() { return 1; }\n"})
        self.assertIn("CJS-ENGINE-LOADALL", data)


class TestGenericParserHardening(unittest.TestCase):
    def test_go_receiver_method_is_named(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "server.go"
            path.write_text(
                "package main\n"
                "\n"
                "// @feature [GO-HANDLE] Handle\n"
                "func (s *Server) Handle(w int) {\n"
                "    w = w + 1\n"
                "}\n"
            )
            items = GenericFeatureParser.parse_file(path)
            self.assertEqual(items[0]["symbol"], "Handle")
            self.assertEqual((items[0]["start_line"], items[0]["end_line"]), (4, 6))

    def test_braces_in_strings_and_raw_strings_do_not_close_block(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "server.go"
            path.write_text(
                "package main\n"
                "\n"
                "// @feature [GO-BRACE] Braces\n"
                "func Braces() {\n"
                "    fmt.Println(`}`)\n"
                "    /* } */\n"
                "}\n"
                "func After() {}\n"
            )
            items = GenericFeatureParser.parse_file(path)
            self.assertEqual((items[0]["start_line"], items[0]["end_line"]), (4, 7))


class TestGraphCycles(unittest.TestCase):
    def test_find_cycles_returns_closed_sorted_chains(self):
        graph = FeatureGraph()
        graph.add_feature("A", {"name": "A", "depends_on": ["B"]})
        graph.add_feature("B", {"name": "B", "depends_on": ["C"]})
        graph.add_feature("C", {"name": "C", "depends_on": ["A"]})
        graph.add_feature("D", {"name": "D", "depends_on": []})
        self.assertEqual(graph.find_cycles(), [["A", "B", "C", "A"]])

    def test_find_cycles_detects_self_loop(self):
        graph = FeatureGraph()
        graph.add_feature("SELF", {"name": "Self", "depends_on": ["SELF"]})
        self.assertEqual(graph.find_cycles(), [["SELF", "SELF"]])

    def test_find_cycles_is_deterministic_and_empty_without_cycles(self):
        graph = FeatureGraph()
        graph.add_feature("A", {"name": "A", "depends_on": ["B"]})
        graph.add_feature("B", {"name": "B", "depends_on": []})
        self.assertEqual(graph.find_cycles(), [])
        self.assertEqual(graph.find_cycles(), [])


class TestGraphDuplicateIds(unittest.TestCase):
    def test_duplicate_id_merge_is_tracked(self):
        graph = FeatureGraph()
        graph.add_feature("DUP-01", {
            "name": "One", "depends_on": [],
            "locations": [{"file": "a.py", "lines": [1, 2], "symbol": "one"}],
        })
        graph.add_feature("DUP-01", {
            "name": "Two", "depends_on": [],
            "locations": [{"file": "b.py", "lines": [3, 4], "symbol": "two"}],
        })
        self.assertEqual(graph.duplicate_ids, [{"feature_id": "DUP-01", "files": ["a.py", "b.py"]}])

    def test_identical_location_merge_is_not_tracked(self):
        graph = FeatureGraph()
        loc = {"file": "a.py", "lines": [1, 2], "symbol": "one"}
        graph.add_feature("ONE-01", {"name": "One", "locations": [loc]})
        graph.add_feature("ONE-01", {"name": "One", "locations": [dict(loc)]})
        self.assertEqual(graph.duplicate_ids, [])


class TestScanDiagnostics(unittest.TestCase):
    def test_scan_meta_reports_cycles_unresolved_and_duplicates(self):
        graph_dict, scanner = _scan({
            "a.py": (
                "# @feature [A-01] A\n"
                "# @depends [B-01, GHOST-01]\n"
                "def a(): pass\n"
            ),
            "b.py": (
                "# @feature [B-01] B\n"
                "# @depends [A-01]\n"
                "def b(): pass\n"
            ),
            "c.py": "# @feature [A-01] Duplicate\ndef c(): pass\n",
        })
        meta = scanner.scan_meta()
        self.assertEqual(meta["cycles"], 1)
        self.assertEqual(meta["duplicate_ids"], 1)
        self.assertEqual(meta["unresolved_depends"], 1)
        self.assertEqual(meta["diagnostics"]["cycles"], [["A-01", "B-01", "A-01"]])
        self.assertEqual(meta["diagnostics"]["unresolved_depends"], [["A-01", "GHOST-01"]])
        self.assertEqual(
            meta["diagnostics"]["duplicate_ids"],
            [{"feature_id": "A-01", "files": ["a.py", "c.py"]}],
        )
        self.assertIn("A-01", graph_dict)

    def test_index_json_meta_includes_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "a.py").write_text(
                "# @feature [A-01] A\n# @depends [GHOST-01]\ndef a(): pass\n"
            )
            scanner = WorkspaceScanner(root)
            graph_dict = scanner.scan().to_dict()
            fg_dir = root / ".featuregraph"
            JSONFormatter.write_all(graph_dict, fg_dir, root, meta=scanner.scan_meta())
            meta = json.loads((fg_dir / "index.json").read_text())["_meta"]
            self.assertEqual(meta["unresolved_depends"], 1)
            self.assertEqual(meta["diagnostics"]["unresolved_depends"], [["A-01", "GHOST-01"]])

    def test_clean_scan_has_zero_diagnostics_and_no_details(self):
        _, scanner = _scan({"a.py": "# @feature [A-01] A\ndef a(): pass\n"})
        meta = scanner.scan_meta()
        self.assertEqual(
            (meta["cycles"], meta["duplicate_ids"], meta["unresolved_depends"]), (0, 0, 0)
        )
        self.assertNotIn("diagnostics", meta)


if __name__ == "__main__":
    unittest.main()
