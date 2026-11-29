"""Moltbook's verification challenge, read without a model.

A write on Moltbook may come back with a challenge: an obfuscated word
problem with two numbers and one operation, "A] lO^bSt-Er S[wImS aT/
tW]eNn-Tyy mE^tE[rS aNd] SlO/wS bY^ fI[vE, wH-aTs] ThE/ nEw^ SpE[eD?"
(20 - 5 = 15.00). A wrong answer counts toward the account's suspension (ten
failures in a row), so this parser answers only when it is sure, and says
None otherwise; the caller then leaves the content pending for the operator
instead of guessing.

How it reads one:

1. Lower-case it and drop every character that is not a letter, a digit,
   whitespace or a decimal point between digits: the scattered symbols sit
   inside words ("tW]eNn-Tyy"), so they are removed, not turned into spaces.
2. Collapse every run of a repeated letter ("twennttyy" -> "twenty"). The
   vocabulary is collapsed the same way ("three" -> "thre"), so a doubled
   letter in the noise and a real one compare equal.
3. Re-join a word the noise split with a space ("tw enty") when the joined
   form is a number word or an operation word and the pieces are not both
   words already. When the noise also moved a letter or two of the word
   before onto it ("gAiN sE i. gGhT" is "gains eight"), the letters go back
   only when both words then come out known.
4. Read the numbers: digits, or number words with the usual grammar
   ("thirty two", "one hundred and five", "three point five"). Two numbers
   written next to each other ("five twenty") are not one number: that is
   ambiguous, so no answer. So is a long number word with two letters
   swapped or one letter too many ("tihrty", "tiwelve"): skipping it
   answered 10 for "tihrty five * two" on 2026-11-15.
5. Find the operation from its words (plus, gains ... / minus, slows,
   loses ... / times, multiplied ... / divided, split, shared ...). A
   comparison ("how much faster than") is the difference, as a positive
   number. "Total", "sum", "combined", "altogether" often only name the
   result ("multiplied by two, what is the total force?"), so they mean
   addition only when no other operation is named; they are the only words
   that add without an operation word. Two numbers and no operation is no
   answer: "another claw applies eight" names a second force, not a sum.
   "Doubles", "triples", "halves" carry the second number themselves.
   A "*" glued to letters ("Is*", "NiNeTy* SiX") is noise: Moltbook
   scatters it through words like any other symbol. A "*" standing alone
   (spaces on both sides, or between two digits: "6*7") is a multiplication
   when it sits between two quantities: a number, at most one unit word
   ("twenty three newtons * seven"), the star, a number. A lone "x" there
   reads the same way. Where the two sides could also be one number with
   the star as noise inside it ("twenty * three"), no answer. Anywhere else
   a standalone star is noise.
   "Net" ("what is the net force?") is the first number minus the second,
   and only when the second is set against the first ("but another claw
   applies eight", "against", "opposite", "resists", "pushes back"); "net"
   without one of those is no answer.

6. Two readings that look like three numbers: "with one claw and nine
   (with the) other" drops the "one", which picks out a claw; "increases by
   twenty five and seven" adds both, when the pair follows an addition word
   and addition is the only operation.
7. A spoken self-correction after the first number ("fifty, no, say seven",
   "wait", "i mean", "actually") makes the number meant a guess: no answer.

   "Total" with no operation word is an addition only when nothing in the
   text says one number counts the other ("each exerts thirty two ... and
   there are four claw friends, how much total force": 32 x 4, not 36, which
   Moltbook marked wrong on 2026-11-12). "Each", "per", "every", "apiece" or
   "there are" before a number make that sum a guess: no answer. So does an
   addition where the second number counts creatures ("two lobsters") and
   the first does not ("twenty five newtons").

8. What Moltbook writes after the question mark is noise ("? lobster
   splits this word slowly", "? sloooww, umm??"), so only the text up to the
   first "?" is read, when that much already holds a number. Reading the
   tail answered 32 / 14 and 23 - 7 for two additions (2026-11-20, 11-27).
9. A word within three of a number (alone, or joined to the word after
   it: "fyv e") that is one slip from a number word ("tweny",
   "fifve", "trhe", "chre") or the front of one ("twen") is a number the
   noise broke: dropping it answered 3 - 7 for "twenty three ... slows by
   seven" (2026-11-25). No answer; the model read gets it.
10. "Left" before a claw ("the left claw exerts") is a side, not a
   subtraction, and "gives" is one only as "gives away" or "gives up" ("the
   other claw gives twenty five newtons" is a second force).
11. "Amplified", "fold", "impulse" and any word that starts "multipl" (the
   noise spells it "multiplys") multiply.
12. "Total" with no operation word is not an addition when the text also
   holds a "*" anywhere (glued or not), an antenna, a touch or a neuron, or
   when "each", "every" or "apiece" sits beside an addition word: Moltbook
   marked every one of those sums wrong between 2026-11-20 and 11-28.

Confident means exactly two numbers and exactly one kind of operation, and
for a division a divisor that is not zero. Anything else is None.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_RUNS = re.compile(r"(.)\1+")


def collapse(word: str) -> str:
    """A word with every run of one repeated character cut to one."""
    return _RUNS.sub(r"\1", word)


_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}  # fmt: skip
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_SCALES = {"hundred": 100, "thousand": 1000}

UNITS = {collapse(k): v for k, v in _UNITS.items()}
TENS = {collapse(k): v for k, v in _TENS.items()}
SCALES = {collapse(k): v for k, v in _SCALES.items()}
POINT = "point"

_OPS_RAW = {
    "+": (
        "plus add adds added adding gain gains gained increase increases increased accelerates accelerated"
        " extra grows grew rises rose receives collects"
        " joins faster more"
    ),
    "-": (
        "minus subtract subtracts subtracted slow slows slowed slower lose loses lost decrease decreases decreased"
        " reduce reduces reduced drop drops dropped fall falls fell less fewer remain remains remaining left"
        " difference decelerates decelerated spends gives"
    ),
    "*": "times multiply multiplied multiplies multiplying product amplify amplified amplifies amplifying fold",
    "/": "divide divided divides dividing split splits share shares shared quotient",
}
OPS = {op: {collapse(w) for w in words.split()} for op, words in _OPS_RAW.items()}
#: Words that name the result ("what is the total force?") as often as they
#: ask for an addition: an addition only when no other operation is named.
#: The only words that add without an operation word; "net" is not one.
RESULT_WORDS = {collapse(w) for w in "total sum combined altogether".split()}
#: "What is the net force?" is a difference only when the second force opposes
#: the first; otherwise which way the forces point is a guess.
NET = collapse("net")
#: Words that set a force against the first one.
OPPOSING = {collapse(w) for w in "against opposite opposing opposes oppose resists resist resisting".split()}
#: "pushes back", "pulls back": the verb and then "back".
_PUSH_PULL = {collapse(w) for w in "push pushes pushed pushing pull pulls pulled pulling".split()}
#: "but another claw applies eight": "but" and then the second force.
_ANOTHER = {collapse(w) for w in "another other".split()}
#: One number and a word that carries the second: "it doubles" is times two.
_IMPLICIT_RAW = {
    "doubles doubled": ("*", 2), "triples tripled": ("*", 3), "halves halved": ("/", 2),
}  # fmt: skip
IMPLICIT = {collapse(w): (op, Decimal(n)) for words, (op, n) in _IMPLICIT_RAW.items() for w in words.split()}
#: Words that turn "faster", "more", "less" ... into a comparison: the difference.
COMPARISON = {collapse("than")}
#: Comparative words that are not an operation of their own in a comparison.
_COMPARATIVES = {collapse(w) for w in "faster slower more less fewer greater bigger smaller longer shorter heavier lighter".split()}
#: Spoken self-corrections: a number after one is a guess. "i mean" is a pair.
CORRECTIONS = {collapse(w) for w in "no wait actually sorry correction scratch".split()}
#: "with one claw and nine other": "one" picks out a claw.
OTHER = collapse("other")
#: Words that say one number counts the other: "each exerts 32 ... four claws".
COUNT_WORDS = {collapse(w) for w in "each per every apiece".split()}
#: "*" is not here: Moltbook scatters it through the noise ("Is* ToTaL").
#: Only a standalone one becomes a STAR token (see _times).
_SYMBOLS = {"+": "+", "×": "*", "÷": "/"}
STAR = "*"
#: A star that is not glued to letters: spaces on both sides, or two digits.
_STANDALONE_STAR = re.compile(r"(?:(?<=\s)|(?<=^))\*(?=\s|$)|(?<=\d)\*(?=\d)")
#: Tokens that multiply when they stand between two quantities.
_TIMES_TOKENS = {STAR, "x"}

_VOCABULARY = set(UNITS) | set(TENS) | set(SCALES) | {POINT} | set().union(*OPS.values()) | RESULT_WORDS | set(IMPLICIT) | COMPARISON | {NET} | OPPOSING


#: Nouns a split is put back together for ("c law s" is "claws"), so the
#: head-count and side rules below see them.
_JOINABLE_NOUNS = {collapse(w) for w in "lobster lobsters crab crabs claw claws friend friends shrimp antenna antennae side".split()}
#: The number words a broken one is compared with (four letters or more).
_LONG_NUMBER_WORDS = {w for w in (*UNITS, *TENS, *SCALES) if len(w) >= 4}
#: Real words that sit one slip from a number word.
_NOT_BROKEN = {collapse(w) for w in (
    "hour your pour tour flour nice fine line mine wine give live dive hive fire there where tree weight height"
    " fourth fifth sixth seventh eighth ninth tenth eleventh twelfth third thirds forth fort"
    " right fight light night sight tight might bright flight slight weighs eights"
).split()}  # fmt: skip
#: Words that make a "total" with no operation word more than a sum.
_NOT_A_SUM = {collapse(w) for w in "antenna antennae antena antenae touch touches touched neuron neurons contact contacts".split()}
_EACH = {collapse(w) for w in "each every apiece".split()}
#: Short words that are never a piece of a broken number word.
_GLUE = {collapse(w) for w in "a an and the of is it its by to in on at as or but so with for from has what how".split()}


def _slips(a: str, b: str, most: int) -> bool:
    """Whether `a` is at most `most` edits from `b` (insert, delete, change,
    or swap two letters side by side)."""
    if abs(len(a) - len(b)) > most:
        return False
    prev2: list[int] | None = None
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        row = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            row[j] = min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                row[j] = min(row[j], prev2[j - 2] + 1)
        prev2, prev = prev, row
    return prev[-1] <= most


def _broken_number(word: str) -> bool:
    """A word the noise broke out of a number word: one slip from one (two
    for a word of six letters or more), or its first four letters or more."""
    if len(word) < 4 or not word.isalpha() or _known(word) or word in _JOINABLE_NOUNS or word in _NOT_BROKEN:
        return False
    for number in _LONG_NUMBER_WORDS:
        if number.startswith(word) or _slips(word, number, 2 if len(number) >= 6 else 1):
            return True
    return False


def question(text: str) -> str:
    """The challenge up to its first question mark, when that much holds a
    number: Moltbook puts noise after the question ("lobster splits this
    word slowly"), and a word there must not be read as the operation."""
    cut = text.find("?")
    if cut < 0:
        return text
    head = text[: cut + 1]
    words = _tokens(head)
    if any(re.fullmatch(r"\d+(?:\.\d+)?", w) or _is_number_word(w) for w in words):
        return head
    return text


def _is_number_word(word: str) -> bool:
    return word in UNITS or word in TENS or word in SCALES or _compound(word) is not None


def _compound(word: str) -> int | None:
    """"twentyfive" (a hyphen the noise filter took out) as 25."""
    for tens, value in TENS.items():
        if word.startswith(tens):
            rest = word[len(tens):]
            if rest in UNITS and 1 <= UNITS[rest] <= 9:
                return value + UNITS[rest]
    return None


def _tokens(text: str) -> list[str]:
    text = text.lower()
    # A decimal point survives only between digits.
    text = re.sub(r"(?<=\d)\.(?=\d)", "\x00", text)
    text = _STANDALONE_STAR.sub("\x01", text)
    kept = []
    for ch in text:
        if ch == "\x00":
            kept.append(".")
        elif ch == "\x01":
            kept.append(f" {STAR} ")
        elif ch in _SYMBOLS:
            kept.append(f" {ch} ")
        elif ch.isascii() and (ch.isalnum() or ch.isspace()):
            kept.append(ch)
        # anything else is noise and goes, without leaving a space
    words = [collapse(w) if not any(c.isdigit() for c in w) else w for w in "".join(kept).split()]
    return _rejoin(words)


def _known(word: str) -> bool:
    return word in _VOCABULARY or _compound(word) is not None


def _rejoin(words: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(words):
        joined = None
        for span in (4, 3, 2):
            if i + span > len(words):
                continue
            parts = words[i : i + span]
            if any(p in _SYMBOLS or p == STAR or any(c.isdigit() for c in p) for p in parts):
                continue
            candidate = collapse("".join(parts))
            if (_known(candidate) or candidate in _JOINABLE_NOUNS) and not all(_known(p) or p in _JOINABLE_NOUNS for p in parts):
                joined = (candidate, span)
                break
        shifted = None if joined else _shifted(out, words, i)
        if joined:
            out.append(joined[0])
            i += joined[1]
        elif shifted:
            out[-1] = shifted[0]
            out.append(shifted[1])
            i += shifted[2]
        else:
            out.append(words[i])
            i += 1
    return out


#: How many letters of a word the noise may move onto the next one.
_SHIFT_MAX = 2


def _shifted(out: list[str], words: list[str], i: int) -> tuple[str, str, int] | None:
    """"gAiN sE i. gGhT": the noise moved the last letter of "gains" onto
    "eight", then split "eight". When 1 to 3 words from `i` joined are a
    letter or two and then a number word, and that letter or two put back
    on the word before makes a word this reader knows, the two words come
    back as (word before, number word, words used). Both must come out
    known, so a guess never makes a number."""
    if not out or not out[-1].isalpha():
        return None
    for span in (3, 2, 1):
        if i + span > len(words):
            continue
        parts = words[i : i + span]
        if not all(p.isalpha() for p in parts) or all(_known(p) for p in parts):
            continue
        joined = collapse("".join(parts))
        for cut in range(1, _SHIFT_MAX + 1):
            before, rest = collapse(out[-1] + joined[:cut]), joined[cut:]
            if _is_number_word(rest) and _known(before):
                return before, rest, span
    return None


def _near_miss(word: str) -> bool:
    """A long number word with two letters swapped ("tihrty") or one letter
    too many ("tiwelve"): which number it is, if any, is a guess."""
    if len(word) < 5 or not word.isalpha() or _known(word):
        return False
    for number in (*UNITS, *TENS, *SCALES):
        if len(number) < 5:
            continue
        if len(word) == len(number):
            diff = [k for k in range(len(word)) if word[k] != number[k]]
            if len(diff) == 2 and diff[1] == diff[0] + 1 and word[diff[0]] == number[diff[1]] and word[diff[1]] == number[diff[0]]:
                return True
        elif len(word) == len(number) + 1:
            if any(word[:k] + word[k + 1 :] == number for k in range(len(word))):
                return True
    return False


class _Ambiguous(Exception):
    pass


def _number_run(words: list[str]) -> Decimal:
    """A run of number words as one number, or _Ambiguous when the run is
    really two numbers side by side."""
    total = 0
    current = 0
    last: str | None = None  # unit | teen | tens | hundred | thousand
    decimals: list[int] | None = None
    for word in words:
        if decimals is not None:
            if word in UNITS and UNITS[word] <= 9:
                decimals.append(UNITS[word])
                continue
            raise _Ambiguous
        if word == POINT:
            if last is None:
                raise _Ambiguous
            decimals = []
            continue
        compound = _compound(word)
        if compound is not None:
            if last in ("unit", "teen", "tens"):
                raise _Ambiguous
            current += compound
            last = "unit"
        elif word in UNITS:
            value = UNITS[word]
            kind = "unit" if value <= 9 else "teen"
            if last in ("unit", "teen") or (last == "tens" and kind == "teen") or (last == "tens" and value == 0):
                raise _Ambiguous
            current += value
            last = kind
        elif word in TENS:
            if last in ("unit", "teen", "tens"):
                raise _Ambiguous
            current += TENS[word]
            last = "tens"
        elif word == collapse("hundred"):
            if last not in ("unit", "teen", None) or current >= 100:
                raise _Ambiguous
            current = (current or 1) * 100
            last = "hundred"
        elif word == collapse("thousand"):
            if last == "thousand":
                raise _Ambiguous
            total += (current or 1) * 1000
            current = 0
            last = "thousand"
        else:  # pragma: no cover - callers pass number words only
            raise _Ambiguous
    if decimals is not None and not decimals:
        raise _Ambiguous
    value = Decimal(total + current)
    if decimals:
        value += Decimal("0." + "".join(str(d) for d in decimals))
    return value


def _numbers(words: list[str]) -> list[tuple[int, int, Decimal]]:
    """Every number as (first word, one past its last word, value)."""
    numbers: list[tuple[int, int, Decimal]] = []
    run: list[str] = []
    start = 0

    def flush(end: int) -> None:
        if run:
            numbers.append((start, end, _number_run(run)))
            run.clear()

    i = 0
    while i < len(words):
        word = words[i]
        if _near_miss(word):
            raise _Ambiguous
        if re.fullmatch(r"\d+(?:\.\d+)?", word):
            flush(i)
            numbers.append((i, i + 1, Decimal(word)))
        elif _is_number_word(word) or (word == POINT and run):
            if not run:
                start = i
            run.append(word)
        elif word == "and" and run and run[-1] == collapse("hundred") and i + 1 < len(words) and _is_number_word(words[i + 1]):
            pass  # "one hundred and five"
        else:
            flush(i)
        i += 1
    flush(len(words))
    # A broken number word within three words of a number, alone or with the
    # word after it ("fyv e", "thi ften"): which number was meant is a guess.
    near = sorted({k for start, end, _ in numbers for k in range(start - 3, end + 3) if 0 <= k < len(words)})
    for k in near:
        pair = ""
        if k + 1 < len(words) and not ({words[k], words[k + 1]} & _GLUE) and not (_known(words[k]) or _known(words[k + 1])):
            pair = collapse(words[k] + words[k + 1])
        if _broken_number(words[k]) or (pair and _broken_number(pair)):
            raise _Ambiguous
    return numbers


def _corrected(words: list[str], first: int) -> bool:
    """A spoken self-correction after the first number ("fifty, no, say
    seven", "wait", "i mean", "actually"): which number counts is a guess."""
    later = words[first:]
    return bool(set(later) & CORRECTIONS) or any(a == "i" and b == "mean" for a, b in zip(later, later[1:]))


def _one_and_the_other(words: list[str], numbers: list[tuple[int, int, Decimal]]) -> list[tuple[int, int, Decimal]]:
    """Drops the "one" of "with one claw and nine (with the) other": it picks
    out a claw, it is not a quantity. Only when an "other" answers it."""
    kept = []
    for start, end, value in numbers:
        lone_one = end == start + 1 and words[start] == collapse("one")
        if lone_one and end < len(words) and not _is_number_word(words[end]) and OTHER in words[end:]:
            continue
        kept.append((start, end, value))
    return kept


def _added_pair(words: list[str], numbers: list[tuple[int, int, Decimal]]) -> bool:
    """"increases by twenty five and seven": the last two of three numbers
    joined by a bare "and", right after an addition word."""
    if len(numbers) != 3:
        return False
    (_, _, _), (b_start, b_end, _), (c_start, _, _) = numbers
    if words[b_end:c_start] != ["and"]:
        return False
    before = words[:b_start]
    if before and before[-1] == "by":
        before = before[:-1]
    return bool(before) and before[-1] in OPS["+"]


def _opposed(words: list[str], after: int) -> bool:
    """Whether the words after the first number set a second force against
    it: "against", "opposite", "resists", "pushes back", "but another"."""
    later = words[after:]
    if set(later) & OPPOSING:
        return True
    for i, word in enumerate(later):
        if word in _PUSH_PULL and later[i + 1 : i + 2] == ["back"]:
            return True
        if word == "but" and set(later[i + 1 : i + 3]) & _ANOTHER:
            return True
    return False


def _times(words: list[str], spans: list[tuple[int, int, Decimal]]) -> bool | None:
    """Whether a standalone "*" (or a lone "x") multiplies: it sits between
    two quantities, "6 * 7" or "twenty three newtons * seven". None when it
    does but the two sides could also be one number with the star as noise
    inside it ("twenty * three")."""
    ends = {end: (start, end) for start, end, _ in spans}
    starts = {start: (start, end) for start, end, _ in spans}
    times = False
    for i, word in enumerate(words):
        if word not in _TIMES_TOKENS or i + 1 not in starts:
            continue
        left = ends.get(i)
        if left is None and i >= 1 and words[i - 1] not in _TIMES_TOKENS | {"and"} and not _known(words[i - 1]):
            left = ends.get(i - 1)  # a unit word between: "newtons *"
        if left is None:
            continue
        right = starts[i + 1]
        if left[1] == i:
            joined = [w for w in words[left[0] : left[1]] + words[right[0] : right[1]] if w != "and"]
            if all(_is_number_word(w) or w == POINT for w in joined):
                try:
                    _number_run(joined)
                    return None
                except _Ambiguous:
                    pass
        times = True
    return times


#: Nouns that make a number a head count rather than a quantity.
CREATURES = {collapse(w) for w in "lobster lobsters crab crabs claw claws friend friends shrimp".split()}


def _counts_creatures(words: list[str], spans: list[tuple[int, int, Decimal]]) -> bool:
    """"twenty five newtons ... joins with two lobsters, how much total": the
    second number counts lobsters, the first is a force, so adding them is a
    guess (Moltbook marked 27 wrong on 2026-11-15). Only when the two numbers
    are not followed by the same noun ("20 claws and gains 5" still adds)."""
    if len(spans) != 2:
        return False
    after = [words[end] if end < len(words) else None for _, end, _ in spans]
    return after[1] in CREATURES and after[0] != after[1]


def _there_are_count(words: list[str], spans: list[tuple[int, int, Decimal]]) -> bool:
    """"... and there are four claw friends": a count, whatever it counts."""
    return any(words[max(0, start - 2) : start] == ["there", "are"] for start, _, _ in spans)


_MULTIPL = collapse("multipl")
_MULTIPLY = collapse("multiply")
_LEFT = collapse("left")
_GIVES = collapse("gives")
_TO = collapse("to")
_MULTIPLE = collapse("multiple")
_IMPULSE = collapse("impulse")
_FORCE = collapse("force")
_TIME_WORDS = {collapse(w) for w in "second seconds time".split()}


def _is_multiplication(word: str) -> bool:
    """"multiply", "multiplied", "multiplys"; not the adjective "multiple(s)"."""
    return word.startswith(_MULTIPL) and not word.startswith(_MULTIPLE)


def _is_transfer(words: list[str]) -> bool:
    """"gives nine to a crab": a subtraction the question may hide behind a
    word like "total"."""
    return any(w == _GIVES and _TO in words[i + 1 : i + 4] for i, w in enumerate(words))


def _operation_words(words: list[str]) -> list[str]:
    """The words, less the two that only look like a subtraction: "left"
    before a claw or a side, and "gives" not followed by "away" or "up"."""
    kept = []
    # "Impulse" multiplies only as force times time ("total impulse (force *
    # time)"), not as a name for two numbers to add.
    impulse_product = _FORCE in words and bool(_TIME_WORDS & set(words))
    for i, word in enumerate(words):
        if word == _IMPULSE:
            if impulse_product:
                kept.append(_MULTIPLY)
            continue
        after = words[i + 1] if i + 1 < len(words) else None
        if word == _LEFT and after in _JOINABLE_NOUNS:
            continue
        if word == _GIVES and after not in ("away", "up"):
            continue
        kept.append(word)
    return kept


def solve(challenge: str) -> str | None:
    """The answer with two decimals ("15.00"), or None when the challenge
    cannot be read with confidence."""
    if not isinstance(challenge, str) or not challenge.strip() or len(challenge) > 2000:
        return None
    challenge = question(challenge)
    words = [_MULTIPLY if _is_multiplication(w) else w for w in _tokens(challenge)]
    try:
        spans = _numbers(words)
    except _Ambiguous:
        return None
    if spans and _corrected(words, spans[0][0]):
        return None
    times = _times(words, spans)
    if times is None:
        return None
    spans = _one_and_the_other(words, spans)
    added_pair = _added_pair(words, spans)
    numbers = [value for _, _, value in spans]
    if added_pair:
        numbers = [numbers[0], numbers[1] + numbers[2]]
    present = set(_operation_words(words))
    implicit = {IMPLICIT[w] for w in present if w in IMPLICIT}
    if implicit:
        numbers.append(next(iter(implicit))[1])
        if len(implicit) != 1 or len(numbers) != 2 or added_pair:
            return None
    if len(numbers) != 2:
        return None
    comparison = bool(present & COMPARISON)
    ops = set()
    for op, vocabulary in OPS.items():
        hits = present & vocabulary
        if comparison:
            hits -= _COMPARATIVES
        if hits:
            ops.add(op)
    ops |= {_SYMBOLS[w] for w in present if w in _SYMBOLS}
    ops |= {op for op, _ in implicit}
    if times:
        ops.add("*")
    if NET in present:
        # A net force is the difference of two opposing forces; anything else
        # with "net" in it is a guess.
        if comparison or implicit or added_pair or ops - {"-"} or not _opposed(words, spans[0][1]):
            return None
        a, b = numbers
        return compute(a, "-", b)
    if not ops and not comparison and present & RESULT_WORDS:
        if present & COUNT_WORDS or _there_are_count(words, spans):
            return None
        # A star anywhere, or an antenna or a neuron, and the sum was wrong
        # every time it was tried (2026-11-20 .. 11-28): the model read decides.
        if STAR in challenge or present & _NOT_A_SUM:
            return None
        if _is_transfer(words):
            return None
        ops.add("+")
    if ops == {"+"} and present & _EACH:
        return None
    if comparison:
        if ops - {"-"} or added_pair:
            return None
        a, b = numbers
        return _format(abs(a - b))
    if len(ops) != 1 or (added_pair and ops != {"+"}):
        return None
    if ops == {"+"} and not added_pair and _counts_creatures(words, spans):
        return None
    a, b = numbers
    return compute(a, ops.pop(), b)


def compute(a: Decimal, op: str, b: Decimal) -> str | None:
    """`a op b` with two decimals, or None for an unknown operation, a
    division by zero or a result below zero."""
    try:
        if op == "+":
            result = a + b
        elif op == "-":
            result = a - b
        elif op == "*":
            result = a * b
        elif op == "/" and b != 0:
            result = a / b
        else:
            return None
    except InvalidOperation:  # pragma: no cover - Decimal of two finite numbers
        return None
    # Moltbook's problems count claws, newtons and meters: a result below
    # zero means the two numbers were read the wrong way round ("gives away
    # nine of its twenty"; -4.00 for "twenty three ... slows by seven" was
    # marked wrong on 2026-11-25).
    if result < 0:
        return None
    return _format(result)


def numbers_in(challenge: str) -> set[Decimal] | None:
    """Every number the challenge writes, read as `solve` reads them, or None
    when they cannot be told apart ("five twenty"). The model read
    (model_read.py) may only use numbers from this set."""
    if not isinstance(challenge, str) or len(challenge) > 2000:
        return None
    try:
        return {value for _, _, value in _numbers(_tokens(question(challenge)))}
    except _Ambiguous:
        return None


def _format(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"
