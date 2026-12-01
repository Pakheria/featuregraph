import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from featuregraph.cli import _git_changed_lines, main
from featuregraph.core import lexmask
from featuregraph.core.annotator import _next_feat_id, collect_suggestions
from featuregraph.core.parser_py import PythonFeatureParser
from featuregraph.core.scanner import WorkspaceScanner, _has_syntax_error
from featuregraph.formatters.json_formatter import JSONFormatter
from featuregraph.skills import skill_manager
from featuregraph.skills.skill_manager import SkillManager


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


class TestTaggedRouteIsEndpoint(unittest.TestCase):
    def test_tagged_route_type_is_endpoint(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "api.py"
            src.write_text(
                "# @feature [API-ITEMS] List items\n"
                "@router.get('/items')\n"
                "def list_items():\n"
                "    return []\n"
            )
            parsed = PythonFeatureParser.parse_file(src)
            self.assertEqual(len(parsed), 1)
            self.assertEqual(parsed[0]["feature_id"], "API-ITEMS")
            self.assertEqual(parsed[0]["type"], "endpoint")

    def test_tagged_plain_function_stays_function(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "calc.py"
            src.write_text("# @feature [CALC-ADD] Add\ndef add(a, b):\n    return a + b\n")
            parsed = PythonFeatureParser.parse_file(src)
            self.assertEqual(parsed[0]["type"], "function")


class TestRustLifetimes(unittest.TestCase):
    def test_lifetime_does_not_swallow_following_comment(self):
        source = "fn f<'a>(x: &'a str) -> &'a str { x }\n// @feature [RUST-01] After lifetime\n"
        self.assertIn("@feature [RUST-01]", lexmask.comment_only(source, "rust"))
        self.assertIn("str", lexmask.code_only(source, "rust"))

    def test_static_lifetime_does_not_swallow_following_comment(self):
        source = "fn f(x: &'static str) -> &'static str { x }\n// @feature [RUST-02] After static\n"
        self.assertIn("@feature [RUST-02]", lexmask.comment_only(source, "rust"))

    def test_char_literal_still_masked(self):
        source = "let c = 'x';\n// @feature [RUST-03] After char\n"
        self.assertIn("@feature [RUST-03]", lexmask.comment_only(source, "rust"))
        self.assertIn("let c", lexmask.code_only(source, "rust"))
        self.assertNotIn("'x'", lexmask.code_only(source, "rust"))

    def test_escaped_char_literal_still_masked(self):
        source = "let n = '\\n';\n// @feature [RUST-04] After escape\n"
        self.assertIn("@feature [RUST-04]", lexmask.comment_only(source, "rust"))


class TestGitChangedLines(unittest.TestCase):
    def setUp(self):
        if shutil.which("git") is None:
            self.skipTest("git not installed")
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._git("init", "-q")
        self._git("config", "user.email", "test@example.com")
        self._git("config", "user.name", "test")

    def tearDown(self):
        self._tmp.cleanup()

    def _git(self, *args):
        subprocess.run(
            ["git", "-C", str(self.root), *args],
            check=True, capture_output=True, text=True,
        )

    def _commit_base(self):
        src = self.root / "a.py"
        src.write_text("\n".join(f"line{i}" for i in range(1, 11)) + "\n")
        self._git("add", "a.py")
        self._git("commit", "-qm", "base")
        return src

    def test_pure_deletion_keeps_pre_edit_range(self):
        src = self._commit_base()
        lines = src.read_text().splitlines()
        del lines[2:4]
        src.write_text("\n".join(lines) + "\n")

        changed = _git_changed_lines(self.root, staged=False)
        self.assertIn(("a.py", 3, 4), changed)

    def test_pure_insertion_anchors_on_old_line(self):
        src = self._commit_base()
        lines = src.read_text().splitlines()
        lines[5:5] = ["new1", "new2"]
        src.write_text("\n".join(lines) + "\n")

        changed = _git_changed_lines(self.root, staged=False)
        self.assertIn(("a.py", 5, 5), changed)


class TestCliJsonErrors(unittest.TestCase):
    def test_query_missing_index_emits_json_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            code, out, err = _run(["query", "AUTH-01", "--dir", tmpdir, "--json"])
            self.assertEqual(code, 1, err)
            self.assertIn("Feature index not found", json.loads(out)["error"])

    def test_impact_missing_index_emits_json_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            code, out, err = _run(["impact", "--diff", "--dir", tmpdir, "--json"])
            self.assertEqual(code, 1, err)
            self.assertIn("Feature index not found", json.loads(out)["error"])

    def test_check_missing_index_emits_json_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            code, out, err = _run(["check", "--dir", tmpdir, "--json"])
            self.assertEqual(code, 1, err)
            self.assertIn("index missing", json.loads(out)["error"])

    def test_search_corrupt_index_fallback_emits_json_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fg_dir = root / ".featuregraph"
            fg_dir.mkdir()
            (fg_dir / "index.json").write_text('{"features":')
            code, out, err = _run(["search", "auth", "--dir", str(root), "--json", "--force"])
            self.assertEqual(code, 1, err)
            self.assertIn("corrupt index", json.loads(out)["error"])

    def test_scan_quiet_suppresses_stderr_warnings(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "untagged.py").write_text("def nope(): pass\n")
            code, _, err = _run(["scan", "--dir", str(root), "--quiet"])
            self.assertEqual(code, 0, err)
            self.assertNotIn("⚠", err)


class TestExtractCategorySanitized(unittest.TestCase):
    def test_empty_sanitized_prefix_falls_back_to_general(self):
        graph = {"-X": {"name": "Hidden", "locations": []}}
        categories = JSONFormatter.split_by_category(graph)
        self.assertEqual(list(categories), ["general"])
        self.assertEqual(list(categories["general"]), ["-X"])

    def test_sanitized_prefix_never_starts_with_dot(self):
        graph = {"@bad-X": {"name": "Odd", "locations": []}}
        categories = JSONFormatter.split_by_category(graph)
        self.assertEqual(list(categories), ["bad"])


class TestScannerSyntaxAndQuiet(unittest.TestCase):
    def test_unbalanced_js_braces_are_syntax_errors(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            src = root / "broken.js"
            src.write_text("function f() {\n  return 1;\n")
            self.assertTrue(_has_syntax_error(src))
            src.write_text("function f() {\n  return 1;\n}\n")
            self.assertFalse(_has_syntax_error(src))

    def test_scanner_quiet_suppresses_warnings(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "untagged.py").write_text("def nope(): pass\n")
            err = io.StringIO()
            with redirect_stderr(err):
                WorkspaceScanner(root).scan(quiet=True)
            self.assertNotIn("⚠", err.getvalue())

            err = io.StringIO()
            with redirect_stderr(err):
                WorkspaceScanner(root).scan()
            self.assertIn("⚠", err.getvalue())


class TestAnnotatorReservedIds(unittest.TestCase):
    def test_next_feat_id_skips_reserved(self):
        used: dict = {}
        self.assertEqual(
            _next_feat_id(used, "calc", "Sub", {"CALC-SUB"}), "CALC-SUB-01"
        )

    def test_manual_tag_collision_is_avoided(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "calc.py").write_text(
                "# @feature [CALC-SUB] Subtract\n"
                "def subtract(a, b):\n"
                "    return a - b\n"
                "\n"
                "def sub(a, b):\n"
                "    return a - b\n"
            )
            suggestions = collect_suggestions(root)
            self.assertEqual([s.symbol for s in suggestions], ["sub"])
            self.assertEqual(suggestions[0].feature_id, "CALC-SUB-01")


class TestSkillContentMissing(unittest.TestCase):
    def test_missing_packaged_skill_raises(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.object(skill_manager, "_SKILL_DIR", Path(tmpdir)):
                with self.assertRaises(FileNotFoundError):
                    SkillManager.get_skill_content()


if __name__ == "__main__":
    unittest.main()
