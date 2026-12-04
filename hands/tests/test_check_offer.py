"""Tests for home/tools/check-offer/run.py (issue #843).

The tool is loaded from source, never imported as a module: its folder
name has a dash. The pass test runs the checker against the shipped page
and README in this checkout; the fail tests run it against copies in a
temporary directory with one required piece removed.
"""
from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "home" / "tools" / "check-offer" / "run.py"

_spec = importlib.util.spec_from_file_location("check_offer", TOOL)
check_offer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_offer)


class CheckOfferTest(unittest.TestCase):
    def test_passes_on_the_shipped_page(self):
        ok, missing = check_offer.check_offer(REPO / "docs" / "offer.md", REPO / "README.md")
        self.assertTrue(ok, missing)
        self.assertEqual(missing, [])

    def _copy_page(self, tmp, remove):
        page = (REPO / "docs" / "offer.md").read_text(encoding="utf-8")
        self.assertIn(remove, page)
        copy = Path(tmp) / "offer.md"
        copy.write_text(page.replace(remove, "REMOVED\n"), encoding="utf-8")
        readme = Path(tmp) / "README.md"
        shutil.copy(REPO / "README.md", readme)
        return copy, readme

    def test_fails_when_a_required_section_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            page, readme = self._copy_page(tmp, "## Sample report")
            ok, missing = check_offer.check_offer(page, readme)
            self.assertFalse(ok)
            self.assertTrue(any("Sample report" in m for m in missing), missing)

    def test_fails_when_the_order_prefix_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            page, readme = self._copy_page(tmp, "[order]")
            ok, missing = check_offer.check_offer(page, readme)
            self.assertFalse(ok)
            self.assertTrue(any("[order]" in m for m in missing), missing)

    def test_fails_when_the_requests_only_line_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            page, readme = self._copy_page(tmp, "Taking requests, not payment")
            ok, missing = check_offer.check_offer(page, readme)
            self.assertFalse(ok)
            self.assertTrue(any("Taking requests" in m for m in missing), missing)

    def test_fails_when_the_readme_link_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "offer.md"
            shutil.copy(REPO / "docs" / "offer.md", page)
            readme = Path(tmp) / "README.md"
            text = (REPO / "README.md").read_text(encoding="utf-8")
            self.assertIn("docs/offer.md", text)
            readme.write_text(text.replace("docs/offer.md", "docs/nope.md"), encoding="utf-8")
            ok, missing = check_offer.check_offer(page, readme)
            self.assertFalse(ok)
            self.assertTrue(any("README" in m for m in missing), missing)

    def test_a_page_or_readme_that_is_not_utf8_is_a_missing_answer_not_a_crash(self):
        # read_text raises UnicodeDecodeError (a ValueError, not OSError) on
        # bytes that are not UTF-8; the tool promises one JSON object and
        # exit 1 when anything is missing, never a traceback.
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "offer.md"
            page.write_bytes(b"\xff\xfe not utf-8")
            readme = Path(tmp) / "README.md"
            shutil.copy(REPO / "README.md", readme)
            ok, missing = check_offer.check_offer(page, readme)
            self.assertFalse(ok)
            self.assertTrue(any("cannot read offer page" in m for m in missing), missing)
            shutil.copy(REPO / "docs" / "offer.md", page)
            readme.write_bytes(b"\xff\xfe not utf-8")
            ok, missing = check_offer.check_offer(page, readme)
            self.assertFalse(ok)
            self.assertTrue(any("cannot read README" in m for m in missing), missing)

    def test_the_sample_report_labels_add_up_to_its_records(self):
        import re
        page = (REPO / "docs" / "offer.md").read_text(encoding="utf-8")
        sample = page.split("## Sample report", 1)[1].split("## How to order", 1)[0]
        total = int(re.search(r"Dataset: ([\d,]+) records", sample).group(1).replace(",", ""))
        line = re.search(r"- Labels: (.+)", sample).group(1)
        counts = [int(n) for n in re.findall(r"(?:`\w+`|no label) (\d+) \(", line)]
        self.assertEqual(sum(counts), total, line)
        # A fix that names N unlabelled records needs the labels line to show them.
        for n in re.findall(r"(\d+) records (?:with|that have) no label", sample):
            self.assertIn(f"no label {n} (", line)

    def test_the_page_promises_no_deadline(self):
        page = (REPO / "docs" / "offer.md").read_text(encoding="utf-8")
        self.assertNotRegex(page, r"(?i)within \d+ (hour|day|week)")


if __name__ == "__main__":
    unittest.main()
