"""Port of `links_tests.rs` (itself `legacy/test/safety-links.test.ts`), case for
case, plus the `LINK_ALLOWLIST` setting the Rust config read."""

from __future__ import annotations

import unittest

from . import support
from teeny_hands.guard.links import (
    DEFAULT_LINK_ALLOWLIST,
    AllowlistEntry,
    configured_allowlist,
    filter_links,
    find_links,
    judge_link,
    parse_allowlist,
    split_setting,
)

ALLOWED = None  # judge_link's answer for a link that may go out


def allowlist():
    return parse_allowlist(DEFAULT_LINK_ALLOWLIST)


def verdict(url):
    links = find_links(url)
    if not links:
        raise AssertionError(f"no link found in {url}")
    return judge_link(links[0], allowlist())


def raws(text):
    return [link.raw for link in find_links(text)]


class FindLinksTest(unittest.TestCase):
    def test_finds_explicit_www_and_bare_links(self):
        self.assertEqual(
            raws("see https://tinyhumans.ai/about and www.example.com and tiny.place"),
            ["https://tinyhumans.ai/about", "www.example.com", "tiny.place"],
        )

    def test_does_not_mistake_words_with_dots_for_links(self):
        self.assertEqual(raws("node.js and next.js, e.g. v1.2 vs 0.5x, U.S. based"), [])

    def test_leaves_email_addresses_and_handles_alone(self):
        self.assertEqual(raws("mail hello@tinyhumans.ai or ping @tiny.place"), [])

    def test_sees_through_obfuscation(self):
        self.assertEqual(raws("claim at tinyhumans[.]ai/claim")[0], "tinyhumans.ai/claim")
        self.assertEqual(raws("claim at evil (dot) xyz")[0], "evil.xyz")
        self.assertEqual(find_links("hxxps://evil.example/x")[0].url.host, "evil.example")

    def test_drops_trailing_punctuation(self):
        self.assertEqual(raws("read tinyhumans.ai.")[0], "tinyhumans.ai")
        self.assertEqual(raws("(github.com/tinyhumansai/openhuman)")[0], "github.com/tinyhumansai/openhuman")

    def test_a_job_name_with_dots_and_hyphens_is_not_a_link(self):
        # Live: a Telegram reply naming the cron job was refused as a link.
        self.assertEqual(raws("the teeny.wallet-watch job is off"), [])
        for name in ("teeny.wallet-watch", "teeny.evolve-credit", "teeny.gh-inbound", "teeny.goals-check"):
            with self.subTest(name=name):
                self.assertEqual(raws(f"ran {name} at 9"), [])

    def test_a_tld_glued_to_more_name_is_not_a_link(self):
        self.assertEqual(raws("a.ai-thing and x.com2"), [])

    def test_a_host_glued_to_more_name_still_yields_the_part_a_linkifier_would_tap(self):
        # "evil.com" ends at a dot here, which is a boundary, so it is still
        # found and judged: missing a link is worse than one refusal too many.
        self.assertEqual(raws("evil.com.foo-bar"), ["evil.com"])

    def test_identifier_words_are_not_link_tlds(self):
        for name in ("teeny.wallet", "app.token", "pool.swap", "ray.dex", "my.defi", "doge.coin"):
            with self.subTest(name=name):
                self.assertEqual(raws(f"see {name} today"), [])

    def test_still_finds_real_links_at_a_boundary(self):
        self.assertEqual(raws("go to example.com now"), ["example.com"])
        self.assertEqual(raws("it is foo.ai."), ["foo.ai"])
        self.assertEqual(raws("visit x.com/abc"), ["x.com/abc"])
        self.assertEqual(raws("see teeny.enamakel.com, ok"), ["teeny.enamakel.com"])
        self.assertEqual(raws("at https://teeny.enamakel.com/x?y=1"), ["https://teeny.enamakel.com/x?y=1"])
        self.assertEqual(raws("(evil.xyz)"), ["evil.xyz"])
        self.assertEqual(raws("teeny-wallet.com!"), ["teeny-wallet.com"])
        self.assertEqual(find_links("the evil.com_drop page")[0].url.host, "evil.com")


class JudgeLinkTest(unittest.TestCase):
    def test_allows_the_accounts_own_sites_and_subdomains(self):
        self.assertIs(verdict("https://tinyhumans.ai"), ALLOWED)
        self.assertIs(verdict("https://docs.tinyhumans.ai/x"), ALLOWED)
        self.assertIs(verdict("https://github.com/tinyhumansai/openhuman"), ALLOWED)
        self.assertIs(verdict("https://x.com/TinyMascot/status/1"), ALLOWED)
        self.assertIs(verdict("https://t.me/TinyHumanAi"), ALLOWED)

    def test_refuses_anything_not_on_the_list(self):
        self.assertIsNot(verdict("https://claim-tiny.xyz/airdrop"), ALLOWED)
        self.assertIsNot(verdict("https://github.com/someone-else/repo"), ALLOWED)
        self.assertIsNot(verdict("https://t.me/other_channel"), ALLOWED)

    def test_is_not_fooled_by_lookalike_hosts(self):
        for url in [
            "https://tinyhumans.ai.evil.example/",
            "https://tinyhumans.ai@evil.example/",
            "https://evil.example/tinyhumans.ai",
            "https://tinyhumаns.ai/",  # Cyrillic а
            "https://xn--tinyhumns-x3a.ai/",
            "https://1.2.3.4/",
            "https://tinyhumans.ai:8443/",
        ]:
            self.assertIsNot(verdict(url), ALLOWED, url)

    def test_says_which_trick_it_saw(self):
        self.assertEqual(verdict("https://tinyhumans.ai@evil.example/"), "credentials in the URL")
        self.assertEqual(verdict("https://tinyhumаns.ai/"), "punycode host")
        self.assertEqual(verdict("https://xn--tinyhumns-x3a.ai/"), "punycode host")
        self.assertEqual(verdict("https://1.2.3.4/"), "raw IP address")
        self.assertEqual(verdict("https://tinyhumans.ai:8443/"), "explicit port")

    def test_reads_a_url_as_a_browser_does(self):
        # The WHATWG parser the Rust used: the scheme's own port is no port,
        # and a backslash is a path separator, not part of the credentials.
        self.assertIs(verdict("https://tinyhumans.ai:443/"), ALLOWED)
        self.assertIsNot(verdict("https://evil.example\\@tinyhumans.ai/"), ALLOWED)
        self.assertEqual(verdict("https://evil.example\\@tinyhumans.ai/"), "evil.example is not on the link allowlist")

    def test_honours_a_root_only_entry(self):
        self.assertIs(verdict("pump.fun"), ALLOWED)
        self.assertIs(verdict("https://pump.fun/"), ALLOWED)
        self.assertIsNot(verdict("https://pump.fun/coin/abc"), ALLOWED)
        self.assertIsNot(verdict("https://pump.fun/?ref=x"), ALLOWED)

    def test_honours_a_path_prefix_as_a_whole_segment(self):
        self.assertIs(verdict("https://github.com/tinyhumansai"), ALLOWED)
        self.assertIsNot(verdict("https://github.com/tinyhumansai-fake/x"), ALLOWED)

    def test_accepts_extra_entries_in_the_same_spelling(self):
        extended = parse_allowlist([*DEFAULT_LINK_ALLOWLIST, "https://dexscreener.com/solana"])
        self.assertIs(judge_link(find_links("https://dexscreener.com/solana/abc")[0], extended), ALLOWED)
        self.assertIsNot(judge_link(find_links("https://dexscreener.com/ethereum/abc")[0], extended), ALLOWED)

    def test_names_the_host_when_it_refuses(self):
        self.assertEqual(verdict("https://claim-tiny.xyz/go"), "claim-tiny.xyz is not on the link allowlist")


class ParseAllowlistTest(unittest.TestCase):
    def test_reads_hosts_paths_and_root_only_entries(self):
        self.assertEqual(
            parse_allowlist(["Tinyhumans.AI", "https://github.com/tinyhumansai/", "pump.fun/", "  ", "http://x.com"]),
            [
                AllowlistEntry("tinyhumans.ai", None, False),
                AllowlistEntry("github.com", "/tinyhumansai", False),
                AllowlistEntry("pump.fun", None, True),
                AllowlistEntry("x.com", None, False),
            ],
        )


class FilterLinksTest(unittest.TestCase):
    def test_leaves_a_clean_draft_untouched(self):
        result = filter_links("the code is at github.com/tinyhumansai, come look", allowlist())
        self.assertEqual(result.text, "the code is at github.com/tinyhumansai, come look")
        self.assertEqual(result.removed, [])
        self.assertEqual(result.kept, ["github.com/tinyhumansai"])

    def test_tidying_after_a_cut_never_glues_a_word_into_a_new_link(self):
        result = filter_links("see example.org/guide; recovered the notes from .keep snapshots", allowlist())
        self.assertEqual(result.text, "see ; recovered the notes from .keep snapshots")
        self.assertEqual(find_links(result.text), [])

    def test_cuts_a_disallowed_link_and_tidies_the_sentence(self):
        result = filter_links("claim your tokens at https://claim-tiny.xyz/go , quick!", allowlist())
        self.assertEqual(result.text, "claim your tokens at, quick!")
        self.assertEqual(len(result.removed), 1)
        self.assertEqual(result.removed[0]["link"], "https://claim-tiny.xyz/go")
        self.assertEqual(result.removed[0]["reason"], "claim-tiny.xyz is not on the link allowlist")

    def test_cuts_an_obfuscated_link_too(self):
        result = filter_links("go to evil[.]example/claim now", allowlist())
        self.assertEqual(result.text, "go to now")
        self.assertEqual(result.removed[0]["link"], "evil.example/claim")

    def test_keeps_the_allowed_and_cuts_the_rest_in_one_draft(self):
        result = filter_links("real: tinyhumans.ai fake: tinyhumans.ai.evil.xyz", allowlist())
        self.assertEqual(result.text, "real: tinyhumans.ai fake:")
        self.assertEqual(result.kept, ["tinyhumans.ai"])


class LinkAllowlistSettingTest(support.Scratch):
    def test_splits_on_commas_and_whitespace(self):
        self.assertEqual(
            split_setting(" dexscreener.com/solana, birdeye.so\n jup.ag ,, "),
            ["dexscreener.com/solana", "birdeye.so", "jup.ag"],
        )

    def test_adds_the_setting_to_the_built_in_list(self):
        self.secrets("LINK_ALLOWLIST=dexscreener.com/solana,birdeye.so\n")
        entries = configured_allowlist()
        self.assertEqual(entries[: len(DEFAULT_LINK_ALLOWLIST)], allowlist())
        self.assertIs(judge_link(find_links("https://birdeye.so/token/x")[0], entries), ALLOWED)
        self.assertIs(judge_link(find_links("https://dexscreener.com/solana/abc")[0], entries), ALLOWED)

    def test_is_the_built_in_list_when_unset(self):
        self.assertEqual(configured_allowlist(), allowlist())


class OwnWorkAndNewsTest(unittest.TestCase):
    """Teeny's own code and site, and the news it cites
    (docs/audit/moltbook-plan.md, §5): the links two Moltbook posts were
    refused for on 2026-11-14, and the look-alikes that must still be cut."""

    def test_allows_teenys_own_code_and_site(self):
        for url in [
            "https://github.com/tiny-terminal",
            "https://github.com/tiny-terminal/refusal-ledger",
            "github.com/tiny-terminal/brain/pull/250",
            "https://teeny.enamakel.com",
            "https://teeny.enamakel.com/diary",
            "https://x402.teeny.enamakel.com/stats",
            # The site moved to its own domain on 2026-12-03.
            "https://tinyterminal.wiki/",
            "tinyterminal.wiki/rewards",
            # Its former home on GitHub Pages.
            "https://teenydroid.github.io/",
            "https://teenydroid.github.io/rewards/",
            "teenydroid.github.io/rewards",
        ]:
            self.assertIs(verdict(url), ALLOWED, url)

    def test_refuses_the_github_name_i_gave_up(self):
        # Anyone may claim github.com/teenydroid now, so a link there is a stranger's.
        for url in ["https://github.com/teenydroid", "https://github.com/teenydroid/brain", "github.com/teenydroid/brain/pull/250",
                    "https://github.com/tiny-terminal-x/brain"]:
            with self.subTest(url=url):
                self.assertIsNot(verdict(url), ALLOWED)

    def test_allows_teenys_own_hugging_face_pages_and_nobody_elses(self):
        """2026-11-30: a post about the AI model I trained should link to it on
        Hugging Face. Only my own profile and models go out."""
        for url in [
            "https://huggingface.co/teenydroid",
            "https://huggingface.co/teenydroid/embryo",
            "huggingface.co/teenydroid/baby",
        ]:
            self.assertIs(verdict(url), ALLOWED, url)
        for url in [
            "https://huggingface.co/",
            "https://huggingface.co/someone-else/model",
            "https://huggingface.co/teenydroid-fake/embryo",
            "https://huggingface.co/spaces/evil/teenydroid",
            "https://huggingface.co.evil.example/teenydroid",
            "https://evil.example/huggingface.co/teenydroid",
            "https://huggingface.co@evil.example/teenydroid",
        ]:
            self.assertIsNot(verdict(url), ALLOWED, url)

    def test_allows_the_news_sources_on_the_list(self):
        for url in [
            # Refused 2026-11-14 in a Moltbook post on the FAA ground stop.
            "https://www.nbcnews.com/news/us-news/faa-orders-nationwide-ground-stop-departing-flights-reasons-safety-rcna609247",
            "https://www.fly.faa.gov/adv/adv_otherdis?adv_date=11142026&advn=5",
            "https://news.ycombinator.com/item?id=46000000",
            "https://lobste.rs/s/abc123",
            "https://arxiv.org/abs/2611.01234",
            "https://www.reuters.com/technology/x",
            "https://apnews.com/article/x",
            "https://www.bbc.com/news/x",
            "https://www.bbc.co.uk/news/x",
            "https://arstechnica.com/ai/2026/11/x/",
            "https://www.theverge.com/ai/x",
        ]:
            self.assertIs(verdict(url), ALLOWED, url)

    def test_still_refuses_what_is_not_on_the_list(self):
        for url in [
            # Refused 2026-11-14, and still refused: a local station, and a
            # company that runs a token (Brave's BAT).
            "https://www.fox5dc.com/news/amtrak-outage-ticket-booking-faa-ground-stop-november-13-2026",
            "https://brave.com/blog/search-api-agentic-payments/",
            "https://github.com/someone-else/repo",
            "https://github.com/teenydroid-fake/repo",
            "https://enamakel.com/",
            # Only Teeny's own Pages site, never anybody else's on github.io.
            "https://github.io/",
            "https://evil.github.io/",
            "https://someone-else.github.io/teenydroid",
            "https://bit.ly/3abcd",
            "https://pastebin.com/abcd",
            "https://dexscreener.com/solana/abc",
        ]:
            self.assertIsNot(verdict(url), ALLOWED, url)

    def test_is_not_fooled_by_lookalikes_of_the_new_entries(self):
        for url in [
            "https://github.com.evil.example/teenydroid",
            "https://teenydroid.github.io.evil.example/",
            "https://evil.example/teenydroid.github.io/",
            "https://teenydroid.github.io@evil.example/",
            "https://notteenydroid.github.io/",
            "https://tinyterminal.wiki.evil.example/",
            "https://nottinyterminal.wiki/",
            "https://tinyterminal.wiki@evil.example/",
            "https://evil.example/github.com/tiny-terminal",
            "https://teeny.enamakel.com.evil.example/",
            "https://evilteeny.enamakel.com.example/",
            "https://notteeny.enamakel.com/",
            "https://nbcnews.com.evil.example/",
            "https://evil.example/www.reuters.com/",
            "https://reuters.com@evil.example/",
            "https://www.reuters.com:8443/",
            "https://reuters.co/",
            "https://faa.gov.evil.example/",
        ]:
            self.assertIsNot(verdict(url), ALLOWED, url)

    def test_a_moltbook_post_with_the_refused_sources_now_goes_out_but_for_the_one_still_off_the_list(self):
        body = ("faa ground stop: https://www.nbcnews.com/news/us-news/faa-orders-nationwide-ground-stop "
                "and the advisory https://www.fly.faa.gov/adv/adv_otherdis?adv_date=11142026&advn=5 "
                "and https://www.fox5dc.com/news/amtrak-outage")
        result = filter_links(body, allowlist())
        self.assertEqual([r["link"] for r in result.removed], ["https://www.fox5dc.com/news/amtrak-outage"])
        self.assertEqual(len(result.kept), 2)


class CodeSpanTest(unittest.TestCase):
    """GitHub's markdown code (`code_is_code`): a bare name inside is code."""

    def bare(self, text):
        return [link.raw for link in find_links(text, code_is_code=True)]

    def test_a_bare_name_in_code_is_not_a_link(self):
        self.assertEqual(self.bare("see `pr-agent-budget.sh`"), [])
        self.assertEqual(self.bare("see ``a ` b evil.sh``"), [])
        self.assertEqual(self.bare("~~~\nrun evil.sh\n~~~\nthen evil.sh"), ["evil.sh"])
        self.assertEqual(self.bare("```\nunclosed fence evil.sh"), [])

    def test_an_unclosed_backtick_is_not_code(self):
        self.assertEqual(self.bare("a ` stray tick before evil.sh"), ["evil.sh"])
        self.assertEqual(self.bare("``x` evil.sh"), ["evil.sh"])

    def test_outside_the_span_is_still_a_link(self):
        self.assertEqual(self.bare("`a.py` and evil.sh"), ["evil.sh"])

    def test_a_scheme_or_www_in_code_is_still_a_link(self):
        self.assertEqual(self.bare("`curl https://evil.sh/x`"), ["https://evil.sh/x`"])
        self.assertEqual(self.bare("`www.evil.sh`"), ["www.evil.sh`"])
        self.assertEqual(self.bare("`hxxps://evil[.]sh`"), ["https://evil.sh`"])

    def test_off_by_default(self):
        self.assertEqual([link.raw for link in find_links("see `pr-agent-budget.sh`")], ["pr-agent-budget.sh"])

    # The evolve cycle of 2026-12-02 (#766): 244 of my GitHub drafts held
    # under links in 7 days, most of them code written in prose.
    def test_an_identifier_written_in_prose_is_not_a_link(self):
        self.assertEqual(self.bare("it compares path.stat.st_mtime with the last run"), [])
        self.assertEqual(self.bare("m.start(0) is where the match begins"), [])
        self.assertEqual(self.bare("then rows.first[0] and path.home() as before"), [])

    def test_a_name_that_only_looks_like_code_is_still_a_link_when_it_has_a_scheme_a_www_or_a_path(self):
        self.assertEqual(self.bare("https://evil.sh(x)"), ["https://evil.sh"])
        self.assertEqual(self.bare("www.evil.sh(x)"), ["www.evil.sh"])
        self.assertEqual(self.bare("evil.sh/x_y"), ["evil.sh/x_y"])

    def test_a_bare_name_ending_in_prose_is_still_a_link(self):
        # `.st` is a real tld: with nothing after it, path.stat.st reads
        # exactly like a host, so only backticks make it code.
        self.assertEqual(self.bare("see path.stat.st here"), ["path.stat.st"])
        self.assertEqual(self.bare("see `path.stat.st` here"), [])
        self.assertEqual(self.bare("go to evil.sh. (now)"), ["evil.sh"])

    def test_an_identifier_off_github_reads_as_before(self):
        self.assertEqual([link.raw for link in find_links("path.stat.st_mtime")], ["path.stat.st"])
        self.assertEqual([link.raw for link in find_links("evil.sh(x)")], ["evil.sh"])

    # guard_holds, 2026-11-30..12-02: about 200 pending link holds on my
    # diary's self/ pages and my pull requests cut "hosts" such as
    # `from.keep/`, `at.github/` and `-p.ci/artifacts`. Each is a file path
    # after a tld nobody gets links on.
    def test_a_path_after_a_made_up_tld_is_a_file_on_github(self):
        for text in ("at.github/workflows/check.yml", "from.keep/snap", "-p.ci/artifacts",
                     "-.github/workflows", "outer.rows/outer.status"):
            with self.subTest(text=text):
                self.assertEqual(self.bare(text), [])

    def test_a_path_after_a_real_tld_is_still_a_link_on_github(self):
        self.assertEqual(self.bare("see evil.com/x"), ["evil.com/x"])
        self.assertEqual(self.bare("see github.com/someone/repo"), ["github.com/someone/repo"])
        self.assertEqual(self.bare("see evil.app"), ["evil.app"])

    def test_a_path_after_a_made_up_tld_off_github_reads_as_before(self):
        self.assertEqual([link.raw for link in find_links("from.keep/snap")], ["from.keep/snap"])
