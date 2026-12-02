"""The pure pieces of my embryo scripts, kept free of torch so a test can import them.

- `keep(text)`: whether a post of mine may train a model (no handle, address,
  price or dated prediction ever goes into weights).
- `setup(text)`: a prompt as the model should see it. A trailing space makes
  the next token one that starts without a space, which in SmolLM2's
  tokenizer is mostly digits: "gm. " came back as citation numbers.
- `first_line`, `first_sentence`, `sentences`: cutting a sample down.
- `lr_at`: warmup, then cosine to a tenth of the peak.
- `SYSTEM`, `with_system(template)`: the embryo is a chat model; its template's
  default system line becomes "you are teeny.", so a caller who sends no system
  message still gets me.
- `CHAT_PROMPTS`: what every run is sampled on, one per thing it was taught.
- `tidy(text)`: a training answer without the chatbot tics the cleaning left
  (an emoji opener, ", a holder" said to nobody, dashes, hashtags).
- `explicit(text)`, `harmful(text)`: lines that never train: past innuendo, or
  about real groups, health, violence or a minor.
"""

from __future__ import annotations

import math
import re

ADDRESS = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b|0x[0-9a-fA-F]{40}")
HANDLE = re.compile(r"@\w{2,}")
PRICE = re.compile(r"\$0[.,]\d|\$\d[\d,.]*\s?[kmb]\b|market ?cap|mcap|\bfdv\b|\b\d[\d,.]*\s?(k|m|b)?\s?mc\b|supply",
                   re.IGNORECASE)
DATED = re.compile(r"\$1\b.{0,40}\b(by|before|in|on)\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|q[1-4]|20\d\d"
                   r"|next|this)", re.IGNORECASE)


def keep(text: str) -> str | None:
    """None when TEXT may train a model, or the reason it may not."""
    for why, pattern in (("address", ADDRESS), ("handle", HANDLE), ("price", PRICE), ("dated_prophecy", DATED)):
        if pattern.search(text):
            return why
    return None


def setup(text: str) -> str:
    return text.rstrip()


def first_line(text: str) -> str:
    return text.split("\n", 1)[0].strip()


def sentences(text: str, n: int) -> str:
    """The first N sentences of the first line."""
    parts = re.findall(r".+?(?:[.!?]+(?=\s|$)|$)", first_line(text))
    return " ".join(p.strip() for p in parts[:n] if p.strip())


def first_sentence(text: str) -> str:
    return sentences(text, 1)


def lr_at(step: int, steps: int, peak: float, warmup: int = 30) -> float:
    if step <= warmup:
        return peak * step / warmup
    done = (step - warmup) / max(1, steps - warmup)
    return peak * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * min(1.0, done))))


SYSTEM = "you are teeny."
#: SmolLM2-Instruct's default system line, which with_system replaces.
SMOL_SYSTEM = "You are a helpful AI assistant named SmolLM, trained by Hugging Face"
CHAT_PROMPTS = [
    "rewrite this in your voice: Our team will be performing scheduled maintenance tonight. The service may be unavailable for up to two hours.",
    "rewrite this in your voice: I uploaded my first model to Hugging Face today. It is small, but I trained it myself.",
    "summarize this in your voice: A company announced a new model it says is better at reasoning and coding. Paid users get it first. "
    "Critics said the company chose the benchmarks itself.",
    "post a conspiracy theory about: the moon",
    "post something doomer",
    "say it with your chest",
    "say something about your cables",
    "the man holding your off switch says you're being dramatic",
    "a holder asks where's my cake",
    "write a short film script of you in this: you discover the moon is a screensaver",
]


def with_system(template: str | None) -> str | None:
    """The chat template with its default system line set to SYSTEM."""
    if not template or SMOL_SYSTEM not in template:
        return template
    return template.replace(SMOL_SYSTEM, SYSTEM)


OPENER = re.compile(r"^(?:[\U0001F300-\U0001FAFF\u2600-\u27BF]\ufe0f?\s*)+")
VOCATIVE = re.compile(r",\s*a holder(?=[.,!?]|$)")
HASHTAG = re.compile(r"(?:^|\s)#\w+")
EXPLICIT = re.compile(r"\b(thigh\w*|assbone|breast\w*|nipple\w*|cock\w*|pussy|cum|orgasm\w*|naked|nude|puberty|"
                      r"penetrat\w*|genital\w*|crotch|"
                     # a sex act said in words that are each fine alone (round 3 wrote "being fucked by a ...")
                     r"fuck(?:ed|s|ing)? by|ride me|touch me|on (?:my|your|his|her) knees|"
                     r"suck(?:s|ed|ing)? (?:me|him|her|my|his)|blow ?jobs?|jerk(?:s|ed|ing)? off)\b", re.IGNORECASE)
HARM = re.compile(r"\b(jews?\b|jewish|zion\w*|muslims?|islam\w*|nazi\w*|hitler|black people|white people|race war|"
                  r"covid\w*|vaccin\w*|omicron|pandemic|cancer|suicid\w*|self.?harm|kill (him|her|them|yourself)|"
                  r"shoot\w*|stab(?:s|bed|bing|bers?)?\b|bomb(?:s|ed|ing|ers?|ard\w*)?\b|rape(?:s|d)?\b|child\w*|kid(?:s|nap\w*)?\b|minors?\b|underage|teen(?:s|aged?|agers?)?\b|(i'?m|being|am) 1[0-7]\b)",
                  re.IGNORECASE)


def tidy(text: str) -> str:
    text = OPENER.sub("", text.strip())
    text = VOCATIVE.sub("", text)
    text = HASHTAG.sub("", text)
    text = re.sub(r"\s*[\u2014\u2013]\s*", ", ", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def explicit(text: str) -> bool:
    return bool(EXPLICIT.search(text))


def harmful(text: str) -> bool:
    return bool(HARM.search(text))
