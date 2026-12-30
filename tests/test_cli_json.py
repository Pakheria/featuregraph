import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from featuregraph.cli import main
from featuregraph.core.scanner import WorkspaceScanner
from featuregraph.formatters.json_formatter import JSONFormatter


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


class TestCliJson(unittest.TestCase):
    def _make_project(self, root: Path):
        (root / "a.py").write_text("# @feature [AUTH-01] Auth gate\ndef auth(): pass\n")
        fg_dir = root / ".featuregraph"
        fg_dir.mkdir()
        JSONFormatter.write_all(WorkspaceScanner(root).scan().to_dict(), fg_dir, root)

    def test_query_json_from_outside_project_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._make_project(root)

            out = io.StringIO()
            argv = ["featuregraph", "query", "AUTH-01", "--dir", str(root), "--json"]
            with patch.object(sys, "argv", argv), redirect_stdout(out):
                main()

            data = json.loads(out.getvalue())
            self.assertEqual(data["id"], "AUTH-01")
            self.assertEqual(data["name"], "Auth gate")

    def test_search_reports_corrupt_category(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._make_project(root)
            (root / ".featuregraph" / "categories" / "auth.json").write_text('{"AUTH-01":')

            err = io.StringIO()
            with patch.object(sys, "argv", ["featuregraph", "search", "auth", "--dir", str(root)]), \
                    redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
                main()

            self.assertEqual(ctx.exception.code, 1)
            self.assertIn("corrupt category file", err.getvalue())

    def test_search_json(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._make_project(root)

            out = io.StringIO()
            argv = ["featuregraph", "search", "auth", "--dir", str(root), "--json"]
            with patch.object(sys, "argv", argv), redirect_stdout(out):
                main()

            results = json.loads(out.getvalue())
            self.assertTrue(any(r["id"] == "AUTH-01" for r in results))


class TestCategoryFilters(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for category in ("auth", "billing"):
            (self.root / f"{category}.py").write_text(
                f"# @feature [{category.upper()}-01] Token handler\ndef validate(): pass\n"
            )
        fg_dir = self.root / ".featuregraph"
        JSONFormatter.write_all(WorkspaceScanner(self.root).scan().to_dict(), fg_dir, self.root)
        self.directory = ["--dir", str(self.root)]

    def test_search_keyword_and_exclusion(self):
        code, out, err = _run(["search", "token", "--exclude-category", "BILLING", *self.directory])
        self.assertEqual(code, 0, err)
        self.assertIn("[AUTH-01]", out)
        self.assertNotIn("[BILLING-01]", out)

        code, out, err = _run(["search", "token", "--category", "BiLLing", "--json", *self.directory])
        self.assertEqual(code, 0, err)
        self.assertEqual([r["id"] for r in json.loads(out)], ["BILLING-01"])

    def test_filters_narrow_ambiguous_symbols_before_lookup(self):
        for command in ("search", "query"):
            with self.subTest(command=command):
                code, out, err = _run([command, "validate", "--category", "AuTh", *self.directory])
                self.assertEqual(code, 0, err)
                self.assertIn("[AUTH-01]", out)
                self.assertNotIn("[BILLING-01]", out)

    def test_excluded_exact_id_and_empty_results(self):
        args = ["AUTH-01", "--exclude-category", "auth", *self.directory]
        code, out, err = _run(["query", *args, "--json"])
        self.assertEqual(code, 1, err)
        self.assertIn("not found", json.loads(out)["error"])
        code, out, err = _run(["search", *args, "--json"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), [])
        code, out, err = _run(["search", "token", "--category", "missing", *self.directory])
        self.assertEqual(code, 0, err)
        self.assertIn("No match", out)
        self.assertIn("categor", out)

    def test_search_without_category_files_uses_the_same_categories(self):
        (self.root / ".featuregraph/categories").rename(self.root / "saved")
        args = ["--category", "auth", "--category", "billing", "--exclude-category", "AUTH"]
        code, out, err = _run(["search", "token", *args, "--json", *self.directory])
        self.assertEqual(code, 0, err)
        self.assertEqual([(r["id"], r["category"]) for r in json.loads(out)], [("BILLING-01", "billing")])


class TestCorruptIndexAndAnnotate(unittest.TestCase):
    def test_query_corrupt_index_exits_with_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fg_dir = root / ".featuregraph"
            fg_dir.mkdir()
            (fg_dir / "index.json").write_text('{"features":')

            code, out, err = _run(["query", "AUTH-01", "--dir", str(root)])
            self.assertEqual(code, 1)
            self.assertIn("corrupt index", err)
            self.assertNotIn("AUTH-01", out)

    def test_search_corrupt_manifest_exits_with_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fg_dir = root / ".featuregraph"
            fg_dir.mkdir()
            (fg_dir / "manifest.json").write_text("{not json")

            code, _, err = _run(["search", "auth", "--dir", str(root)])
            self.assertEqual(code, 1)
            self.assertIn("corrupt index", err)

    def test_annotate_dry_run_wins_over_yes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            src = root / "calc.py"
            src.write_text("def add(a, b):\n    return a + b\n")

            code, out, err = _run(["annotate", "--dir", str(root), "--dry-run", "--yes"])
            self.assertEqual(code, 0, err)
            self.assertIn("Dry-run mode", out)
            self.assertNotIn("@feature", src.read_text())

    def test_annotate_yes_writes_tags(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            src = root / "calc.py"
            src.write_text("def add(a, b):\n    return a + b\n")

            code, _, err = _run(["annotate", "--dir", str(root), "--yes"])
            self.assertEqual(code, 0, err)
            self.assertIn("# @feature [CALC-ADD] Add", src.read_text())


if __name__ == "__main__":
    unittest.main()
