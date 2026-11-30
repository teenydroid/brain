"""moltbook-threads: an empty talk-back list never ends the whole run.

#700 taught the playbook to skip quietly when the comment cap is full or the
owed backlog has no words, but it ended the run whenever `own-threads` was
empty too. That list is empty on most runs, so with cap room left the run
stopped before the fresh-post picks and the open promises: the very comments
the playbook exists for. Only a full cap ends the run before picking.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PLAYBOOK = REPO / "brain" / "playbooks" / "moltbook-threads.md"


def body() -> str:
    return PLAYBOOK.read_text(encoding="utf-8").split("+++", 2)[2]


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.;])\s+", text) if s.strip()]


class ThreadsPlaybookTest(unittest.TestCase):
    def test_an_empty_or_wordless_talk_back_list_does_not_end_the_run(self):
        for s in sentences(body()):
            if "`own-threads` is empty" in s or "lacks words" in s:
                self.assertNotIn("end the run", s, s)
                self.assertNotIn("an empty `own-threads` list is the same case", s, s)

    def test_with_no_talk_back_the_run_goes_on_to_the_promises_and_fresh_posts(self):
        text = body()
        self.assertIn("skip only the talk-backs and go on to the open promises and the fresh-post picks", text)

    def test_only_a_full_cap_ends_the_run_before_picking(self):
        enders = [s for s in sentences(body()) if "end the run" in s]
        self.assertEqual(len(enders), 1, enders)
        self.assertIn("allowance is 0", enders[0])
        self.assertIn('"cap full"', enders[0])

    def test_every_skip_it_names_is_one_line_of_json(self):
        # A plain-words skip failed the JSON parse and was logged as a failed run.
        skips = re.findall(r'\{"action": "skip"[^}]*\}', body())
        self.assertGreaterEqual(len(skips), 2)
        for s in skips:
            self.assertEqual(json.loads(s)["action"], "skip")
        self.assertNotRegex(body(), r"If nothing fits, skip\.")


if __name__ == "__main__":
    unittest.main()
