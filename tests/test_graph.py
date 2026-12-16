"""Tests for the public code projection and Git snapshot boundary."""

import subprocess
import tempfile
import unittest
from pathlib import Path

from graph.repository import _snapshot, head, project


class GraphTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.repo = self.root / "sample"
        self.repo.mkdir()
        (self.repo / "ledger.py").write_text("value = 1")
        (self.repo / "link.py").symlink_to("ledger.py")
        for args in (
            ["init", "-q"],
            ["add", "ledger.py", "link.py"],
            [
                "-c",
                "user.name=Demo",
                "-c",
                "user.email=demo@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "core.hooksPath=/dev/null",
                "commit",
                "-qm",
                "test",
            ],
        ):
            subprocess.run(["git", *args], cwd=self.repo, check=True)

    def test_only_committed_bytes(self):
        sha = head(self.repo)
        (self.repo / "ledger.py").write_text("value = 2")
        _snapshot(self.repo, sha, ["ledger.py"], self.root)
        self.assertEqual((self.root / "ledger.py").read_text(), "value = 1")

    def test_rejects_link_and_unselected_paths(self):
        for path in (
            "../ledger.py",
            "link.py",
            ".env",
            ".git/config",
            "/var/tmp/a.py",
            "secrets/ledger.py",
            "unknown.py",
            "a/*.py",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                _snapshot(self.repo, head(self.repo), [path], self.root)

    def test_only_requested_neighbors(self):
        g = {
            "nodes": [
                {
                    "id": i,
                    "source_file": "ledger.py",
                    "label": f"fn{i}",
                    "private": "omit",
                }
                for i in range(3)
            ]
            + [{"id": 4, "source_file": "else.py", "label": "unselected"}],
            "links": [{"source": 0, "target": i, "relation": "calls"} for i in [1, 4]],
        }
        view = project(g, head(self.repo), 10, ["ledger.py"], "fn1")
        self.assertEqual([x["id"] for x in view["symbols"]], ["0", "1"])
        self.assertEqual(view["symbols"][0]["neighbors"], ["1"])
        self.assertNotIn("private", str(view))
        self.assertNotIn("unselected", str(view))
        self.assertEqual(view["source_sha"], head(self.repo))

    def test_bounds_and_empty_selection(self):
        for n in (0, 21):
            g = {
                "nodes": [
                    {"id": i, "label": str(i), "source_file": "ledger.py"}
                    for i in range(n)
                ]
            }
            with self.assertRaises(ValueError):
                project(g, head(self.repo), 10, ["ledger.py"])


if __name__ == "__main__":
    unittest.main()
