"""hands/rent spends carefully: a budget for the month, a stated reason for
every post, and never a gift to one person.

The regression is rent job #1 (2026-11-27): my beat rented a stranger for
$17.70 to film a lit cake with a follower's handle on the box, to keep a
promise made in an X reply. Nothing reached the follower and nothing was
posted. Every cap held, because every cap only asked how much."""

from __future__ import annotations

import unittest

from rent.support import GOOD, T0, Scratch, create_bounty
from teeny_hands import hand, stimuli
from teeny_hands.people import records
from teeny_hands.rent import actions, settings

DAY = 86400.0

#: The cake job's brief, as my beat wrote it.
CAKE = dict(
    GOOD,
    title="tiny cake, name on the box, candles lit, on camera",
    brief="buy or bake a small single-serving cake. write the word HONEYBDGER88 by hand on the cake box,"
          " light the candles and film about 15 seconds.",
    done="15 seconds of the lit cake, the name on the box clearly visible, and one photo.",
    price_usd=15,
)


class DefaultsTest(unittest.TestCase):
    def test_the_shipped_caps_are_small(self) -> None:
        found = settings.load({})
        self.assertEqual((found.per_bounty_cents, found.per_day_cents, found.per_month_cents), (2000, 2000, 5000))
        self.assertTrue(found.on)

    def test_zero_a_month_is_off(self) -> None:
        found = settings.load({"RENT_MAX_PER_MONTH_USD": "0"})
        self.assertFalse(found.on)
        self.assertIn("RENT_MAX_PER_MONTH_USD", settings.check({"RENT_MAX_PER_MONTH_USD": "0"}))

    def test_a_bounty_cap_above_the_month_is_an_error(self) -> None:
        with self.assertRaises(settings.SettingsError) as caught:
            settings.load({"RENT_MAX_PER_BOUNTY_USD": "60", "RENT_MAX_PER_DAY_USD": "100",
                           "RENT_MAX_PER_MONTH_USD": "50"})
        self.assertIn("RENT_MAX_PER_MONTH_USD", str(caught.exception))


class MonthTest(Scratch):
    def setUp(self) -> None:
        super().setUp()
        self.configure(RENT_MAX_PER_MONTH_USD="50", RENT_OPEN_MAX="10")
        self.rah.on("create_bounty", create_bounty(2360))

    def posts(self) -> int:
        return sum(1 for c in self.rah.made("create_bounty") if not c.arguments.get("dryRun"))

    def test_the_month_counts_thirty_days_across_days(self) -> None:
        actions.post(dict(GOOD))
        self.at(T0 + DAY)
        actions.post(dict(GOOD, title="Hold a second sign about robots"))
        # 47.20 of 50.00 is gone: a new day has room, the month does not.
        self.at(T0 + 2 * DAY)
        with self.assertRaises(hand.Refused) as caught:
            actions.post(dict(GOOD, title="Hold a third sign about robots"))
        self.assertIn("RENT_MAX_PER_MONTH_USD", caught.exception.reason)
        self.assertEqual(self.posts(), 2)
        # Thirty days after the first, its 23.60 has aged out.
        self.at(T0 + 30 * DAY + 1)
        actions.post(dict(GOOD, title="Hold a third sign about robots"))
        self.assertEqual(self.posts(), 3)

    def test_a_spent_month_refuses_before_asking_rentahuman(self) -> None:
        self.configure(RENT_MAX_PER_MONTH_USD="24", RENT_MAX_PER_BOUNTY_USD="24", RENT_MAX_PER_DAY_USD="24",
                       RENT_OPEN_MAX="10")
        actions.post(dict(GOOD))
        calls = len(self.rah.calls)
        self.at(T0 + DAY)
        with self.assertRaises(hand.Refused) as caught:
            actions.post(dict(GOOD, title="Hold a second sign about robots"))
        self.assertIn("budget is spent", caught.exception.reason)
        self.assertEqual(len(self.rah.calls), calls)

    def test_a_draft_counts_from_when_it_is_funded(self) -> None:
        self.rah.on("create_bounty", lambda a: create_bounty(2360)(a) if a.get("dryRun") else
                    {"id": "b2", "status": "draft", "funding": {"status": "unfunded"}})
        actions.post(dict(GOOD))
        # Funded 31 days later: the money left then, so this month counts it.
        self.at(T0 + 31 * DAY)
        self.rah.on("get_bounty", {"id": "b2", "status": "open", "funding": {"status": "funded"}})
        self.rah.on("list_applications", {"data": []})
        actions.poll()
        self.assertEqual(self.jobs()[0]["status"], "posted")
        self.assertEqual(actions.status()["spent_month_cents"], 2360)

    def test_a_post_counts_from_when_it_lands(self) -> None:
        def land(args):
            if args.get("dryRun"):
                return create_bounty(2360)(args)
            self.at(T0 + 90)  # the answer comes back later the same day
            return create_bounty(2360)(args)

        self.rah.on("create_bounty", land)
        actions.post(dict(GOOD))
        [job] = self.jobs()
        self.assertEqual((job["at"], job["posted_at"]), (T0 + 90, T0 + 90))

    def test_status_shows_the_month(self) -> None:
        actions.post(dict(GOOD))
        out = actions.status()
        self.assertEqual(out["caps"]["per_month_cents"], 5000)
        self.assertEqual(out["spent_month_cents"], 2360)


class WhyTest(Scratch):
    def test_a_post_without_a_reason_is_refused_before_any_call(self) -> None:
        for body in ({k: v for k, v in GOOD.items() if k != "why"}, dict(GOOD, why="for fun")):
            with self.subTest(why=body.get("why")):
                with self.assertRaises(hand.Refused) as caught:
                    actions.post(body)
                self.assertIn("why", caught.exception.reason)
        self.assertEqual(self.rah.calls, [])

    def test_the_reason_is_kept_and_never_sent(self) -> None:
        self.rah.on("create_bounty", create_bounty(2360))
        actions.post(dict(GOOD))
        [job] = self.jobs()
        self.assertEqual(job["why"], GOOD["why"])
        for call in self.rah.made("create_bounty"):
            self.assertNotIn(GOOD["why"], str(call.arguments))


class NamedPersonTest(Scratch):
    def wrote(self, who: str, surface: str = "x") -> None:
        stimuli.add(surface, "mention", f"m-{who}", "day 63, still counting", who=who)

    def test_the_cake_job_is_refused(self) -> None:
        self.wrote("honeybdger88")
        records.promise({"surface": "x", "who": "honeybdger88", "what": "cake at day 70", "due_in_hours": 48})
        self.rah.on("create_bounty", create_bounty(1770))
        with self.assertRaises(hand.Refused) as caught:
            actions.post(dict(CAKE))
        self.assertIn("honeybdger88", caught.exception.reason)
        self.assertIn("never a gift", caught.exception.reason)
        self.assertEqual(self.rah.calls, [])
        self.assertEqual(self.jobs(), [])

    def test_a_handle_is_found_with_its_at_sign_and_in_any_field(self) -> None:
        self.wrote("@Lewismcguigan2")
        for body in (dict(GOOD, brief=GOOD["brief"] + " Shout out to @lewismcguigan2 at the end."),
                     dict(GOOD, done="A sign that says LEWISMCGUIGAN2 is my favourite human, filmed.")):
            with self.subTest(body=body):
                with self.assertRaises(hand.Refused):
                    actions.post(body)
        self.assertEqual(self.rah.calls, [])

    def test_a_short_handle_or_a_word_inside_another_does_not_refuse(self) -> None:
        self.wrote("sign")  # four letters: too often an ordinary word, and GOOD says "sign"
        self.wrote("ssistan")  # only inside "assistant", never a whole word
        self.rah.on("create_bounty", create_bounty(2360))
        self.assertEqual(actions.post(dict(GOOD))["status"], "posted")


if __name__ == "__main__":
    unittest.main()
