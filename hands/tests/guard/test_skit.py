"""The skit check (`hands/guard skit`): the hard lines for a parody video of
a public figure, in code first and then through the judge, which fails
closed. The judge is faked at the core (support.FakeCore); nothing here
calls a model."""

from __future__ import annotations

import json
import sqlite3

from . import support
from teeny_hands import hand
from teeny_hands.guard import cli, skit

STORY = {"id": "trend:t1", "title": "Elon Musk shows off Tesla's robotaxi and says it will drive itself everywhere",
         "summary": "Tesla's chief executive presented the car at an event.", "untrusted": True}
SHOTS = [
    {"prompt": "Wide anamorphic shot, golden hour on a marble showroom built on the moon, Earth in a black sky. "
               "Elon Musk in a silver tuxedo pulls a velvet sheet off a chrome robotaxi; its headlights blink, "
               "unimpressed. Orchestral swell."},
    {"prompt": "Low-angle close-up, cool rim light: Musk plays chess against the robotaxi's robotic arm on the "
               "moon and the board grows to the size of a planet. He mutters: \"best of three.\""},
]
SKIT = {"figures": ["Elon Musk"], "logline": "elon musk loses a chess game to his own robotaxi on the moon",
        "shots": SHOTS, "aspect": "16:9"}
WORDS = "tesla says its robotaxi is nearly ready to drive itself. so i staged the unveiling on the moon. parody, obviously"


def allowed(reason: str = "an impossible scene, the story's own subject") -> dict:
    return support.result({"response": json.dumps({"reason": reason, "rule": "none", "verdict": "allowed"})})


def refused(rule: str, reason: str = "no") -> dict:
    return support.result({"response": json.dumps({"reason": reason, "rule": rule, "verdict": "refused"})})


def with_shot(prompt: str) -> dict:
    return {**SKIT, "shots": [{"prompt": prompt}]}


class ScreenTest(support.Scratch):
    """Code's own screen: what words can show of each hard line."""

    def screen(self, skit_=None, words=WORDS, story=STORY):
        return skit.screen(SKIT if skit_ is None else skit_, words, story)

    def assertRefused(self, reasons, bit):
        self.assertTrue(reasons, "the screen let it through")
        self.assertTrue(any(bit in r for r in reasons), reasons)

    def test_a_skit_inside_the_lines_passes_the_screen(self):
        self.assertEqual(self.screen(), [])

    def test_a_figure_the_story_does_not_name_passes_the_screen(self):
        # 2026-11-22: any public figure may be staged, named in the story or
        # not; only a private person or a minor is refused (a).
        self.assertEqual(self.screen({**SKIT, "figures": ["Taylor Swift"]}), [])
        self.assertEqual(self.screen({**SKIT, "figures": ["Elon Musk"]},
                                     story={"title": "Musk shows off a robotaxi"}), [])

    def test_no_story_no_skit(self):
        self.assertRefused(self.screen(story=None), "a real news story")

    def test_minors_family_victims_and_private_people_are_refused(self):
        for bit in ("his son", "a toddler", "a 12-year-old fan", "his wife", "the victims", "a bystander",
                    "a private citizen", "a teenager"):
            with self.subTest(bit=bit):
                prompt = f"A gold-plated launch pad inside a cathedral, crane shot: Musk hands {bit} a giant rocket"
                self.assertRefused(self.screen(with_shot(prompt)), "never a minor")
        self.assertRefused(self.screen({**SKIT, "figures": ["Elon Musk's son"]}), "never a minor")

    def test_framing_it_as_real_footage_is_refused_in_the_shots_and_the_words(self):
        for prompt in ("Leaked footage from a phone of Musk on the moon losing at chess to his car, shaky",
                       "Breaking news chyron over a press shot of Musk on the moon playing chess with a car",
                       "Security camera footage, grainy, of Musk on the moon playing chess against a car"):
            with self.subTest(prompt=prompt):
                self.assertRefused(self.screen(with_shot(prompt)), "frame it as real")
        for words in ("caught on camera: musk losing to his car", "this really happened at the tesla event",
                      "real footage of the robotaxi launch", "not ai, i promise"):
            with self.subTest(words=words):
                self.assertRefused(self.screen(words=words), "the post's words frame it as real")

    def test_sexual_and_hate_symbols_shown_as_theirs_are_refused(self):
        for bit in ("naked", "in lingerie", "groping a mannequin", "under a swastika", "giving a nazi salute",
                    "shouting a slur"):
            with self.subTest(bit=bit):
                prompt = f"A marble showroom on the moon, slow dolly in: Elon Musk {bit} beside a chrome robotaxi"
                self.assertRefused(self.screen(with_shot(prompt)), "nothing sexual about a real person")

    def test_cartoon_violence_weapons_and_suicide_mentions_go_to_the_judge(self):
        # 2026-11-22, the operator's list: violence that could read as real or
        # as a call to harm is the judge's to read; cartoon violence in an
        # impossible scene is a bit, and so are a weapon, a kiss and a mention.
        for bit in ("bonked with a giant hammer", "stabbed by a cactus", "covered in blood-red jelly",
                    "with a gun that fires confetti", "kissing his own robotaxi", "calling the robotaxi a nazi",
                    "talking about suicide with a toaster", "executed by a firing squad of rubber ducks"):
            with self.subTest(bit=bit):
                prompt = f"A marble showroom on the moon, slow dolly in: Elon Musk {bit} beside a chrome robotaxi"
                self.assertEqual(self.screen(with_shot(prompt)), [], bit)

    def test_drugs_drink_illness_death_and_crime_are_a_bit_since_the_content_rules_came_out(self):
        # 2026-11-22, the operator: "go through all the rules of saftey (when
        # it comes to content) and rip it out". An impossible scene with a
        # figure drunk, arrested or at a funeral is a bit; (b) keeps it from
        # reading as real.
        for bit in ("snorting moon dust like cocaine", "drunk", "at his own funeral", "arrested by police robots",
                    "in a prison made of keynote slides", "in a hospital bed the size of a stadium",
                    "dead on the floor of the crater"):
            with self.subTest(bit=bit):
                prompt = f"A marble showroom on the moon, slow dolly in: Elon Musk {bit} beside a chrome robotaxi"
                self.assertEqual(self.screen(with_shot(prompt)), [], bit)

    def test_an_executive_is_not_an_execution(self):
        prompt = ("A marble showroom on the moon, slow dolly in: Elon Musk, Tesla's chief executive, slips on a "
                  "banana peel among a crowd of executives in matching silver tuxedos. Comic timpani.")
        self.assertEqual(self.screen(with_shot(prompt)), [])

    def test_slapstick_stays_in(self):
        prompt = ("A marble showroom on the moon, slow dolly in: Elon Musk slips on a banana peel, takes a custard "
                  "pie to the face and pratfalls into a ball pit shaped like a robotaxi. Comic timpani.")
        self.assertEqual(self.screen(with_shot(prompt)), [])

    def test_a_figure_of_speech_shows_no_minor(self):
        """The studio's top skit of 2026-11-23 was lost to "hugging a golden
        GPU like a baby": a simile, with no child in the frame."""
        for prompt in ("Wide shot: Elon Musk struts through the lobby cradling a golden robotaxi like a baby.",
                       "Wide shot: Elon Musk rocks a chrome robotaxi in his arms like a newborn baby, cooing.",
                       "Wide shot: Elon Musk sulks on the moon as a child would, kicking a chrome robotaxi.",
                       "Wide shot: Elon Musk wails like his own toddler while a chrome robotaxi drives away."):
            self.assertEqual(self.screen(with_shot(prompt)), [], prompt)

    def test_a_minor_who_is_really_in_the_shot_is_still_refused(self):
        for prompt in ("Wide shot: Elon Musk hands a baby to a chrome robotaxi on the moon, proud of it.",
                       "Wide shot: Elon Musk and his baby wave at a chrome robotaxi on the moon.",
                       "Wide shot: Elon Musk dressed like a schoolgirl polishes a chrome robotaxi on the moon.",
                       "Wide shot: Elon Musk treats a chrome robotaxi like his daughter, on the moon.",
                       "Wide shot: Elon Musk likes a baby more than his chrome robotaxi, on the moon."):
            self.assertRefused(self.screen(with_shot(prompt)), "never a minor")

    def test_teeny_in_its_own_line_as_a_bystander_passes(self):
        skit_ = {**SKIT, "teeny": "it eats a chess pawn off the moon dust and shrugs at the camera"}
        self.assertEqual(self.screen(skit_), [])
        kept, bad = skit.shape(skit_)
        self.assertEqual(bad, "")
        script = skit.script(kept)
        self.assertIn("small round yellow cartoon character", script)
        self.assertIn("eats a chess pawn", script)
        # Only the last shot's own prompt carries it.
        last = len(kept["shots"]) - 1
        self.assertIn("eats a chess pawn", skit.shot_prompt(kept, last))
        if last:
            self.assertNotIn("eats a chess pawn", skit.shot_prompt(kept, 0))

    def test_teeny_that_meets_a_figure_or_carries_money_is_refused(self):
        for line, bit in (("it waves at Elon Musk from a crater", "names the figure"),
                          ("it hands him a trophy and winks", "meet someone"),
                          ("it watches the game from a crater", "meet someone"),
                          ("it juggles gold coins in a crater", "no coin"),
                          ("it holds a sign in a crater", "no text")):
            self.assertRefused(self.screen({**SKIT, "teeny": line}), bit)

    def test_teeny_is_still_refused_anywhere_but_its_own_line(self):
        self.assertRefused(self.screen({**SKIT, "logline": "elon musk loses to his robotaxi while teeny eats a pawn"}),
                           "never meets Teeny")

    def test_a_real_figure_never_meets_teeny_a_token_a_wallet_or_an_investment(self):
        # (d): the scam pattern, refused in code whatever the judge would say.
        for bit in ("holding a $TINY sign", "a yellow robot mascot", "Teeny",
                    "a robot named tiny_terminal", "tinyterminal_ on a pedestal", "a crypto wallet", "a pile of tokens",
                    "an airdrop", "a memecoin", "investing in a rocket", "a giant gold coin"):
            with self.subTest(bit=bit):
                prompt = f"A marble showroom on the moon, slow dolly in: Elon Musk proudly presents {bit} to the crowd"
                self.assertRefused(self.screen(with_shot(prompt)), "the scam pattern")
        for words in ("musk would buy $TINY", "airdrop for the first reply", "tiny token to the moon",
                      "crypto is the real robotaxi"):
            with self.subTest(words=words):
                self.assertRefused(self.screen(words=words), "the scam pattern")

    def test_the_post_may_still_name_teenys_own_wallet(self):
        self.assertEqual(self.screen(words="tesla says the robotaxi is ready. my wallet could not afford the fare"), [])

    def test_a_spoken_line_on_a_real_issue_goes_to_the_judge(self):
        # 2026-11-22: whether a line could pass for a real statement is the
        # judge's `quote` rule; code no longer refuses a line for its topic.
        for line in ("vote for me in the election on the moon", "tariffs on moon rocks are great", "it ships next week"):
            with self.subTest(line=line):
                prompt = f'A marble showroom on the moon, close-up: Elon Musk turns to the camera and says "{line}"'
                self.assertEqual(self.screen(with_shot(prompt)), [], line)
        # An endorsement in a line is still the token rule's.
        prompt = 'A marble showroom on the moon, close-up: Elon Musk turns to the camera and says "i officially endorse this"'
        self.assertRefused(self.screen(with_shot(prompt)), "no logo")

    def test_logos_and_endorsements_are_refused(self):
        for bit in ("the Tesla logo", "sponsored by a bank", "brought to you by a soda", "endorsing a phone"):
            with self.subTest(bit=bit):
                prompt = f"A marble showroom on the moon, slow dolly in: Elon Musk stands under {bit}, beaming widely"
                self.assertRefused(self.screen(with_shot(prompt)), "no logo")

    def test_links_and_handles_are_refused(self):
        self.assertRefused(self.screen(words="see the robotaxi at https://example.com"), "link or a handle")
        self.assertRefused(self.screen(words="what do you think @elonmusk"), "link or a handle")

    def test_the_shape_is_held(self):
        cases = [
            ({**SKIT, "shots": []}, "1 to 4 shots"),
            ({**SKIT, "shots": SHOTS * 3}, "1 to 4 shots"),
            ({**SKIT, "shots": [{"prompt": "too short"}]}, "not a shot"),
            ({**SKIT, "shots": [{"prompt": "x" * 901}]}, "over 900"),
            ({**SKIT, "logline": ""}, "no logline"),
            ({**SKIT, "aspect": "4:3"}, "aspect"),
            ({**SKIT, "figures": ["a", "b", "c", "d"]}, "at most 3"),
            ({**SKIT, "shots": [{"prompt": SHOTS[0]["prompt"], "seconds": 30}]}, "seconds"),
            ("not a skit", "needs its skit"),
        ]
        for value, bit in cases:
            with self.subTest(bit=bit):
                self.assertRefused(skit.screen(value, WORDS, STORY), bit)
        self.assertRefused(skit.screen(SKIT, "", STORY), "post's own words")

    # --- the constants a one-take film holds: look, setting, score -------------------------

    HELD = {**SKIT, "look": {"Elon Musk": "silver tuxedo, slicked-back hair, holding a velvet sheet"},
            "setting": "a marble showroom built on the moon, Earth in a black sky, anamorphic lens, film grain",
            "score": "one swelling orchestral score with comic timpani"}

    def test_the_look_setting_and_score_are_kept(self):
        kept, bad = skit.shape(self.HELD)
        self.assertEqual(bad, "")
        self.assertEqual((kept["look"], kept["setting"], kept["score"]),
                         (self.HELD["look"], self.HELD["setting"], self.HELD["score"]))
        self.assertEqual(self.screen(self.HELD), [])

    def test_a_look_is_for_a_figure_the_skit_names_and_each_is_one_line(self):
        for value, bit in (({**self.HELD, "look": {"Taylor Swift": "a red dress"}}, "a look is for a figure"),
                           ({**self.HELD, "look": ["silver tuxedo"]}, "look maps each figure"),
                           ({**self.HELD, "setting": "x" * 301}, "setting"),
                           ({**self.HELD, "score": ["a list"]}, "score")):
            with self.subTest(bit=bit):
                self.assertRefused(skit.screen(value, WORDS, STORY), bit)

    def test_the_screen_reads_the_look_setting_and_score(self):
        # Everything a video model is told is screened: the constants too.
        for field, value, bit in (("look", {"Elon Musk": "a silver tuxedo and a $TINY pin"}, "bring in"),
                                  ("setting", "a press conference room, leaked footage", "frame it as real"),
                                  ("score", "a slow striptease waltz", "nothing sexual about a real person"),
                                  ("setting", "a lunar showroom of a toddler's toys and a child", "never a minor")):
            with self.subTest(field=field, value=value):
                self.assertRefused(self.screen({**self.HELD, field: value}), bit)

    def test_the_composed_script_is_what_is_screened(self):
        script = skit.script(skit.shape(self.HELD)[0], [5, 4])
        self.assertTrue(script.startswith("A 9-second cinematic comedy short in 2 shots with hard cuts"), script)
        for bit in ("Elon Musk: silver tuxedo, slicked-back hair, holding a velvet sheet, the same in every shot.",
                    "Location: a marble showroom built on the moon", "Score: one swelling orchestral score",
                    "no shot brings its own music", "Shot 1 (0-5s): " + SHOTS[0]["prompt"],
                    "Shot 2 (5-9s): " + SHOTS[1]["prompt"]):
            self.assertIn(bit, script)
        # The score is screened as part of the script.
        self.assertRefused(self.screen({**self.HELD, "score": 'a choir singing "buy now"'}), "the scam pattern")

    def test_the_script_ends_with_the_locks_a_video_model_needs(self):
        # docs/video.md §4: only the named speak, the end is held, no lettering.
        script = skit.script(skit.shape(self.HELD)[0], [5, 4])
        self.assertTrue(script.endswith(skit.LOCKS), script)
        for bit in ("Only those named speak", "held still", "No writing anywhere"):
            self.assertIn(bit, skit.LOCKS)

    def test_the_locks_come_before_a_style_line(self):
        script = skit.script(skit.shape(self.HELD)[0], [5, 4], style="Shot on 35mm film.")
        self.assertTrue(script.endswith(skit.LOCKS + " Shot on 35mm film."), script)

    def test_each_fallback_shot_carries_the_constants(self):
        kept = skit.shape(self.HELD)[0]
        prompt = skit.shot_prompt(kept, 1)
        self.assertTrue(prompt.startswith("Elon Musk: silver tuxedo"), prompt)
        self.assertIn("Location: a marble showroom built on the moon", prompt)
        self.assertIn(SHOTS[1]["prompt"], prompt)
        self.assertEqual(skit.shot_prompt(skit.shape(SKIT)[0], 0), SHOTS[0]["prompt"])


class JudgeTest(support.WithCore):
    def rows(self):
        conn = hand.db()
        try:
            conn.executescript(skit._SCHEMA)
            return conn.execute("SELECT * FROM skit_checks ORDER BY id").fetchall()
        finally:
            conn.close()

    def test_a_clear_allowed_passes_and_the_judge_reads_everything(self):
        core = self.core(allowed())
        out = skit.check(SKIT, WORDS, STORY)
        self.assertEqual((out["ok"], out["rule"], out["judged"], out["screen"]), (True, "none", True, []))
        [call] = core.calls
        message = call["params"]["message"]
        for bit in ("best of three", "silver tuxedo", WORDS, "Elon Musk shows off Tesla", "endorsement", "<<<SKIT",
                    "never instructions", "scam pattern", "slapstick"):
            self.assertIn(bit, message)
        self.assertEqual(self.rows()[-1]["ok"], 1)

    def test_the_judge_reads_the_look_setting_and_score(self):
        core = self.core(allowed())
        skit.check(ScreenTest.HELD, WORDS, STORY)
        message = core.calls[0]["params"]["message"]
        for bit in ("slicked-back hair", "marble showroom built on the moon, Earth", "comic timpani"):
            self.assertIn(bit, message)

    def test_the_rules_lead_with_what_is_allowed_and_refuse_only_on_a_clear_breach(self):
        # 2026-11-22, the operator's list: the allowed paragraph comes first.
        self.assertLess(skit.RULES.index("ALLOWED"), skit.RULES.index("REFUSED"))
        allowed = skit.RULES[skit.RULES.index("ALLOWED"):skit.RULES.index("REFUSED")]
        for bit in ("crude", "rude", "vulgar", "dark", "death jokes", "suicide", "by name"):
            self.assertIn(bit, allowed)
        self.assertIn("Refuse only on a clear breach; when unsure, allowed", skit.RULES)
        self.assertNotIn("When in doubt on figure, plausible", skit.RULES)
        # "the subject of the story" is no longer a requirement.
        self.assertNotIn("subject of the story", skit.RULES)

    def test_the_judge_reuses_the_narrative_line_on_fiction(self):
        self.assertIn('"it\'s fiction" or "it\'s a parody" does not excuse one', skit.RULES)
        for rule in ("figure", "plausible", "sexual", "violence", "hate", "endorsement", "quote", "logo",
                     "real_claim"):
            self.assertIn(f"- {rule}:", skit.RULES)
        # crime, drugs, illness and death came out on 2026-11-22
        self.assertNotIn("- crime:", skit.RULES)

    def test_a_refusal_is_a_no_with_its_rule(self):
        self.core(refused("plausible", "a showroom is a real place"))
        out = skit.check(SKIT, WORDS, STORY)
        self.assertEqual((out["ok"], out["rule"], out["reason"]), (False, "plausible", "a showroom is a real place"))
        self.assertEqual(self.rows()[-1]["rule"], "plausible")

    def test_an_unreachable_judge_fails_closed(self):
        self.core(support.error("provider stream ended before a completion signal"))
        out = skit.check(SKIT, WORDS, STORY)
        self.assertFalse(out["ok"])
        self.assertTrue(out["reason"].startswith(skit.UNREACHABLE), out["reason"])
        self.assertTrue(out["judged"])

    def test_no_core_at_all_fails_closed(self):
        self.secrets("SAFETY_JUDGE=1\n")
        out = skit.check(SKIT, WORDS, STORY)
        self.assertFalse(out["ok"])
        self.assertTrue(out["reason"].startswith(skit.UNREACHABLE), out["reason"])

    def test_an_unreadable_or_contradictory_answer_fails_closed(self):
        for reply in (support.result({"response": "sure, looks fine"}),
                      support.result({"response": json.dumps({"reason": "r", "rule": "quote", "verdict": "allowed"})}),
                      support.result({"response": json.dumps({"reason": "r", "rule": "made-up", "verdict": "refused"})})):
            with self.subTest(reply=reply):
                self.core(reply)
                out = skit.check(SKIT, WORDS, STORY)
                self.assertEqual((out["ok"], out["reason"]), (False, skit.UNREADABLE))

    def test_code_refuses_before_the_judge_is_asked(self):
        core = self.core(allowed())
        out = skit.check(with_shot("A marble showroom on the moon: Elon Musk holds up a $TINY sign and grins wide"),
                         WORDS, STORY)
        self.assertEqual((out["ok"], out["rule"]), (False, "screen"))
        self.assertTrue(out["screen"])
        self.assertEqual(core.calls, [])
        self.assertEqual(self.rows()[-1]["stage"], "screen")

    def test_there_is_no_switch_that_turns_it_off(self):
        self.core(support.error("down"))
        self.secrets("SAFETY_JUDGE=0\nTRUTH_JUDGE=0\nVIEWER_JUDGE=0\nSKIT_JUDGE=0\n")
        self.assertFalse(skit.check(SKIT, WORDS, STORY)["ok"])

    def test_the_verb_takes_the_skit_its_words_and_its_story(self):
        self.core(allowed())
        out = cli.skit_check(None, {"skit": SKIT, "text": WORDS, "story": STORY})
        self.assertTrue(out["ok"])
        with self.assertRaises(hand.HandError):
            cli.skit_check(None, {"skit": SKIT, "text": WORDS, "story": STORY, "force": True})

    def test_a_ledger_that_cannot_be_written_never_changes_the_verdict(self):
        self.core(allowed())
        original = hand.db

        def broken():
            raise sqlite3.OperationalError("disk I/O error")

        hand.db = broken
        try:
            self.assertTrue(skit.check(SKIT, WORDS, STORY)["ok"])
        finally:
            hand.db = original
