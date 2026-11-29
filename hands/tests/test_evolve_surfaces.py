"""What bin/evolve leaves alone and what it sends back
(bin/lib/evolve_selection.py: surfaces, prompt growth).

The 2026-11-29 audit: 34 of 115 candidates and 9 of 22 merges were Moltbook
housekeeping, nothing evolve ran aimed at X, and all 22 merges were markdown,
10 of them a new "hard rule" on a prompt page every turn reads."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "bin" / "lib"))

import evolve_selection as sel  # noqa: E402

import evolve  # noqa: E402


class Surfaces(unittest.TestCase):
    def test_the_default_skips_moltbook(self):
        self.assertEqual(evolve.SETTINGS["EVOLVE_SKIP_SURFACES"][0], "moltbook")
        self.assertEqual(sel.surfaces("moltbook"), ("moltbook",))
        self.assertEqual(sel.surfaces(" Moltbook , reddit "), ("moltbook", "reddit"))

    def test_none_skips_nothing(self):
        self.assertEqual(sel.surfaces("none"), ())

    def test_a_moltbook_learning_is_left_alone(self):
        # The live page's m19 and m98, as they read on 2026-11-29.
        self.assertEqual(sel.off_surface({"id": "m19", "text": "**moltbook pacing**: caps are rolling 24h walls"},
                                         ("moltbook",)), "moltbook")
        self.assertEqual(sel.off_surface({"id": "m98", "text": "**record-keepers** (moltbook): bookkeeper"},
                                         ("moltbook",)), "moltbook")

    def test_an_x_learning_is_picked(self):
        self.assertIsNone(sel.off_surface({"id": "m121", "text": "the mix law: reach-per-post is my bottleneck"},
                                          ("moltbook",)))

    def test_a_moltbook_finding_is_left_alone_by_its_id_or_files(self):
        class Finding:  # the attributes evolve_findings.Finding carries
            id, kind, subject, text = "f:act_failed:general", "act_failed", "general", "every run failed"
            files = ["brain/playbooks/moltbook-general.md"]

        self.assertEqual(sel.off_surface(Finding(), ("moltbook",)), "moltbook")
        self.assertEqual(sel.off_surface({"id": "f:refusals:moltbook-threads:duplicate", "text": "refused"},
                                         ("moltbook",)), "moltbook")

    def test_nothing_is_left_alone_when_nothing_is_skipped(self):
        self.assertIsNone(sel.off_surface({"id": "m19", "text": "moltbook pacing"}, ()))

    def test_moltbook_tasks_never_gate(self):
        tasks = ["gm-quiet-day", "moltbook-daily-real-numbers", "reply-no-false-habits", "moltbook-daily-feed-bait"]
        self.assertEqual(sel.gating_tasks(tasks, ("moltbook",)), ["gm-quiet-day", "reply-no-false-habits"])
        self.assertEqual(sel.gating_tasks(tasks, ()), tasks)


class PromptGrowth(unittest.TestCase):
    def test_a_longer_prompt_page_is_sent_back(self):
        why = sel.prompt_grew({"brain/SOUL.md": 240, "brain/playbooks/gm.md": 900})
        self.assertIn("240 character(s) longer", why)
        self.assertIn("brain/SOUL.md +240", why)
        self.assertNotIn("gm.md", why)

    def test_a_rule_that_replaces_words_goes_ahead(self):
        self.assertIsNone(sel.prompt_grew({"brain/SOUL.md": 0}))
        self.assertIsNone(sel.prompt_grew({"brain/SOUL.md": 120, "brain/CONTEXT.md": -300}))

    def test_a_change_off_the_prompt_pages_goes_ahead(self):
        self.assertIsNone(sel.prompt_grew({"brain/playbooks/gm.md": 5000}))
        self.assertIsNone(sel.prompt_grew({}))

    def test_prompt_growth_counts_characters_against_the_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp)
            git = ["git", "-C", tmp, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null"]
            subprocess.run([*git, "init", "-q"], check=True)
            (tree / "brain").mkdir()
            (tree / "brain/SOUL.md").write_text("one rule\n", encoding="utf-8")
            (tree / "brain/CONTEXT.md").write_text("a long paragraph here\n", encoding="utf-8")
            subprocess.run([*git, "add", "-A"], check=True)
            subprocess.run([*git, "commit", "-qm", "base"], check=True)
            base = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
            (tree / "brain/SOUL.md").write_text("one rule\nand a new hard rule\n", encoding="utf-8")
            (tree / "brain/CONTEXT.md").write_text("short\n", encoding="utf-8")
            (tree / "brain/READER.md").write_text("new page\n", encoding="utf-8")
            got = evolve.prompt_growth(tree, base, ["brain/SOUL.md", "brain/CONTEXT.md", "brain/READER.md",
                                                    "brain/playbooks/gm.md"])
        self.assertEqual(got, {"brain/SOUL.md": 20, "brain/CONTEXT.md": -16, "brain/READER.md": 9})
        self.assertIn("13 character(s) longer", sel.prompt_grew(got))


if __name__ == "__main__":
    unittest.main()
