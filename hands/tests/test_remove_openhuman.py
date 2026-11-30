"""core/scripts/remove-openhuman.sh leaves no dead link in the docs index.

PR #701 added docs/oh-defects.md and a row for it in docs/README.md, and
taught the removal script to delete the file, but not the row: after the
removal the index would have pointed at a file that no longer exists.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "core" / "scripts" / "remove-openhuman.sh"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env={"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin",
                               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                               "GIT_COMMITTER_EMAIL": "t@t", "HOME": str(cwd)}).stdout


class RemoveOpenHumanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "core" / "scripts").mkdir(parents=True)
        shutil.copy(SCRIPT, self.root / "core" / "scripts" / SCRIPT.name)
        (self.root / ".github" / "workflows").mkdir(parents=True)
        (self.root / ".github" / "workflows" / "check.yml").write_text("jobs: {}\n")
        (self.root / ".dockerignore").write_text("spine\nvendor\n")
        docs = self.root / "docs"
        docs.mkdir()
        (docs / "architecture.md").write_text("# Architecture\n")
        (docs / "oh-defects.md").write_text("# defects\n")
        (docs / "oh-gaps.md").write_text("# gaps\n")
        (docs / "mind.md").write_text("# mind\n")
        # The index as it stands on main, plus a row for oh-gaps.md in case one is ever added.
        index = [line for line in (REPO / "docs" / "README.md").read_text().splitlines(True)]
        index.append("| [`oh-gaps.md`](oh-gaps.md) | What the Rust core needed. |\n")
        (docs / "README.md").write_text("".join(index))
        git(self.root, "init", "-q")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "fixture")

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, *args: str) -> str:
        out = subprocess.run(["bash", str(self.root / "core" / "scripts" / SCRIPT.name), *args], cwd=self.root,
                             capture_output=True, text=True,
                             env={"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin",
                                  "HOME": str(self.root)})
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def test_the_index_keeps_no_row_for_a_removed_doc(self):
        before = (self.root / "docs" / "README.md").read_text()
        self.assertIn("(oh-defects.md)", before)
        self.run_script()
        self.assertFalse((self.root / "docs" / "oh-defects.md").exists())
        after = (self.root / "docs" / "README.md").read_text()
        self.assertNotIn("oh-defects.md", after)
        self.assertNotIn("oh-gaps.md", after)
        # Every other row survives, and the edit is staged with the rest.
        for line in before.splitlines(True):
            if "oh-defects.md" not in line and "oh-gaps.md" not in line:
                self.assertIn(line, after)
        self.assertIn("docs/README.md", git(self.root, "diff", "--cached", "--name-only"))

    def test_every_link_left_in_the_index_points_at_a_file(self):
        self.run_script()
        index = (self.root / "docs" / "README.md").read_text()
        for target in re.findall(r"\]\(([a-z0-9-]+\.md)\)", index):
            if (REPO / "docs" / target).exists() and target not in ("oh-defects.md", "oh-gaps.md"):
                continue  # a real doc this fixture did not copy
            self.assertTrue((self.root / "docs" / target).exists(), f"{target} is a dead link")

    def test_list_names_the_index_edit(self):
        self.assertIn("docs/README.md", self.run_script("--list"))


if __name__ == "__main__":
    unittest.main()
