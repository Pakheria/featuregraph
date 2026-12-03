import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from featuregraph.cli import (
    _MD_MAX_ITEMS,
    _build_impact,
    _md_cell,
    _render_impact_markdown,
    main,
)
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


class TestImpactMarkdownCli(unittest.TestCase):
    def _make_project(self, root: Path):
        (root / "a.py").write_text("# @feature [AUTH-01] Auth gate\ndef auth(): pass\n")
        fg_dir = root / ".featuregraph"
        fg_dir.mkdir()
        JSONFormatter.write_all(WorkspaceScanner(root).scan().to_dict(), fg_dir, root)


    def test_json_and_markdown_conflict(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._make_project(root)

            code, _, err = _run(["impact", "AUTH-01", "--dir", str(root), "--json", "--markdown"])

            self.assertEqual(code, 1)
            self.assertIn("cannot be combined", err)


    def test_markdown_for_direct_id(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._make_project(root)

            code, out, _ = _run(["impact", "AUTH-01", "--dir", str(root), "--markdown"])

            self.assertEqual(code, 0)
            self.assertIn("### FeatureGraph Impact", out)
            self.assertIn("| Touched features | `AUTH-01` |", out)


class TestImpactMarkdownRenderer(unittest.TestCase):
    def test_empty_diff(self):
        report = {
            "touched": [], "downstream": [], "affected_endpoints": [],
            "boundaries": [], "invariants": [], "tests": [],
        }
        md = _render_impact_markdown(report)

        self.assertIn("No indexed features affected.", md)
        self.assertNotIn("|", md)


    def test_single_feature_edit(self):
        features = {
            "AUTH-01": {
                "boundaries": ["auth"],
                "invariants": ["Never skip the token check"],
                "tests": ["tests/test_auth.py::test_token"],
            }
        }
        report = _build_impact(features, {"AUTH-01"})
        md = _render_impact_markdown(report)

        self.assertIn("| Touched features | `AUTH-01` |", md)
        self.assertIn("| Transitive callers | _none_ |", md)
        self.assertIn("| Affected endpoints | _none_ |", md)
        self.assertIn("| Recommended tests | `tests/test_auth.py::test_token` |", md)


    def test_cross_cutting_impact(self):
        features = {
            "AUTH-01": {
                "called_by": ["ROUTE-charge", "BILL-01"],
                "boundaries": ["auth"],
                "invariants": ["Never skip the token check"],
                "tests": ["tests/test_auth.py::test_token"],
            },
            "BILL-01": {
                "called_by": ["ROUTE-charge"],
                "invariants": ["Amounts stay in integer cents"],
                "tests": ["tests/test_billing.py::test_charge"],
            },
            "ROUTE-charge": {"called_by": []},
        }
        report = _build_impact(features, {"AUTH-01"})
        md = _render_impact_markdown(report)

        self.assertIn("| Touched features | `AUTH-01` |", md)
        self.assertIn("| Transitive callers | `BILL-01`, `ROUTE-charge` |", md)
        self.assertIn("| Affected endpoints | `ROUTE-charge` |", md)
        self.assertIn("| Boundaries / Invariants | **Boundaries:** `auth`<br>**Invariants:** Never skip the token check; Amounts stay in integer cents |", md)
        self.assertIn("| Recommended tests | `tests/test_auth.py::test_token`, `tests/test_billing.py::test_charge` |", md)


    def test_long_lists_are_capped(self):
        extra = 2
        report = {
            "touched": ["AUTH-01"],
            "downstream": [f"F-{i:02d}" for i in range(_MD_MAX_ITEMS + extra)],
            "affected_endpoints": [],
            "boundaries": [],
            "invariants": [],
            "tests": [],
        }
        md = _render_impact_markdown(report)

        self.assertIn(f"`F-{_MD_MAX_ITEMS - 1:02d}`", md)
        self.assertNotIn(f"`F-{_MD_MAX_ITEMS:02d}`", md)
        self.assertIn(f"(+{extra} more)", md)


    def test_pipe_in_item_is_escaped(self):
        cell = _md_cell(["a | b"], code=False)
        self.assertEqual(cell, r"a \| b")


    def test_output_is_deterministic(self):
        forward = {
            "AUTH-01": {
                "called_by": ["ROUTE-charge", "BILL-01"],
                "boundaries": ["auth"],
                "invariants": ["Never skip the token check"],
                "tests": ["tests/test_auth.py::test_token"],
            },
            "BILL-01": {
                "called_by": ["ROUTE-charge"],
                "invariants": ["Amounts stay in integer cents"],
                "tests": ["tests/test_billing.py::test_charge"],
            },
            "ROUTE-charge": {"called_by": []},
        }
        backward = dict(reversed(list(forward.items())))

        md_forward = _render_impact_markdown(_build_impact(forward, {"AUTH-01"}))
        md_backward = _render_impact_markdown(_build_impact(backward, {"AUTH-01"}))

        self.assertEqual(md_forward, md_backward)
