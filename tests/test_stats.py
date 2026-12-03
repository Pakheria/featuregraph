import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from featuregraph.cli import main


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with (
        patch.object(sys, "argv", ["featuregraph", *argv]),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        try:
            main()
            code = 0
        except SystemExit as exc:
            code = exc.code or 0
    return code, out.getvalue(), err.getvalue()


def _write_index(root: Path, features: dict, meta: dict | None = None) -> Path:
    fg_dir = root / ".featuregraph"
    fg_dir.mkdir(exist_ok=True)
    index_file = fg_dir / "index.json"
    index_file.write_text(
        json.dumps({"_meta": meta or {}, "features": features}),
        encoding="utf-8",
    )
    return index_file


def _feature(name: str, feature_type: str = "function", **extra) -> dict:
    return {
        "name": name,
        "locations": [
            {
                "file": f"{name.lower()}.py",
                "lines": [1, 2],
                "symbol": name.lower(),
                "type": feature_type,
            }
        ],
        **extra,
    }


class TestStatsCommand(unittest.TestCase):
    def _project(self, root: Path) -> Path:
        features = {
            "AUTH-01": _feature(
                "Auth", called_by=["ROUTE-A", "ROUTE-B"], boundaries=["auth"]
            ),
            "BILL-01": _feature(
                "Bill",
                depends_on=["AUTH-01"],
                called_by=["ROUTE-A"],
                boundaries=["tenant"],
            ),
            "ROUTE-A": _feature(
                "Route A", "endpoint", depends_on=["AUTH-01", "BILL-01"]
            ),
            "ROUTE-B": _feature("Route B", "endpoint", depends_on=["AUTH-01"]),
            "ROUTE-C": _feature("Route C", "endpoint"),
            "UTIL-01": _feature("Util"),
            "FILE-DEMO-SH": {
                "name": "File src/demo.sh",
                "category": "file_index",
                "locations": [
                    {
                        "file": "src/demo.sh",
                        "lines": [1, 1],
                        "symbol": "demo.sh",
                        "type": "file",
                    }
                ],
            },
        }
        return _write_index(root, features, {"file_level_files": 1})

    def test_loads_existing_index_and_reports_summary(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._project(root)

            code, out, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            stats = json.loads(out)
            self.assertEqual(stats["total_features"], 7)
            self.assertEqual(stats["total_edges"], 4)
            self.assertEqual(stats["total_categories"], 5)
            self.assertEqual(
                stats["categories"],
                {
                    "auth": 1,
                    "bill": 1,
                    "file_index": 1,
                    "routes": 3,
                    "util": 1,
                },
            )
            self.assertEqual(
                stats["node_types"],
                {
                    "endpoint": 3,
                    "file": 1,
                    "function": 3,
                },
            )

    def test_guarded_and_unguarded_endpoints(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._project(root)

            code, out, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            stats = json.loads(out)
            self.assertEqual(stats["total_endpoints"], 3)
            self.assertEqual(stats["guarded_endpoints"], 2)
            self.assertEqual(stats["unguarded_endpoints"], 1)

    def test_fan_in_and_top_five_ranking(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._project(root)

            code, out, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            stats = json.loads(out)
            self.assertEqual(stats["top_fan_in"][0], {"id": "AUTH-01", "fan_in": 3})
            self.assertEqual(stats["top_fan_in"][1], {"id": "BILL-01", "fan_in": 1})
            self.assertLessEqual(len(stats["top_fan_in"]), 5)

    def test_top_five_is_capped(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            features = {}
            for index in range(7):
                callers = [f"CALLER-{n:02d}-{index}" for n in range(index + 1)]
                features[f"TARGET-{index}"] = _feature(
                    f"Target {index}", called_by=callers
                )
            _write_index(root, features)

            code, out, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            stats = json.loads(out)
            self.assertEqual(len(stats["top_fan_in"]), 5)
            self.assertEqual(
                [entry["fan_in"] for entry in stats["top_fan_in"]], [7, 6, 5, 4, 3]
            )

    def test_ties_break_by_feature_id(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write_index(
                root,
                {
                    "ZETA": _feature("Zeta", called_by=["CALLER-Z"]),
                    "ALPHA": _feature("Alpha", called_by=["CALLER-A"]),
                    "MID": _feature("Mid", called_by=["CALLER-M"]),
                },
            )

            code, out, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            stats = json.loads(out)
            self.assertEqual(
                [entry["id"] for entry in stats["top_fan_in"]],
                ["ALPHA", "MID", "ZETA"],
            )

    def test_output_is_independent_of_feature_order(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            features = {
                "AUTH-01": _feature("Auth", called_by=["ROUTE-A"], boundaries=["auth"]),
                "ROUTE-A": _feature("Route", "endpoint"),
                "FILE-A": {
                    "name": "File A",
                    "locations": [{"file": "a.sh", "lines": [1, 1], "type": "file"}],
                },
            }
            _write_index(root, features)
            code, forward, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)

            reversed_index = dict(reversed(list(features.items())))
            _write_index(root, reversed_index)
            code, backward, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)

            self.assertEqual(forward, backward)

    def test_endpoint_with_own_boundary_is_guarded(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write_index(
                root,
                {
                    "ROUTE-PUBLIC": _feature(
                        "Public", "endpoint", boundaries=["public"]
                    ),
                    "ROUTE-OPEN": _feature("Open", "endpoint"),
                },
            )

            code, out, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            stats = json.loads(out)
            self.assertEqual(stats["guarded_endpoints"], 1)
            self.assertEqual(stats["unguarded_endpoints"], 1)

    def test_empty_graph(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write_index(root, {})

            code, out, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            stats = json.loads(out)
            self.assertEqual(stats["total_features"], 0)
            self.assertEqual(stats["total_edges"], 0)
            self.assertEqual(stats["total_categories"], 0)
            self.assertEqual(stats["categories"], {})
            self.assertEqual(stats["node_types"], {})
            self.assertEqual(stats["total_endpoints"], 0)
            self.assertEqual(stats["file_level_fallbacks"], 0)
            self.assertEqual(stats["top_fan_in"], [])

    def test_missing_optional_fields_are_tolerated(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write_index(root, {"BARE": {"name": "Bare"}})

            code, out, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            stats = json.loads(out)
            self.assertEqual(stats["total_features"], 1)
            self.assertEqual(stats["node_types"], {"unknown": 1})
            self.assertEqual(stats["total_edges"], 0)
            self.assertEqual(stats["total_endpoints"], 0)

    def test_file_level_fallback_falls_back_to_file_nodes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write_index(
                root,
                {
                    "FILE-A": {
                        "name": "File A",
                        "locations": [
                            {"file": "a.sh", "lines": [1, 1], "type": "file"}
                        ],
                    },
                    "FILE-B": {
                        "name": "File B",
                        "locations": [
                            {"file": "b.sh", "lines": [1, 1], "type": "file"}
                        ],
                    },
                },
            )

            code, out, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            stats = json.loads(out)
            self.assertEqual(stats["file_level_fallbacks"], 2)

    def test_missing_index_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            code, out, err = _run(["stats", "--dir", tmpdir, "--json"])
            self.assertEqual(code, 1)
            self.assertIn("Feature index not found", json.loads(out)["error"])
            self.assertIn("featuregraph scan", json.loads(out)["error"])

            code, out, err = _run(["stats", "--dir", tmpdir])
            self.assertEqual(code, 1)
            self.assertEqual(out, "")
            self.assertIn("Feature index not found", err)

    def test_invalid_json_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fg_dir = root / ".featuregraph"
            fg_dir.mkdir()
            (fg_dir / "index.json").write_text('{"features":', encoding="utf-8")

            code, out, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 1)
            self.assertIn("corrupt index", json.loads(out)["error"])
            self.assertIn("featuregraph scan", json.loads(out)["error"])

    def test_malformed_feature_entry_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write_index(root, {"GOOD": _feature("Good"), "BROKEN": []})

            code, out, err = _run(["stats", "--dir", str(root)])
            self.assertEqual(code, 1)
            self.assertEqual(out, "")
            self.assertIn("feature 'BROKEN' must be an object", err)
            self.assertIn("featuregraph scan", err)

            code, out, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 1)
            self.assertEqual(err, "")
            error = json.loads(out)["error"]
            self.assertIn("feature 'BROKEN' must be an object", error)
            self.assertIn("featuregraph scan", error)

    def test_json_stdout_contains_only_json(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._project(root)

            code, out, err = _run(["stats", "--dir", str(root), "--json"])
            self.assertEqual(code, 0, err)
            self.assertEqual(err, "")
            self.assertTrue(out.lstrip().startswith("{"))
            self.assertNotIn("FeatureGraph", out)
            json.loads(out)

    def test_text_output_is_readable(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._project(root)

            code, out, err = _run(["stats", "--dir", str(root)])
            self.assertEqual(code, 0, err)
            self.assertIn("FEATUREGRAPH STATS", out)
            self.assertIn("Features    : 7", out)
            self.assertIn("Edges       : 4", out)
            self.assertIn("Endpoints   : 3 (2 guarded, 1 unguarded)", out)

    def test_does_not_rescan_source_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            self._project(root)
            (root / "broken.py").write_text(
                "this is not valid python", encoding="utf-8"
            )

            with (
                patch(
                    "featuregraph.core.scanner.WorkspaceScanner.scan",
                    side_effect=AssertionError("stats must not rescan"),
                ),
                patch(
                    "featuregraph.core.scanner.WorkspaceScanner.tree_hash",
                    side_effect=AssertionError("stats must not hash the tree"),
                ),
            ):
                code, out, err = _run(["stats", "--dir", str(root), "--json"])

            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["total_features"], 7)

    def test_does_not_modify_index(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            index_file = self._project(root)
            before = index_file.read_bytes()

            code, _, err = _run(["stats", "--dir", str(root), "--json"])

            self.assertEqual(code, 0, err)
            self.assertEqual(index_file.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
