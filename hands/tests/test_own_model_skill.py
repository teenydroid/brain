"""brain/skills/own-model/SKILL.md tells my mind how to get more Python
packages beside /opt/ml's. `--system-site-packages` on a venv made from
/opt/ml/bin/python reaches Debian's own Python, not /opt/ml, so torch is
missing in it; the skill once said to do exactly that. A `.pth` file naming
/opt/ml's site-packages works, and the command has to be one my shell guard
runs (no `$(...)`; brain/skills/shell/SKILL.md)."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKILL = (REPO / "brain" / "skills" / "own-model" / "SKILL.md").read_text(encoding="utf-8")


class VenvAdviceTest(unittest.TestCase):
    def commands(self) -> list[str]:
        return re.findall(r"`([^`]*-m venv[^`]*)`", SKILL)

    def test_it_never_says_to_make_a_venv_with_system_site_packages(self):
        self.assertTrue(self.commands(), "the skill says how to make a venv of my own")
        for command in self.commands():
            self.assertNotIn("--system-site-packages", command)

    def test_the_venv_it_makes_sees_opt_ml_through_a_pth_file(self):
        self.assertTrue(any(".pth" in c and "/opt/ml/lib/python3.11/site-packages" in c for c in self.commands()))

    def test_the_command_is_one_my_shell_guard_runs(self):
        for command in self.commands():
            self.assertNotIn("$(", command)
            self.assertNotIn("`", command)


if __name__ == "__main__":
    unittest.main()
