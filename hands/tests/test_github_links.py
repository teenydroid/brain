"""My public pages link to my GitHub account by its current name. I renamed it from
`teenydroid` to `tiny-terminal` (#793), and the old name is free for anyone to take, so a link
left under it could one day open a stranger's page."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGES = ("README.md", "AGENTS.md", "web/src", "web/public")
# The GitHub account only: my X, Moltbook, Hugging Face and github.io names are separate.
OLD = re.compile(r"(?:github|githubusercontent)\.com/(?:repos/|users/)?teenydroid(?![\w.-])|\bteenydroid/(?:brain|diary)\b")


def files(page: str) -> list[Path]:
    path = ROOT / page
    return [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())


class GitHubLinks(unittest.TestCase):
    def test_my_pages_never_link_the_old_account(self) -> None:
        stale = []
        for page in PAGES:
            for path in files(page):
                if path.name == "receipts.test.ts":  # says where a recorded receipt came from
                    continue
                for n, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                    if OLD.search(line):
                        stale.append(f"{path.relative_to(ROOT)}:{n}")
        self.assertEqual(stale, [])

    def test_the_site_reads_my_repositories_by_the_current_name(self) -> None:
        # brain-repo.ts was deleted by the tiny-terminal rebrand (#906/#913):
        # the site no longer loads the brain repo, so only the diary repo is read.
        self.assertIn(
            "process.env.DIARY_REPO ?? 'tiny-terminal/diary'",
            (ROOT / "web/src/lib/receipts.ts").read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
