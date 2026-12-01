import re
import unittest
from pathlib import Path

from featuregraph.formatters.markdown_formatter import MarkdownFormatter


def _render(name: str, desc: str, file_rel: str) -> str:
    graph = {
        "X-01": {
            "name": name,
            "description": desc,
            "depends_on": ["DEP-01"],
            "called_by": [],
            "locations": [{"file": file_rel, "lines": [1, 2]}],
        }
    }
    return MarkdownFormatter.format(graph, Path("."))


class TestMarkdownEscaping(unittest.TestCase):
    def test_pipes_cannot_break_table_cells(self):
        row = next(
            line for line in _render("A | B", "x | y", "a.py").splitlines()
            if line.startswith("| **`X-01`**")
        )
        self.assertEqual(len(re.findall(r"(?<!\\)\|", row)), 7)
        self.assertIn("A \\| B", row)
        self.assertIn("x \\| y", row)

    def test_angle_brackets_are_html_escaped(self):
        out = _render("<script>alert(1)</script>", "<img src=x>", "a.py")
        self.assertNotIn("<script>", out)
        self.assertNotIn("<img", out)
        self.assertIn("&lt;script&gt;", out)

    def test_mermaid_label_cannot_inject_nodes(self):
        out = _render('evil"] --> X["x', "d", "a.py")
        mermaid = out.split("```mermaid", 1)[1].split("```", 1)[0]
        self.assertNotIn('evil"] --> X["x', mermaid)
        self.assertIn("#quot;", mermaid)
        self.assertIn("#91;", mermaid)
        self.assertEqual(mermaid.count("-->"), 1)

    def test_newlines_do_not_break_rows(self):
        out = _render("line1\nline2", "d1\nd2", "a.py")
        row = next(line for line in out.splitlines() if line.startswith("| **`X-01`**"))
        self.assertIn("line1 line2", row)

    def test_file_link_spaces_are_url_encoded(self):
        out = _render("n", "d", "web app/my file.py")
        self.assertIn("(web%20app/my%20file.py#L1-L2)", out)
        self.assertIn("`web app/my file.py#L1-L2`", out)


if __name__ == "__main__":
    unittest.main()
