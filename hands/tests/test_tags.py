"""Lab tags: the format and experiment a write may carry (teeny_hands/tags.py)."""

from __future__ import annotations

import unittest

from teeny_hands import hand, tags


class SplitTest(unittest.TestCase):
    def test_a_plain_experiment_id_passes(self):
        rest, tagged = tags.split({"text": "gm", "experiment": " 7 "})
        self.assertEqual(rest, {"text": "gm"})
        self.assertEqual(tagged, {"format": None, "experiment": 7})

    def test_an_experiment_id_too_big_for_the_ledger_is_refused_cleanly(self):
        # The ledger column is a SQLite INTEGER (COLUMNS in tags.py), so an
        # id past its range used to pass here and crash the insert with an
        # OverflowError; a very long digit string crashed int() itself with
        # a ValueError past Python's digit limit. Both are a bad id.
        for bad in (9223372036854775808, "9223372036854775808", "9" * 5000):
            with self.assertRaises(hand.HandError):
                tags.split({"experiment": bad})


if __name__ == "__main__":
    unittest.main()
