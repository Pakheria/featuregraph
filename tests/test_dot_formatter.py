import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from featuregraph.cli import main
from featuregraph.formatters.dot_formatter import format_dot


class TestDotFormatter(unittest.TestCase):
    def test_order_edges_once_and_keep_isolated_nodes(self):
        graph = {
            "Z": {"depends_on": ["B", "A", "A"]},
            "X": {"name": "Isolated"},
            "B": {"depends_on": ["A"]},
            "A": {},
        }
        expected = (
            'digraph features {\n'
            '  "A" [label="A"];\n'
            '  "B" [label="B"];\n'
            '  "X" [label="X: Isolated"];\n'
            '  "Z" [label="Z"];\n'
            '  "B" -> "A";\n'
            '  "Z" -> "A";\n'
            '  "Z" -> "B";\n'
            '}\n'
        )
        self.assertEqual(format_dot(graph), expected)
        self.assertEqual(format_dot(dict(reversed(graph.items()))), expected)

    def test_quotes_ids_labels_and_edge_endpoints(self):
        graph = {'A"B': {"name": 'Café\n"one" \\N', "depends_on": ["node", "x\\y"]}}
        self.assertEqual(
            format_dot(graph),
            'digraph features {\n'
            '  "A\\"B" [label="A\\"B: Café\\n\\"one\\" \\\\N"];\n'
            '  "A\\"B" -> "node";\n'
            '  "A\\"B" -> "x\\\\y";\n'
            '}\n',
        )

    def test_empty_graph(self):
        self.assertEqual(format_dot({}), "digraph features {\n}\n")

    def test_scan_writes_dot_alongside_markdown_only_on_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("# @feature [A-01] Reader\ndef read(): pass\n", encoding="utf-8")
            args = ["featuregraph", "scan", "--dir", tmp, "--quiet"]
            dot = root / "dependencies.dot"
            md = root / ".featuregraph" / "graph.md"
            with patch.object(sys, "argv", args):
                main()
            self.assertFalse(dot.exists())
            before = md.read_bytes()

            out = io.StringIO()
            with patch.object(sys, "argv", [*args, "--dot", dot.name]), redirect_stdout(out):
                main()
            self.assertEqual(out.getvalue(), "")
            self.assertIn('"A-01" [label="A-01: Reader"];', dot.read_text(encoding="utf-8"))
            self.assertEqual(md.read_bytes(), before)
