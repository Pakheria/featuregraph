import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from featuregraph.cli import main
from featuregraph.core import lexmask
from featuregraph.core.graph import FeatureGraph
from featuregraph.core.scanner import WorkspaceScanner


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with patch.object(sys, "argv", ["featuregraph", *argv]), \
            redirect_stdout(out), redirect_stderr(err):
        try:
            main()
            code = 0
        except SystemExit as exc:
            code = exc.code or 0
    return code, out.getvalue(), err.getvalue()


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _scan(files: dict[str, str]):
    """(graph_dict, scanner) for a temp tree built from {rel_path: text}."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        _write(root, files)
        scanner = WorkspaceScanner(root)
        return scanner.scan().to_dict(), scanner


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    )


def _git_commit(root: Path) -> None:
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")


class TestGoStringEscaping(unittest.TestCase):
    def test_double_quoted_escape_keeps_string_open(self):
        source = (
            'const s = "open \\"\n'
            "// @feature [PHANTOM-01] Nope\n"
            "func F() {}\n"
        )
        comments = lexmask.comment_only(source, "go")
        self.assertNotIn("@feature", comments)
        self.assertEqual(comments.count("\n"), source.count("\n"))

    def test_backtick_raw_string_has_no_backslash_escapes(self):
        source = (
            "var s = `raw \\`\n"
            "// @feature [REAL-01] Ok\n"
            "func F() {}\n"
        )
        self.assertIn("@feature [REAL-01]", lexmask.comment_only(source, "go"))

    def test_go_comment_only_and_code_only_agree(self):
        source = 'func f() { s := "a\\"b"; return } // tail\n'
        self.assertIn("tail", lexmask.comment_only(source, "go"))
        self.assertIn("func f()", lexmask.code_only(source, "go"))
        self.assertNotIn('"', lexmask.code_only(source, "go"))


class TestContractTags(unittest.TestCase):
    def test_python_contract_tags_persist(self):
        data, _ = _scan({
            "svc.py": (
                "# @feature [SVC-01] Service\n"
                "# @boundary [Auth, TENANT]\n"
                "# @invariant Never return None.\n"
                "# @invariant Always log the request id.\n"
                "# @test tests/test_svc.py::test_ok, tests/test_svc.py::test_err\n"
                "def svc():\n"
                "    return 1\n"
            )
        })
        feature = data["SVC-01"]
        self.assertEqual(feature["boundaries"], ["auth", "tenant"])
        self.assertEqual(
            feature["invariants"],
            ["Never return None.", "Always log the request id."],
        )
        self.assertEqual(
            feature["tests"],
            ["tests/test_svc.py::test_ok", "tests/test_svc.py::test_err"],
        )

    def test_typescript_contract_tags_persist(self):
        data, _ = _scan({
            "widget.tsx": (
                "// @boundary [admin]\n"
                "// @feature [WIDGET-01] Widget\n"
                "// @invariant Keep the DOM key stable.\n"
                "// @test tests/widget.test.tsx\n"
                "export const Widget = () => <div />;\n"
            )
        })
        feature = data["WIDGET-01"]
        self.assertEqual(feature["boundaries"], ["admin"])
        self.assertEqual(feature["invariants"], ["Keep the DOM key stable."])
        self.assertEqual(feature["tests"], ["tests/widget.test.tsx"])

    def test_generic_contract_tags_persist(self):
        data, _ = _scan({
            "serve.go": (
                "// @boundary [tenant]\n"
                "// @feature [SERVE-01] Serve\n"
                "// @invariant Keep the listener alive.\n"
                "// @test ./internal/serve_test.go\n"
                "func Serve() {}\n"
            )
        })
        feature = data["SERVE-01"]
        self.assertEqual(feature["boundaries"], ["tenant"])
        self.assertEqual(feature["invariants"], ["Keep the listener alive."])
        self.assertEqual(feature["tests"], ["./internal/serve_test.go"])

    def test_endpoint_contract_tags_persist(self):
        data, _ = _scan({
            "api.py": (
                "# @boundary [public]\n"
                "@router.get('/health')\n"
                "def health():\n"
                "    return 1\n"
            )
        })
        self.assertEqual(data["ROUTE-HEALTH"]["boundaries"], ["public"])

    def test_contract_keys_omitted_when_absent(self):
        data, _ = _scan({"plain.py": "# @feature [PLAIN-01] Plain\ndef plain(): pass\n"})
        self.assertNotIn("boundaries", data["PLAIN-01"])
        self.assertNotIn("invariants", data["PLAIN-01"])
        self.assertNotIn("tests", data["PLAIN-01"])

    def test_boundary_in_string_or_docstring_is_ignored(self):
        data, _ = _scan({
            "mod.py": (
                "# @feature [CLASS-01] Class\n"
                "class C:\n"
                '    """# @boundary [auth]"""\n'
                "    # @feature [METHOD-01] Method\n"
                "    def m(self):\n"
                "        return 1\n"
            )
        })
        self.assertNotIn("boundaries", data["METHOD-01"])


class TestGraphContractMerge(unittest.TestCase):
    def test_duplicate_locations_merge_contract_tags(self):
        graph = FeatureGraph()
        graph.add_feature("X-01", {
            "name": "X",
            "depends_on": [],
            "locations": [{"file": "a.py", "lines": [1, 2], "symbol": "a"}],
            "boundaries": ["auth"],
        })
        graph.add_feature("X-01", {
            "name": "X",
            "depends_on": [],
            "locations": [{"file": "b.py", "lines": [1, 2], "symbol": "b"}],
            "boundaries": ["tenant"],
            "tests": ["tests/test_x.py::test_x"],
        })

        entry = graph.to_dict()["X-01"]
        self.assertEqual(entry["boundaries"], ["auth", "tenant"])
        self.assertEqual(entry["tests"], ["tests/test_x.py::test_x"])


class TestContainmentCycles(unittest.TestCase):
    def test_enclosing_class_and_method_do_not_cycle(self):
        data, scanner = _scan({
            "store.py": (
                "# @feature [STORE-01] Store\n"
                "class Store:\n"
                "    # @feature [STORE-HELP] Help\n"
                "    def help(self):\n"
                "        return Store()\n"
                "\n"
                "    def save(self):\n"
                "        return Store().help()\n"
            )
        })
        self.assertEqual(scanner.cycles, [])
        self.assertNotIn("depends_on", data["STORE-01"])
        self.assertNotIn("depends_on", data["STORE-HELP"])
        self.assertNotIn("called_by", data["STORE-01"])
        self.assertNotIn("called_by", data["STORE-HELP"])

    def test_cross_file_callers_are_still_kept(self):
        data, _ = _scan({
            "store.py": (
                "# @feature [STORE-01] Store\n"
                "class Store:\n"
                "    # @feature [STORE-HELP] Help\n"
                "    def help(self):\n"
                "        return 1\n"
            ),
            "caller.py": (
                "# @feature [CALLER-01] Caller\n"
                "def run(store):\n"
                "    return store.help()\n"
            ),
        })
        self.assertIn("STORE-HELP", data["CALLER-01"]["depends_on"])


IMPACT_FILES = {
    "core.py": (
        "# @feature [CORE-01] Core\n"
        "# @boundary [auth, tenant]\n"
        "# @invariant Never return None.\n"
        "# @test tests/test_core.py::test_core\n"
        "def core():\n"
        "    return 1\n"
    ),
    "routes.py": (
        "from core import core\n"
        "\n"
        "@router.get('/items')\n"
        "def list_items():\n"
        "    return core()\n"
    ),
}


class TestImpact(unittest.TestCase):
    def test_target_reports_transitive_blast_radius(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write(root, IMPACT_FILES)
            code, _, err = _run(["scan", "--dir", str(root), "--quiet"])
            self.assertEqual(code, 0, err)

            code, out, err = _run(["impact", "CORE-01", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            report = json.loads(out)
            self.assertEqual(report["touched"], ["CORE-01"])
            self.assertIn("ROUTE-LIST_ITEMS", report["downstream"])
            self.assertEqual(report["affected_endpoints"], ["ROUTE-LIST_ITEMS"])
            self.assertEqual(report["boundaries"], ["auth", "tenant"])
            self.assertIn("Never return None.", report["invariants"])
            self.assertIn("tests/test_core.py::test_core", report["tests"])

    def test_target_accepts_bare_symbol(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write(root, IMPACT_FILES)
            _run(["scan", "--dir", str(root), "--quiet"])

            code, out, err = _run(["impact", "core", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["touched"], ["CORE-01"])

    def test_human_output_lists_sections(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write(root, IMPACT_FILES)
            _run(["scan", "--dir", str(root), "--quiet"])

            code, out, err = _run(["impact", "CORE-01", "--dir", str(root)])
            self.assertEqual(code, 0, err)
            for heading in ("Touched", "Downstream", "Endpoints", "Boundaries", "Invariants", "Tests"):
                self.assertIn(heading, out)

    def test_missing_target_and_diff_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write(root, IMPACT_FILES)
            _run(["scan", "--dir", str(root), "--quiet"])

            code, _, err = _run(["impact", "--dir", str(root)])
            self.assertEqual(code, 1)
            self.assertIn("pass a feature/symbol ID", err)

    def test_unknown_target_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write(root, IMPACT_FILES)
            _run(["scan", "--dir", str(root), "--quiet"])

            code, out, _ = _run(["impact", "GHOST-99", "--dir", str(root)])
            self.assertEqual(code, 1)
            self.assertIn("not found", out)

    def test_missing_index_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            code, out, _ = _run(["impact", "CORE-01", "--dir", str(root)])
            self.assertEqual(code, 1)
            self.assertIn("not found", out)

    def test_diff_maps_changed_lines_to_features(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write(root, IMPACT_FILES)
            _git_commit(root)
            _run(["scan", "--dir", str(root), "--quiet"])

            core = root / "core.py"
            core.write_text(core.read_text().replace("    return 1", "    return 42"))

            code, out, err = _run(["impact", "--diff", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            report = json.loads(out)
            self.assertEqual(report["touched"], ["CORE-01"])
            self.assertIn("ROUTE-LIST_ITEMS", report["downstream"])

    def test_impact_maps_git_quoted_unicode_paths(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            name = "示例.py"
            _write(root, {name: IMPACT_FILES["core.py"]})
            _git_commit(root)
            _git(root, "config", "core.quotePath", "true")
            _run(["scan", "--dir", str(root), "--quiet"])

            src = root / name
            src.write_text(src.read_text().replace("return 1", "return 42"))
            for mode in ("--diff", "--staged"):
                with self.subTest(mode=mode):
                    if mode == "--staged":
                        _git(root, "add", name)
                    code, out, err = _run(["impact", mode, "--dir", str(root), "--json"])
                    self.assertEqual(code, 0, err)
                    self.assertEqual(json.loads(out)["touched"], ["CORE-01"])

    def test_staged_reads_the_index_not_the_working_tree(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write(root, IMPACT_FILES)
            _git_commit(root)
            _run(["scan", "--dir", str(root), "--quiet"])

            core = root / "core.py"
            core.write_text(core.read_text().replace("    return 1", "    return 42"))
            _git(root, "add", "core.py")

            code, out, err = _run(["impact", "--staged", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["touched"], ["CORE-01"])

            code, out, err = _run(["impact", "--diff", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["touched"], [])

    def test_diff_outside_git_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write(root, IMPACT_FILES)
            _run(["scan", "--dir", str(root), "--quiet"])

            code, _, err = _run(["impact", "--diff", "--dir", str(root)])
            self.assertEqual(code, 1)
            self.assertIn("cannot read git diff", err)


CLEAN_PROJECT = {
    "auth.py": (
        "# @feature [AUTH-01] Auth gate\n"
        "def auth():\n"
        "    return True\n"
    ),
}


class TestCheck(unittest.TestCase):
    def _scanned(self, root: Path, files: dict[str, str]) -> None:
        _write(root, files)
        code, _, err = _run(["scan", "--dir", str(root), "--quiet"])
        self.assertEqual(code, 0, err)

    def test_passes_after_scan(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._scanned(root, CLEAN_PROJECT)

            code, out, err = _run(["check", "--dir", str(root)])
            self.assertEqual(code, 0, err)
            self.assertIn("check passed", out)

    def test_rescan_passes_without_existing_index(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write(root, CLEAN_PROJECT)

            code, _, err = _run(["check", "--rescan", "--dir", str(root)])
            self.assertEqual(code, 0, err)
            self.assertFalse((root / ".featuregraph").exists())

    def test_fails_when_index_missing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write(root, CLEAN_PROJECT)

            code, out, _ = _run(["check", "--dir", str(root)])
            self.assertEqual(code, 1)
            self.assertIn("index missing", out)

    def test_fails_when_index_corrupt(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._scanned(root, CLEAN_PROJECT)
            (root / ".featuregraph" / "index.json").write_text('{"features":')

            code, out, _ = _run(["check", "--dir", str(root)])
            self.assertEqual(code, 1)
            self.assertIn("corrupt index", out)

    def test_fails_when_index_stale(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._scanned(root, CLEAN_PROJECT)
            (root / "auth.py").write_text(
                "# @feature [AUTH-01] Auth gate\ndef auth():\n    return False\n"
            )

            code, out, _ = _run(["check", "--dir", str(root)])
            self.assertEqual(code, 1)
            self.assertIn("stale", out)

    def test_fails_on_syntax_error_with_rescan(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write(root, {"broken.py": "def broken(:\n    pass\n"})

            code, out, _ = _run(["check", "--rescan", "--dir", str(root), "--json"])
            self.assertEqual(code, 1)
            report = json.loads(out)
            self.assertFalse(report["ok"])
            self.assertTrue(any("syntax errors" in error for error in report["errors"]))

    def test_fails_on_unresolved_depends(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._scanned(root, {
                "a.py": "# @feature [A-01] A\n# @depends [GHOST-77]\ndef a(): pass\n",
            })

            code, out, _ = _run(["check", "--dir", str(root)])
            self.assertEqual(code, 1)
            self.assertIn("unresolved @depends", out)

    def test_fails_on_duplicate_ids(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._scanned(root, {
                "a.py": "# @feature [DUP-01] A\ndef a(): pass\n",
                "b.py": "# @feature [DUP-01] B\ndef b(): pass\n",
            })

            code, out, _ = _run(["check", "--dir", str(root)])
            self.assertEqual(code, 1)
            self.assertIn("duplicate feature ID", out)

    def test_file_level_coverage_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._scanned(root, {"deploy.sh": "echo hi\n"})

            code, out, err = _run(["check", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            report = json.loads(out)
            self.assertTrue(report["ok"])
            self.assertTrue(any("file granularity" in warning for warning in report["warnings"]))

    def test_strict_flags_unguarded_endpoint(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._scanned(root, {
                "api.py": "@router.get('/items')\ndef list_items():\n    return []\n",
            })

            code, out, err = _run(["check", "--strict", "--dir", str(root), "--json"])
            self.assertEqual(code, 1, err)
            report = json.loads(out)
            self.assertTrue(any("unguarded endpoint" in error for error in report["errors"]))

            code, _, _ = _run(["check", "--dir", str(root)])
            self.assertEqual(code, 0)

    def test_strict_passes_with_public_boundary(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._scanned(root, {
                "api.py": (
                    "# @boundary [public]\n"
                    "@router.get('/health')\n"
                    "def health():\n"
                    "    return 1\n"
                ),
            })

            code, _, err = _run(["check", "--strict", "--dir", str(root)])
            self.assertEqual(code, 0, err)

    def test_strict_passes_when_endpoint_depends_on_auth_guard(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._scanned(root, {
                "auth.py": (
                    "# @feature [AUTH-01] Auth gate\n"
                    "# @boundary [auth]\n"
                    "def auth():\n"
                    "    return True\n"
                ),
                "api.py": (
                    "from auth import auth\n"
                    "@router.get('/items')\n"
                    "def list_items():\n"
                    "    return auth()\n"
                ),
            })

            code, out, err = _run(["check", "--strict", "--dir", str(root)])
            self.assertEqual(code, 0, err)
            self.assertIn("passed", out)

    def test_strict_flags_cycles(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._scanned(root, {
                "a.py": "# @feature [A-01] A\n# @depends [B-01]\ndef a(): pass\n",
                "b.py": "# @feature [B-01] B\n# @depends [A-01]\ndef b(): pass\n",
            })

            code, out, err = _run(["check", "--strict", "--dir", str(root)])
            self.assertEqual(code, 1, err)
            self.assertIn("cycle", out)

            code, _, _ = _run(["check", "--dir", str(root)])
            self.assertEqual(code, 0)

    def test_json_shape(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._scanned(root, CLEAN_PROJECT)

            code, out, err = _run(["check", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            self.assertEqual(
                sorted(json.loads(out)), ["errors", "ok", "warnings"]
            )


if __name__ == "__main__":
    unittest.main()
