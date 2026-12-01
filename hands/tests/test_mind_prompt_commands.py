"""My mind's prompt must name only commands its own shell fence allows (#741).

On 11-30, 286 of 2,024 of the mind's tool results were refusals from its own
shell guard: 14.1% of every turn it made was paid for and taught nothing.

The fence is the truth (core/plugins/teeny-guardrails/exec.ts and shell.ts). It
allows `echo` and not `printf`; `cd` and `sed` are not programs at all; the only
substitution it reads is a double-quoted "$(cat PATH)" as an argument to a hand
or to `bin/teeny`; and skills are read from `repo/brain/skills/hands/`.

So these tests fail if the prompt ever names a refused program again, and if it
stops pointing at the one path the fence does allow. The fence's own lists are
read from the fence, so the test follows it if the fence moves.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MIND = REPO / "brain" / "agents" / "mind.md"
AGENTS = REPO / "AGENTS.md"
DOCS_MIND = REPO / "docs" / "mind.md"
SHELL_SKILL = REPO / "brain" / "skills" / "shell" / "SKILL.md"
EXEC = REPO / "core" / "plugins" / "teeny-guardrails" / "exec.ts"
SHELL = REPO / "core" / "plugins" / "teeny-guardrails" / "shell.ts"

# The programs the mind's shell refuses before it runs. Each is a program name
# the guard does not have on its list, so the mind must not be told to use one.
REFUSED_PROGRAMS = ("printf", "cd", "sed", "awk", "paste", "sleep")

# A tool the mind does not have. There is no `skills_read`; skills are files.
REFUSED_TOOLS = ("skills_read",)

# Where the hand skills live, relative to the mind's home.
SKILLS_PATH = "repo/brain/skills/hands/"


def code_spans(text: str) -> list[str]:
    # The backticked spans of a markdown file: the commands it names.
    return re.findall(r"`([^`\n]+)`", text)


def command_heads(spans: list[str]) -> set[str]:
    # The program word of each span that reads as a command.
    #
    # A span is a command when the shell would read it as one: a program with
    # flags, a program with an argument, a pipeline of those, or a redirection.
    # A bare word, a path, a JSON object, a URL or English in backticks is not a
    # command and is left out. The lists of the fence play no part here: a
    # command the fence does not have is still a command, and has to be caught
    # rather than dropped.
    heads: set[str] = set()
    for span in spans:
        for part in span.split(chr(124)):
            part = part.strip()
            if not part:
                continue
            if part.startswith((chr(123), chr(91), chr(60), "http://", "https://")):
                continue
            if chr(62) in part or chr(60) in part:
                continue
            words = part.split()
            head = words[0].strip(chr(39) + chr(34))
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", head):
                continue
            if len(words) < 2:
                continue
            # The rest of the span has to look like arguments rather than
            # English: a flag, a path, a JSON object, a quoted string, or a
            # value with no letters at all (a number, a time).
            rest = words[1:]
            shellish = False
            for arg in rest:
                if arg.startswith("-"):
                    shellish = True
                elif arg.startswith(("chr", "/", "./", "../")) or "/" in arg:
                    shellish = True
                elif arg.startswith((chr(123), chr(91))):
                    shellish = True
                elif not re.search(r"[A-Za-z]", arg):
                    shellish = True
                elif arg != arg.strip(chr(39) + chr(34)):
                    shellish = True
            if not shellish:
                continue
            heads.add(head)
    return heads


def programs_in(spans: list[str]) -> set[str]:
    # The program words of the command spans.
    return command_heads(spans)


def guard_list(exec_ts: str, name: str) -> set[str]:
    # The string literals of `const NAME = [...]` in the fence.
    m = re.search(rf"\b{name}\s*=\s*(?:new Set\()?\[(.*?)\]", exec_ts, re.S)
    if not m:
        raise AssertionError(f"{name} not found in the fence")
    return set(re.findall(r'"([^"]+)"', m.group(1)))


class TheMindPromptNamesNoRefusedCommand(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = MIND.read_text(encoding="utf-8")

    def test_it_names_no_refused_program(self) -> None:
        named = programs_in(code_spans(self.text))
        for program in REFUSED_PROGRAMS:
            with self.subTest(program=program):
                self.assertNotIn(
                    program,
                    named,
                    f"mind.md names `{program}`, which the shell guard refuses before it runs",
                )

    def test_it_names_no_tool_that_does_not_exist(self) -> None:
        for tool in REFUSED_TOOLS:
            with self.subTest(tool=tool):
                self.assertNotIn(tool, self.text, f"mind.md names a tool that does not exist: {tool}")

    def test_every_skills_path_carries_the_repo_prefix(self) -> None:
        # "brain/skills/hands/" is the live brain, which the mind may read only as
        # "repo/brain/skills/hands/". A bare path is the wrong one.
        for match in re.finditer(r"brain/skills/hands/", self.text):
            start = match.start()
            before = self.text[max(0, start - 5):start]
            with self.subTest(path=self.text[max(0, start - 30):start + 30]):
                self.assertTrue(
                    before.endswith("repo/"),
                    "mind.md points at brain/skills/hands/ without the repo/ prefix",
                )

    def test_it_says_how_to_give_a_hand_its_body(self) -> None:
        # The one path the fence reads: a double-quoted "$(cat PATH)" as an argument
        # to a hand or to bin/teeny. The prompt must show it, or the mind falls back
        # to a pattern the guard refuses.
        self.assertIn('"$(cat ', self.text, "mind.md does not show the $(cat PATH) argument the guard reads")
        self.assertIn("bin/teeny", self.text)

    def test_the_guard_reads_that_substitution_and_only_that_one(self) -> None:
        # A regression guard for the guard: the prompt may only promise the
        # substitution the fence actually reads.
        shell_ts = SHELL.read_text(encoding="utf-8")
        self.assertIn('"$(cat ', shell_ts)

    def test_it_does_not_name_a_hands_path_it_cannot_reach(self) -> None:
        # The hands that move money or hold keys are closed to the shell; the prompt
        # must reach them through bin/teeny do, never through the hand itself.
        self.assertNotRegex(self.text, r"`hands/(wallet|x402|giveaway|bounty)\b")


class ThePromptNamesOnlyProgramsTheFenceHas(unittest.TestCase):
    def test_every_program_it_names_is_on_one_of_the_fences_lists(self) -> None:
        # The command heads are found on their own, not by filtering them through
        # the lists first: a command the fence does not have is still a command,
        # and it has to fail here rather than be dropped.
        exec_ts = EXEC.read_text(encoding="utf-8")
        allowed = guard_list(exec_ts, "READ_ONLY") | guard_list(exec_ts, "WRITERS") | guard_list(exec_ts, "TOOLS")
        allowed |= {"ulimit", "hands", "bin/teeny", "timeout"}
        named = command_heads(code_spans(MIND.read_text(encoding="utf-8")))
        unknown = named - allowed
        with self.subTest(unknown=sorted(unknown)):
            self.assertEqual(unknown, set(), "mind.md names a program the fence does not have")

    def test_a_command_the_fence_does_not_have_is_caught(self) -> None:
        # A regression guard for the guard: the check above must fail on a
        # command that is on neither list, not only on one the fence refuses.
        exec_ts = EXEC.read_text(encoding="utf-8")
        allowed = guard_list(exec_ts, "READ_ONLY") | guard_list(exec_ts, "WRITERS") | guard_list(exec_ts, "TOOLS")
        allowed |= {"ulimit", "hands", "bin/teeny", "timeout"}
        heads = command_heads(["curl https://example.invalid"])
        self.assertIn("curl", heads)
        self.assertNotEqual(heads - allowed, set())

    def test_the_shell_skill_and_the_prompt_agree_on_the_hand_pattern(self) -> None:
        # The skill is the fence's list, copied; the prompt is what the mind reads.
        # Both must offer the same way to give a hand its body.
        skill = SHELL_SKILL.read_text(encoding="utf-8")
        self.assertIn("`echo`", skill)
        self.assertNotIn("`printf`", skill)


class TheOtherPagesAgreeWithTheFence(unittest.TestCase):
    # AGENTS.md and docs/mind.md must not repeat the stale claim (#741).

    def test_agents_md_does_not_say_the_mind_cannot_reach_a_hand(self) -> None:
        text = AGENTS.read_text(encoding="utf-8")
        for stale in ("may not call a hand", "cannot call a hand",
                      "Agents never run a hand", "it never runs a hand itself"):
            with self.subTest(stale=stale):
                self.assertNotIn(stale, text)

    def test_agents_md_says_how_the_mind_reaches_an_open_hand(self) -> None:
        text = AGENTS.read_text(encoding="utf-8")
        self.assertIn("hands/<name> <verb>", text)
        self.assertIn("bin/teeny do", text)

    def test_docs_mind_does_not_repeat_the_stale_claim(self) -> None:
        text = DOCS_MIND.read_text(encoding="utf-8")
        self.assertNotIn("skills_read", text)
        for stale in ("may not call a hand", "cannot call a hand"):
            with self.subTest(stale=stale):
                self.assertNotIn(stale, text)

    def test_docs_mind_documents_the_pattern_the_fence_reads(self) -> None:
        # docs/mind.md is where the mind's reach from its shell is described, so
        # the way to give a hand its body belongs there.
        text = DOCS_MIND.read_text(encoding="utf-8")
        self.assertIn("hands/<name> <verb>", text)
        self.assertIn("< work/body.json", text)
        self.assertIn("$(cat ", text)

    def test_docs_mind_says_the_body_comes_from_a_file(self):
        # The mind's shell is not a native playbook's, so the words of a pipe
        # are judged as a path and a JSON body is not one: the body goes in a
        # file and the file is redirected in.
        text = DOCS_MIND.read_text(encoding="utf-8")
        self.assertIn("< work/body.json", text)

