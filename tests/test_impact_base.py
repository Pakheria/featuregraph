import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from featuregraph.cli import _git_changed_lines, main


@unittest.skipUnless(shutil.which("git"), "git is required")
class TestImpactBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.git("init", "-q")
        self.git("checkout", "-qb", "fg-test-feature")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        (self.root / "a.py").write_text("old\n", encoding="utf-8")
        self.git("add", "a.py")
        self.git("commit", "-qm", "initial")
        self.git("branch", "base")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True)

    def test_base_uses_merge_base_and_ignores_worktree(self):
        (self.root / "a.py").write_text("committed\n", encoding="utf-8")
        self.git("add", "a.py")
        self.git("commit", "-qm", "feature")
        self.git("checkout", "-q", "base")
        (self.root / "base.py").write_text("base\n", encoding="utf-8")
        self.git("add", "base.py")
        self.git("commit", "-qm", "base advance")
        self.git("checkout", "-q", "-")
        committed = _git_changed_lines(self.root, False, "base")
        self.assertEqual({item[0] for item in committed}, {"a.py"})
        (self.root / "a.py").write_text("dirty\n", encoding="utf-8")
        self.assertEqual(_git_changed_lines(self.root, False, "base"), committed)
        self.assertEqual({item[0] for item in _git_changed_lines(self.root, False)}, {"a.py"})

    def test_staged_changes_are_separate_from_base(self):
        (self.root / "a.py").write_text("staged\n", encoding="utf-8")
        self.git("add", "a.py")
        self.assertEqual(_git_changed_lines(self.root, False, "base"), [])
        self.assertEqual(_git_changed_lines(self.root, False), [])
        self.assertEqual(_git_changed_lines(self.root, True), [("a.py", 1, 1)])

    def test_base_reports_head_lines_for_added_file(self):
        (self.root / "new.py").write_text("def new():\n    return 42\n", encoding="utf-8")
        self.git("add", "new.py")
        self.git("commit", "-qm", "new file")
        self.assertEqual(_git_changed_lines(self.root, False, "base"), [("new.py", 1, 2)])

    def test_invalid_base_raises(self):
        with self.assertRaises(RuntimeError):
            _git_changed_lines(self.root, False, "missing-ref")

    def test_base_argument_validation(self):
        for args in (
            ["--base", "base"],
            ["--diff", "--staged", "--base", "base"],
            ["--diff", "--base=-bad"],
            ["--diff", "--base="],
        ):
            with self.subTest(args=args), patch("sys.argv", ["featuregraph", "impact", *args]):
                with self.assertRaises(SystemExit) as result:
                    main()
                self.assertEqual(result.exception.code, 1)
