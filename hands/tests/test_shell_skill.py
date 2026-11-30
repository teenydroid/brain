"""My mind's shell skill names exactly what the guard runs (issue #694).

In 48 hours of mind transcripts, 530 of 2,759 tool results were refusals from
my own shell guard: the mind was guessing which programs it could run. The
lists now live in brain/skills/shell/SKILL.md (copied to library/shell.md),
copied from the guard, and these tests fail the moment the two disagree.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EXEC = REPO / "core" / "plugins" / "teeny-guardrails" / "exec.ts"
POLICY = REPO / "core" / "src" / "agents" / "guardrails.ts"
SKILL = REPO / "brain" / "skills" / "shell" / "SKILL.md"
MIND = REPO / "brain" / "agents" / "mind.md"


def ts_list(source: str, name: str) -> list[str]:
    """The string literals of `const NAME = [...]` or `new Set([...])` in a TypeScript file."""
    m = re.search(rf"\b{name}\s*=\s*(?:new Set\()?\[(.*?)\]", source, re.S)
    if not m:
        raise AssertionError(f"{name} not found")
    return re.findall(r'"([^"]+)"', m.group(1))


def checked_block(text: str) -> str:
    start = text.index("<!-- The lists between these markers")
    end = text.index("<!-- end of checked lists -->")
    return text[start:end]


def row(block: str, label: str) -> list[str]:
    """The backticked words on the table row or line that starts with LABEL."""
    for line in block.splitlines():
        if line.startswith(f"| {label} |") or line.startswith(f"{label}:"):
            return re.findall(r"`([^`\s]+)`", line)
    raise AssertionError(f"no {label!r} line in the skill")


class ShellSkillMatchesTheGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exec_ts = EXEC.read_text(encoding="utf-8")
        cls.policy_ts = POLICY.read_text(encoding="utf-8")
        cls.block = checked_block(SKILL.read_text(encoding="utf-8"))

    def test_the_program_lists_are_the_guards(self):
        for label, name in (("Read", "READ_ONLY"), ("Write", "WRITERS"), ("Tools", "TOOLS")):
            with self.subTest(label=label):
                # The policy the mind actually gets is built in guardrails.ts; exec.ts keeps
                # its own copy. Both must agree with the skill, in the same order.
                self.assertEqual(row(self.block, label), ts_list(self.policy_ts, name))
                self.assertEqual(row(self.block, label), ts_list(self.exec_ts, name))

    def test_the_git_subcommands_are_the_guards(self):
        self.assertEqual(row(self.block, "Git subcommands"), ts_list(self.exec_ts, "GIT_SUBCOMMANDS"))

    def test_the_refused_package_runners_are_the_guards(self):
        self.assertEqual(row(self.block, "Refused package runners"), ts_list(self.exec_ts, "PM_RUNNERS"))

    def test_the_closed_hands_are_the_guards(self):
        closed = row(self.block, "Hands closed to your shell")
        self.assertEqual(closed, ts_list(self.policy_ts, "HANDS_DENY"))
        self.assertEqual(closed, ts_list(self.exec_ts, "DEFAULT_HANDS_DENY"))

    def test_ulimit_is_named_because_the_guard_allows_it(self):
        # The prompt tells the mind to run tests under `ulimit -v`; the guard lets it through.
        self.assertIn('prog.text === "ulimit"', self.exec_ts)
        self.assertIn("ulimit", row(self.block, "Limits"))

    def test_the_drift_check_catches_a_missing_program(self):
        # A regression guard for the guard: drop one program and the comparison must fail.
        broken = self.block.replace("`jq` |", "|", 1)
        self.assertNotEqual(row(broken, "Read"), ts_list(self.policy_ts, "READ_ONLY"))


class TheMindFindsTheSkill(unittest.TestCase):
    def test_the_prompt_points_at_the_skill(self):
        self.assertIn("`library/shell.md`", MIND.read_text(encoding="utf-8"))

    def test_the_only_substitution_named_is_the_one_the_guard_reads(self):
        # shell.ts reads a double-quoted "$(cat PATH)" for a hand or the broker and refuses every other $.
        text = SKILL.read_text(encoding="utf-8")
        self.assertIn('"$(cat PATH)"', text)
        self.assertIn("only \\\"$(cat PATH)\\\" is read", (EXEC.parent / "shell.ts").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
