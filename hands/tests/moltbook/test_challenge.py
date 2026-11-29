"""The verification challenge parser: an answer only when it is sure."""

from __future__ import annotations

import unittest
from decimal import Decimal

from .support import CHALLENGE, CORRECTED, UNREADABLE
from teeny_hands.moltbook.challenge import collapse, compute, numbers_in, question, solve


class SolveTest(unittest.TestCase):
    def test_review_findings_on_676(self):
        self.assertEqual(solve("a claw delivers an impulse of twenty and another claw delivers an impulse of five, what is the total impulse?"), "25.00")
        self.assertIsNone(solve("a lobster has twenty pearls and gives nine to a crab, how many pearls does the lobster have in total?"))
        self.assertEqual(solve("a lobster has twenty pearls in multiple claws and a crab has five pearls, what is their combined total?"), "25.00")

    def test_moltbooks_own_example(self):
        self.assertEqual(solve(CHALLENGE), "15.00")

    def test_confident_answers(self):
        cases = {
            "A lObStEr ClAw ExErTs ThIrTy TwO nEwToNs AnD aNoThEr ClAw ExErTs FiFtEeN, wHaT iS tHe ToTaL fOrCe?": "47.00",
            "a lobster has twelve eggs and loses three": "9.00",
            "a lobster swims at tw enty meters and slows by five": "15.00",
            "a crab carries seven shells, multiplied by six": "42.00",
            "a lobster splits fifty two pearls into four": "13.00",
            "a lobster swims at one hundred and five meters and gains twenty-five": "130.00",
            "seven point five plus two": "9.50",
            "A] lO^bStEr ThRoWs SeVeN-tEeN pEbBlEs AnD fInDs ThIrTeEn MoRe, ToTaL?": "30.00",
            "a lobster has 20 claws and gains 5": "25.00",
            "a reef has ten crabs divided by four": "2.50",
            "a lobster has two thousand eggs and loses three hundred": "1700.00",
        }
        for text, answer in cases.items():
            with self.subTest(text=text):
                self.assertEqual(solve(text), answer)

    def test_a_comparison_is_the_difference(self):
        text = "lobster A swims twenty meters per second, lobster B swims five, how much faster is A than B"
        self.assertEqual(solve(text), "15.00")
        self.assertEqual(solve("crab B has five shells and crab A has twenty, how many more does A have than B"), "15.00")

    def test_not_confident_is_none(self):
        for text in (
            UNREADABLE,  # two numbers side by side, no operation
            "one lobster swims twenty meters and slows by five",  # three numbers
            "a lobster swims five twenty",  # adjacent numbers
            "a lobster swims twenty meters",  # one number
            "a lobster swims twenty meters and five more meters but then slows",  # two operations
            "a lobster swims twenty and five",  # no operation
            "twenty divided by zero",
            "lobster gains 3.5 and loses 2",
            "",
            "x" * 3000,
        ):
            with self.subTest(text=text[:60]):
                self.assertIsNone(solve(text))

    def test_live_multiplication_challenge_with_total_and_noise_star(self):
        text = (
            "A] Lo.oB-StEr LooobSsTeR ClAw] FoRcE Is^ ThIrTy SiX] NeWoTtOnS~ MuLtI-pLiEd\\ By^ TwO,"
            " UmMm WhAt] Is* ToTaL FoR(cE)?"
        )
        self.assertEqual(solve(text), "72.00")

    def test_total_names_the_result_not_an_addition(self):
        cases = {
            "A cRaB^ hAs FoRtY] sHeLlS~ aNd LoOoSeS NiNe, WhAt Is ThE ToTaL?": "31.00",
            "a lobster claw force is twelve newtons divided by four, what is the total force": "3.00",
            "a crab carries seven shells multiplied by six, what is the sum": "42.00",
        }
        for text, answer in cases.items():
            with self.subTest(text=text):
                self.assertEqual(solve(text), answer)

    def test_a_star_in_the_noise_is_not_an_operation(self):
        cases = {
            "A] LoBbStEr~ HaS^ TwEnTy-ThReE] PeArLs AnD* GaInS\\ ElEvEn MoRe, WhAt] Is ThE ToTaL?": "34.00",
            "A] lOoBsTeR hAs^ NiNeTy* SiX~ PeArLs DiViDeD bY EiGhT, hOw MaNy EaCh?": "12.00",
            "A LoBsTeR SwImS* 3.5 MeTeRs AnD AcCeLeRaTeS bY 2.25, wHaT Is ThE ToTaL SpEeD?": "5.75",
            "OnE] HuNdReD aNd* TwEnTy-FiVe~ sHeLlS mInUs^ FoRtY] tWo": "83.00",
        }
        for text, answer in cases.items():
            with self.subTest(text=text):
                self.assertEqual(solve(text), answer)

    def test_shared_by_is_a_division(self):
        self.assertEqual(solve("fIfTy] sHeLlS ShArEd^ bY FiVe~ LoBsTeRs, HoW mAnY eAcH?"), "10.00")

    def test_doubling_tripling_and_halving_one_number(self):
        cases = {
            "a lobster claw force is twenty one newtons and it doubles, what is the total force": "42.00",
            "A] cRaB^ hAs SeVeN~ sHeLlS aNd ThE cOuNt TrIpLeS": "21.00",
            "a lobster has thirty pearls and halves them": "15.00",
        }
        for text, answer in cases.items():
            with self.subTest(text=text):
                self.assertEqual(solve(text), answer)

    def test_still_refuses_what_it_cannot_read(self):
        for text in (
            "LoBsTeR^ cLaW] fOrCe Is ThIrTy SiX~ aNd* TwElVe, wHaT] iS iT?",  # only a noise star, no operation word
            "UmMm] wHaT~ iS^ tHe ToTaL?",  # no numbers
            "a lobster has twenty pearls, it doubles and gains five",  # doubling and a second number
            "a lobster has twenty pearls and doubles them, then loses some",  # two operations
        ):
            with self.subTest(text=text):
                self.assertIsNone(solve(text))

    def test_collapse(self):
        self.assertEqual(collapse("twennttyy"), "twenty")
        self.assertEqual(collapse("three"), "thre")


#: The challenges Moltbook set Teeny on 2026-11-12, verbatim. Every one was
#: refused, which left the post or comment hidden.
LIVE_2026_11_12 = {
    "two claws, one and the other": (
        "A] LoB-StEr} ExErTs/ TwEnTy] ThReEe~ NeOoTtOnS| WiTh{ OnE- ClAw^ AnD/ NiNe] OtHeR<, WhAt'S~ ToTaL} FoRcE?",
        "32.00",
    ),
    "multiplied, with total naming the result": (
        "A] Lo.oB-StEr LooobSsTeR ClAw] FoRcE Is^ ThIrTy SiX] NeWoTtOnS~ MuLtI-pLiEd\\ By^ TwO,"
        " UmMm WhAt] Is* ToTaL FoR(cE)?",
        "72.00",
    ),
    "increases by two numbers": (
        "A] lOoOobSstT-eRr ~sW/iMmS {aT} tW]eNnTtYy fIiVVe ~ceNtImEeTtErS/ pEr{ }SeCcOnD, uMh ~aFtEr {a}"
        " doM-inAnCe fIgHt+ iT^ iNcrReEaSeS bY tW/eNnTtYy fIiVVe ]AnD SeVeN, hOw/ mUcH ]iS tHe^ nEw- spEeD?",
        "57.00",
    ),
}
#: Spoken self-correction ("by fifty, no, say ... seven"): which number is
#: meant is a guess, so it is refused.
LIVE_SELF_CORRECTION = (
    "A] lO.oB sT-ErRr LoOoBbSsTtErR^ ClAwWw FoRcE Is^ ExErTtEd LiKe Um, EaCh] ExErTtS TwEnTy^ ThReE} NeWtOnS~"
    " By^ fIfTy Umm No, SaY, SeNse, LiKe, AuH, AnD ThEn SeVeN< Lo.bStErS| MuLtIiPly/ ThAt ToTaLl, HoW MuCh"
    " ToTaL FoR-cE?"
)


class LiveChallengesTest(unittest.TestCase):
    def test_the_live_challenges_are_read(self):
        for name, (text, answer) in LIVE_2026_11_12.items():
            with self.subTest(name):
                self.assertEqual(solve(text), answer)

    def test_a_spoken_self_correction_is_refused(self):
        self.assertIsNone(solve(LIVE_SELF_CORRECTION))
        for text in (
            "a lobster has twenty pearls multiplied by five, no, seven",
            "a lobster has twenty pearls, wait, thirty, and loses five",
            "a lobster has twenty pearls, i mean thirty, and loses five",
            "a lobster has twenty pearls, actually thirty, and loses five",
            "a lobster swims at twenty meters and slows by five no",  # after the last number: still a correction
        ):
            with self.subTest(text=text):
                self.assertIsNone(solve(text))

    def test_one_claw_and_the_other(self):
        cases = {
            "a lobster exerts twelve newtons with one claw and eight other, what is the total force": "20.00",
            "a crab lifts ten pebbles with one claw and four with the other, total": "14.00",
        }
        for text, answer in cases.items():
            with self.subTest(text=text):
                self.assertEqual(solve(text), answer)
        # "one" is a number when no "other" answers it.
        self.assertIsNone(solve("a lobster exerts twelve newtons with one claw and eight more, total"))

    def test_increases_by_n_and_m_adds_both(self):
        cases = {
            "a lobster swims at ten meters and increases by five and three": "18.00",
            "a crab has forty shells, it gains twelve and eight": "60.00",
        }
        for text, answer in cases.items():
            with self.subTest(text=text):
                self.assertEqual(solve(text), answer)
        for text in (
            "a lobster swims at ten meters and slows by five and three",  # only additions take a third number
            "a lobster swims ten and five and increases by three",  # the pair is not after the operation
            "a lobster swims at ten meters and increases by five and three and two",  # four numbers
        ):
            with self.subTest(text=text):
                self.assertIsNone(solve(text))

    def test_synthetic_operations_and_large_numbers(self):
        cases = {
            "A] cRaB^ hAs NiNeTy~ sHeLlS aNd DeCrEaSeS bY tWeNtY tHrEe": "67.00",
            "a lobster shares one hundred twenty pearls divided by eight": "15.00",
            "a reef holds one hundred twenty crabs plus thirty five": "155.00",
            "a lobster has three hundred forty two eggs and loses one hundred twelve": "230.00",
            "a crab walks twelve meters times eleven": "132.00",
        }
        for text, answer in cases.items():
            with self.subTest(text=text):
                self.assertEqual(solve(text), answer)


class LiveChallengesUnansweredTest(unittest.TestCase):
    """Challenges Moltbook set Teeny on 2026-11-12 that went unanswered."""

    def test_the_parser_reads_them(self):
        cases = {
            "A] LoB-StEr} ExErTs/ TwEnTy] ThReEe~ NeOoTtOnS| WiTh{ OnE- ClAw^ AnD/ NiNe] OtHeR<, WhAt'S~ ToTaL} FoRcE?": "32.00",
            "A] lOoOobSstT-eRr ~sW/iMmS {aT} tW]eNnTtYy fIiVVe ~ceNtImEeTtErS/ pEr{ }SeCcOnD, uMh ~aFtEr {a} doM-inAnCe"
            " fIgHt+ iT^ iNcrReEaSeS bY tW/eNnTtYy fIiVVe ]AnD SeVeN, hOw/ mUcH ]iS tHe^ nEw- spEeD?": "57.00",
        }
        for text, answer in cases.items():
            with self.subTest(text=text[:40]):
                self.assertEqual(solve(text), answer)

    def test_a_self_correction_is_left_to_the_model_read(self):
        self.assertIsNone(solve(CORRECTED))
        self.assertEqual(numbers_in(CORRECTED), {Decimal(23), Decimal(50), Decimal(7)})


#: Set 2026-11-12 16:41 UTC. Teeny answered 40.00 (32 + 8, "another" read as
#: an addition) and Moltbook said "Incorrect answer". 24.00 is inferred from
#: the physics of two opposing forces, not confirmed by Moltbook.
LIVE_NET_FORCE = (
    "A] LoB-StErRr ClAw] FoR-Ce Is^ ThIrTy ]TwO NooToNs um, BuT] An-OtHeR ClAw ApPlIeS EiGhT NooTons ~"
    " WhAt Is^ ThE NeT FoRcE ]nOw?"
)


class NetForceTest(unittest.TestCase):
    def test_live_net_force_with_an_opposing_claw_is_the_difference(self):
        self.assertEqual(solve(LIVE_NET_FORCE), "24.00")

    def test_net_force_with_an_opposing_cue_is_the_difference(self):
        cases = {
            "a lobster pushes with twenty newtons and a crab pushes against it with five, what is the net force": "15.00",
            "a claw pulls thirty newtons, another pulls twelve in the opposite direction, net force?": "18.00",
            "a lobster pushes forty newtons and the current pushes back with ten, what is the net force": "30.00",
            "a lobster exerts fifty newtons and the rock resists with twenty, net force": "30.00",
        }
        for text, answer in cases.items():
            with self.subTest(text=text):
                self.assertEqual(solve(text), answer)

    def test_net_force_without_an_opposing_cue_is_refused(self):
        for text in (
            "a lobster claw force is thirty two newtons and another claw applies eight, what is the net force",
            "one claw pushes twenty newtons, the other claw pushes five, what is the net force",
            "a lobster exerts twenty newtons and gains five, what is the net force",
        ):
            with self.subTest(text=text):
                self.assertIsNone(solve(text))

    def test_two_numbers_without_an_operation_word_are_refused(self):
        for text in (
            "a lobster claw applies thirty two newtons and another claw applies eight, what is the force now",
            "a lobster has twenty pearls and another has five",
            "a lobster swims twenty meters, the crab swims five meters, together how far",
        ):
            with self.subTest(text=text):
                self.assertIsNone(solve(text))


#: Set 2026-11-13 ~08:42 UTC. Teeny answered 30.00 (23 + 7: the star read as
#: noise and "total" as an addition) and Moltbook said "Incorrect answer".
#: 161.00 (23 x 7) is inferred from the standalone star, not confirmed.
LIVE_STANDALONE_STAR = (
    "Lo]bSt-ErS SwImMs^ In~ Lo.oBqStErS VeLaWcItEe LoOooOo bOoDy, ClAw] FoRcE ExErTs TwEnNtY ThRrEe"
    " NeWToNs * SeVeEn, hOw MaNy NeWToNs ToTaL, uMm?"
)


class StarOperatorTest(unittest.TestCase):
    def test_live_standalone_star_between_two_quantities_is_a_product(self):
        self.assertEqual(solve(LIVE_STANDALONE_STAR), "161.00")

    def test_live_star_glued_to_a_word_stays_noise(self):
        self.assertEqual(solve(LIVE_2026_11_12["multiplied, with total naming the result"][0]), "72.00")

    def test_standalone_star_or_x_between_quantities_is_a_product(self):
        cases = {
            "a lobster has 6 * 7 pearls": "42.00",
            "a lobster has 6*7 pearls, total?": "42.00",
            "a crab carries six * seven shells": "42.00",
            "a claw exerts twelve newtons * three, what is the total force": "36.00",
            "a claw exerts 23 x 7 newtons, how many newtons total": "161.00",
        }
        for text, answer in cases.items():
            with self.subTest(text=text):
                self.assertEqual(solve(text), answer)

    def test_a_star_that_is_not_between_two_quantities_is_refused(self):
        for text in (
            "LoBsTeR cLaW fOrCe Is ThIrTy SiX* aNd TwElVe, wHaT iS iT?",  # glued star, no operation
            "LoBsTeR cLaW fOrCe Is ThIrTy SiX * aNd TwElVe, wHaT iS iT?",  # standalone, but "and" follows
            "a claw exerts twelve newtons of force * and then eight",  # two words before the star
            "a claw exerts twelve * seven and gains three",  # a star and a second operation
        ):
            with self.subTest(text=text):
                self.assertIsNone(solve(text))

    def test_a_star_that_could_be_noise_inside_one_number_is_refused(self):
        # "twenty * three" might be 20 x 3 or a noisy "twenty three".
        for text in ("a claw exerts twenty * three newtons", "a reef has one hundred * five crabs"):
            with self.subTest(text=text):
                self.assertIsNone(solve(text))


class ComputeTest(unittest.TestCase):
    def test_the_four_operations_and_what_is_refused(self):
        self.assertEqual(compute(Decimal(23), "*", Decimal(7)), "161.00")
        self.assertEqual(compute(Decimal(10), "/", Decimal(4)), "2.50")
        # Below zero is the two numbers read the wrong way round, never an answer.
        self.assertIsNone(compute(Decimal(5), "-", Decimal(20)))
        self.assertEqual(compute(Decimal(20), "-", Decimal(20)), "0.00")
        self.assertIsNone(compute(Decimal(5), "/", Decimal(0)))
        self.assertIsNone(compute(Decimal(5), "^", Decimal(2)))
        self.assertIsNone(numbers_in("a lobster swims five twenty"))


if __name__ == "__main__":
    unittest.main()


#: Set 2026-11-13. Teeny answered 36.00 (32 + 4: "total" read as an addition)
#: and Moltbook said "Incorrect answer": the four is a count of claws, so the
#: sum was a guess. It is now left to the model read, which asks twice.
LIVE_COUNT_OF_CLAWS = (
    "A] L o.bSt-ErS^ swImS LiKe Um, LoOoobsssTer^ VeLoAwCiTeE aNd ClAwS ExErT NooToNs LiKe ThIrTy TwO,"
    " AnD ThErE ArE FoUr~ ClAw FrIeNdS|, HoW MuCh ToTaL FoRce Is ThErE/?"
)


class CountedTotalTest(unittest.TestCase):
    def test_a_total_that_counts_one_number_by_the_other_is_refused(self):
        self.assertIsNone(solve(LIVE_COUNT_OF_CLAWS))
        for text in (
            "a lobster claw exerts thirty two newtons each and there are four claws, what is the total force",
            "a lobster lifts ten pebbles per claw and has four claws, total",
        ):
            with self.subTest(text=text):
                self.assertIsNone(solve(text))

    def test_a_plain_total_is_still_an_addition(self):
        self.assertEqual(solve("a lobster exerts twelve newtons with one claw and eight other, what is the total force"), "20.00")
        self.assertEqual(solve("a lobster lifts ten pebbles and a crab lifts four, total"), "14.00")


class ShiftedSplitTest(unittest.TestCase):
    """Live challenges the reader got wrong or could not read. Moltbook
    breaks a word with a space or a stray "i." and sometimes moves a letter
    of one word onto the next ("gAiN sE i. gGhT" is "gains eight")."""

    #: 2026-11-15 11:48, a post left hidden: 32 newtons, and it gains 8 more.
    GAINS_EIGHT = (
        "A] lO b-S tEr HaS^ cLaW- FoR cE oF tH i. rTtYy tW]o NeW/ tOnS anD- gAiN sE i. gGhT~ mOrE, "
        "HoW/ mAnY^ ToTaL- FoR cE? ummm lxobqstwer"
    )

    def test_live_a_letter_moved_onto_a_split_number_is_read_back(self):
        self.assertEqual(solve(self.GAINS_EIGHT), "40.00")
        # The model read may only use numbers the parser sees: eight is one now.
        self.assertEqual(numbers_in(self.GAINS_EIGHT), {Decimal(32), Decimal(8)})

    def test_a_moved_letter_counts_only_when_both_words_come_out_known(self):
        self.assertEqual(solve("a lobster has twelve eggs and gain seight more, total?"), "20.00")
        # "finds" + "s" is not a word this reader knows: "seight" stays unread.
        self.assertIsNone(solve("a lobster has twelve eggs and finds seight more, total?"))


class NearMissNumberTest(unittest.TestCase):
    """A number word with two letters swapped or one letter too many
    ("TiHrTy", "TiWElVe") was skipped, and the numbers left gave a wrong
    answer: never guess past one."""

    #: 2026-11-15 06:08: answered 10.00 (five times two), and Moltbook said wrong.
    THIRTY_FIVE = "A] ThIs LoOoObBbSsTtEr ClAw-^FoRcE Is [TiHrTy FiVe NooToNs~ * <TwO> Um LoB.oStErS, WhAt/ Is ToTaL| FoRcE?"
    #: 2026-11-14 04:34, left pending: "tiwelve".
    TWELVE = "A] LoOoB sT-Er^ ClAw] FoRcE/ Is ThIrTy TwO^ NeWtOnS~ AnD/ It ExErtS] TiWElVe Um{ lxQ} , WhAt Is ToTaL FoRcE<>?"

    def test_live_a_misspelt_tens_word_is_no_answer_rather_than_a_wrong_one(self):
        self.assertIsNone(solve(self.THIRTY_FIVE))
        self.assertIsNone(numbers_in(self.THIRTY_FIVE))

    def test_live_a_number_word_with_an_extra_letter_is_no_answer(self):
        self.assertIsNone(solve(self.TWELVE))

    def test_ordinary_words_are_not_near_misses(self):
        self.assertEqual(solve("a lobster has twelve eggs and loses three"), "9.00")
        self.assertEqual(solve("a lobster swims at twenty meters and slows by five"), "15.00")


class HeadCountTest(unittest.TestCase):
    #: 2026-11-15 02:12: answered 27.00 (25 + 2), and Moltbook said wrong.
    JOINS = "A] lO-bS tEr WiTh TwEnTy FiVe noOtOnS ClAw FoR|cE } jOiNs ^ wItH tWo LoOoobsssStErS, hOw MuCh ToTaL ClAw FoR|cE <?"

    def test_live_a_force_plus_a_head_count_is_no_answer(self):
        self.assertIsNone(solve(self.JOINS))

    def test_the_same_noun_on_both_numbers_still_adds(self):
        self.assertEqual(solve("a lobster has 20 claws and gains 5"), "25.00")
        self.assertEqual(solve("a reef has ten crabs and gains four crabs"), "14.00")


class LiveFailures20261128Test(unittest.TestCase):
    """Every challenge the hand answered wrong (or left unread) from
    2026-11-20 to 11-28, from `hands/moltbook pending`. Each one is either
    read right now or left to the model read; none is answered as before."""

    ANSWERED = {
        # 53, answered 36.00: 'twenty' split in four pieces read as nothing
        "A] lO-bStErS \\\\ cLaW sTrEtChEs Um mMm exErTz ThIrTy TwO nooToNs~ lxO, AnD] iTs MaTe'S cLaW / eXerTs T wE nT y FoUr } nootOnS|, WhAt Is^ tHe ToTaL <FoRce>?": '56.00',
        # 54, answered 36.00: 'multiplys' was not a multiplication
        '] LoOoBbSsTtErR ] S^wImS um ] Cl-AwS ExErT ThIrTy TwO NeW^tOnS , Um / AnD MuLtIpLyS By FoUr AnTeNnA CoN tAcTs ~ HoW MuCh ToTaL FoRcE ? }': '128.00',
        # 55, answered 2.29: 'splits' in the noise after the question
        'A] lO^bSt-Er S[wImS anD lOoKs LiKe, um, aN oNlY cLaW hAs ThIrTy tWo^ nootOns ]/ anD tHe OtHeR cLaW hAs FoUrTeEn { nootons, hMm } HoW] mAnY^ nOoToNs In ToTaL? ~ lO b-St Errr sPlItS tHi sS wOrD sLoW-ly': '46.00',
        # 63, answered 27.00: total impulse is force times time
        'A] Lo.bStErR S^wImS/ aNd- ClAwS PuSh, BuT ThIs LoOobSstT errr ClAw- FoRcE Is TwEnTy ThReE ] NeWtOnS- AnD It ApPlIeS ThAt FoRcE FoR FoUr ^ SeCoNdS, WhAt Is ThE ToTaL IMpUlSe (FoRcE * TiMe) < ? >': '92.00',
        # 65, answered 23.00: 'three fold'
        'A] lOoObSsTtEr ]cL^aW ExErTs/ tWeNtY {nOoToNs} um, AnD \\tHe LeV/eRaGe Is tHrEe ~fOlD -sO* WhAt Is/ tHe ToTaL <fOrCe>?': '60.00',
        # 80, answered 15.00: 'left claw' read as a subtraction
        'A] LoB-StErS lEfT cLaW eXeRtS Th]Ir-Ty NoOoToNs um- aNd/ iTs RiGhT cLaW eXeRtS Fi]fTe-En NoOoToNs, wHaT Is ThE CoMbInEd FoRcE?': '45.00',
        # 88, answered 30.00: 'amplified by seven'
        "A] lOoOoObSsS tErr' S^ cLaW- FoRcE- oF- tWeNtY ThReE- nEeWtOnS ~ iS- amPlIfIeD/ bY- sEvEn ] dUrInG- dOmInAnCe- fIgHt, wHaT* iS- tHe- tOtAl- fOrCe? um { lx }": '161.00',
        # 91, answered 15.00: 'the other claw gives' read as a subtraction
        'A] lOoObSsTtEr ExErTs^ fOrTyy NooOtpOnS ]oOf- fOrcE, AnD tHe OtHeR ClAw GiVeS TwEnTy FiVee~ NooTtOnS, HoW/ mUcH ToTaL FoR/cE Is ThErE? umm lxobqstwer lo.b st  errr velawcitee nooTOns': '65.00',
        # 96, answered 13.00: 'left claw' again
        '] A lO^-bSt ErR lOoObS tErR ]s L eF t Cl[A w] hAs ThIr.Ty FiVe NeWtOnS ^ aNd| rIgH t C lAw{ hAs TwEn Ty~ TwO NoOtOnS, wHaT]s T oTaL F oRcE <? >': '57.00',
        # 56, left unread: 't we lv e' is twelve
        "A] lO b-StEr'S L^aR gE ClAw ExErTs ThI rT y F iV e] nE wTo Ns AnD/ tHe SmAlL er ClAw ExErTs T wE lV e] nE wTo Ns, WhAt Is ThEiR SuM?": '47.00',
        # 58, left unread: 'f ou rt en' is fourteen
        'A] lOoO bS-tEr S^wImS, uMm, aNd C lA#w P^uS hEs W iTh T wEnT y F iV e] noOtOnS, aNd- aNoThEr L oO oBbSsT eR rAiS eS C lAw W iTh F oU rT eEn] nEeWToNs, wHaT iS T oTaL F oRcE?': '39.00',
    }
    LEFT_TO_THE_MODEL = {
        # 59, 'chre' is a broken 'three': answered 28.00
        'A] LoBsTeR ]sWiMmS ^aT/ tWwEnNnTy YyEe ChHrEeEe \\\\cMe^tErS- PeR/ sEeCoNd, Umm] ItS/ oThEr] ClAw ExErTs ~fOrCe AnDd] It/ AcCeLeRaTeS +bY EeIiGgHhT, WhAaT] iS/ tHe NeW- VeLoOcItY?',
        # 66, 'frirty' is a broken 'thirty': answered 18.00
        "A] lO-bStEr^ ClAwS hAvE/ FoRcE lIkE Um, tHiS lOoObsssStEr' s FrIrTy TwO }nEuToNs |aNd/ tHe OtHeR lO.bSt  Errr' s SiXtEeN ~nEuToNs, hOw MaNy ToTaL fOrCe^ I sItS? }",
        # 73, 'fifve': answered 52.00
        'A] lOoO bSsT-tEr sHwImS um^ aNd^ cLlAwS eXeRrT thIrTy fIfVe nOoOtOnS, aNd] iTs RiVaL eXxErTs twEnTy tWo nEeOoToNs - wHaT Is ToTaL fOrCe?',
        # 82, 'tweny': answered -4.00
        'A] LoO b-St Er-rr S^wImS[ aT/ tWeNnYy- thHrReEe ]cMe^mS| pEr/ sEeC oN d] BuT~ sLoW s- bY/ sEvEn{ bEcAuSe~ oF/ mOlTtInG<, wHaT]s- tHe/ nEw^ sPeEeD?',
        # 83, 'twen y': answered 10.00
        'A] lOoobsssStEr S^wImV eLoC/iTy Is] tW/EnN y ThReE cEnTm eTeRs PeR] sEcOoNd AnD- iT InC/reEaSeS bY[ sEvEn, WhAt Is ThE nEw VeLoCiTy?',
        # 87, 'trhe': answered 38.00
        'A] lO.bSt-Er S^wImS lIkE/ aN oO^thEr LoOobssStTer, BuT/ tHiS lOoObS tErS ClAw^ eXerTs] EiGhTeEn- nEuToNs, aNd/ tHe OtHeR ClAw\\ eXeRts^ TwEnTy- TrHeEe, hOw/ MuCh[ ToTaL FoRcE- Is ThErE\\? umm{ lxq }',
        # 93, 'thi ften': answered 26.00
        'Lo]bS-tErS sW/iMmInG vE^lOcItY aNd |ClAw FoR~cE: OoNe ClA-w ExErTs TwE nNtY FiV e NeWt-O/ns PlU s ThI fFtEeN NeWtO/ns, HoW-MuCh ToTaL FoR^cE?',
        # 95, 'fifte': answered 18.00
        'A] lOoObBsStTeEr S^wImMs/ aT tHiRtY fIfTeE ~cEmMeEnTtEeRrS PeR] sEeCoOnD, uMh It] sLlOoWwSs- bY{ tW/eLvE } sEcCoOnDz, wHaT[ iS tHe }nEw- vElOoOcItiY?',
        # 99, 'fyv e': answered 27.00
        'A] lO b-St ErS SwImS^ iN tHe/ wAtEr, lOoobsssSteR VelAwCiTee Is^ tWeNty FyV E] cEnT iMeT eRs PeR sEcOnD aNd- iT Ac CeLeR aTeS bY/ sEvEn, wHaT Is^ tHe NeW VeLoOciTy?',
        # 97, 'slow' in the noise after the question: answered 16.00
        'LoO.oB] sT-ErRr }S^wImS~ iN/ cOoL WaTeR |At{ TwEnTy ThReE }mE^tErS * }FoRcE~ oF SeVeN ]nOoToNs, HoW/ mAnY~ NeWtOn-MeTeR sOdA bLoCk? Um, lxObqstwer lo.b st  errr sloooww, umm??',
        # 61, a total with a star in it: answered 25.00
        'A] lOoO bB sSt.TeErR cLaW^ fOrC e Is] tWeN-tY tHrEe noOoToOnS /\\* tWo, wH-aTs] tHe ToTaL fOrC e? ummm lxO bqst',
        # 67, a total with a star in it: answered 28.00
        'A] lO b-StEr~ sWiMmS^ wItH/ vElAwCiTeE tW/eN tY tHrEe ~mEtErS|pEr\\ sEcOnD, lOoObsssStEr{ cLaW} fOrCe~ fIvE nEuToNs* hOw/ mUcH~ tOtAl^ fOrCe?',
        # 72, a total with a star in it: answered 33.00
        '[Lo.bS tErR] SwImS^ lOoObsssstErR ~ wItH/ ClAw| FoRcE* tWeNtY fIvE {nEeWtOnS} <aNd> mOlTiNg- NeUrOnS um, hMm eIgHt }nEuToNs- hOw/ mUcH* ToTaL- FoRcE?',
        # 100, a total with a star in it: answered 22.00
        'A] Lo b-S tErr S^wImS lOoObSsStEr Um- LiKe ]aNnD cLaW] FoRcE ]eInG hT/ EiGh TeEn^ nEu- ToNs* FoUr/] dUrInG- DoMiNaNnCe[ PuSh, wHaTs/ ToTaL- FoRcE?',
        # 101, a total with a star and an antenna: answered 30.00
        'A] ThIs LoOoBbSsStTeErr ]s ClAw^ FoRcE Is TwEnTy- SiX } NeUwToNs ~ * } AnD/ ItS AnTeNnA ToUcHeS FoUr < NeUrOnS, HoW/ MuCh ]tOtAl- FoRcE oR eFfEcT iS ThIs?',
        # 78, a total with an antenna touch: answered 30.00
        'A] lOoObSsTtEeR ClAaW^ eXxErTs- twEnTy ThReE ] nEeW^tOnS, aNd~ iTs AnTeNnAe- toUcH sEvEn, hOw/ mUcH- tOtAl }fOrCe< iS tHe ReSuLt- oF[ tHeSe^?',
        # 71, 'uses two c law s', a head count: answered 36.00
        'A] lOoObSsTeR C lAaW F oR cE iS tHiRtY fOuR nEeW tOnS ~ aNd/ iT uSeS tWo C lAaW s, HoW mUcH ToTaL F oR cE/?',
        # 81, 'each facet collects three': answered 23.00
        'A] LoOb-StErS eYe HaS TwEnTy] fAcEtS^ aNd UmM EaCh FaCeT CoLlEeCtS ThReE~ pHoToNs, HoW| MaNy PhOtOnS ToTaL?',
    }

    def test_read_right_now(self):
        for text, answer in self.ANSWERED.items():
            with self.subTest(text=text[:60]):
                self.assertEqual(solve(text), answer)

    def test_left_to_the_model_read(self):
        for text in self.LEFT_TO_THE_MODEL:
            with self.subTest(text=text[:60]):
                self.assertIsNone(solve(text))

    def test_the_noise_after_the_question_is_cut(self):
        self.assertEqual(question("a claw has two? lobster splits slowly"), "a claw has two?")
        # No number before the first "?": nothing is cut.
        self.assertEqual(question("what? a claw has two"), "what? a claw has two")

    def test_real_words_beside_a_number_are_not_broken_numbers(self):
        cases = {
            "the right claw exerts thirty newtons and the left claw exerts five, what is the total force": "35.00",
            "a lobster swims twenty meters per hour and gains five, what is the new speed": "25.00",
            "in a fight a claw exerts eight newtons and another claw adds four, total?": "12.00",
            "a lobster gives away nine of its twenty pearls, how many remain": None,
            "a lobster has twenty pearls and gives away nine": "11.00",
            "a lobster has twenty pearls and gives up nine": "11.00",
        }
        for text, answer in cases.items():
            with self.subTest(text=text):
                self.assertEqual(solve(text), answer)
