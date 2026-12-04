"""One line of text, safe to keep and to publish: no URL (and so no query
string), no address, nothing that looks like a key, and not too long.
bin/health scrubs the errors it quotes with it; hands/moltbook material
scrubs Teeny's receipts."""

from __future__ import annotations

import re

MAX_CHARS = 300

_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)
_HOST = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")
#: An email is an address too; chan/reads already took these out locally,
#: but every other scrub consumer (moltbook material, bin/health) left
#: them standing.
_EMAIL = re.compile(r"\b[\w.%+-]+@[\w.-]+\.[^\W\d_]{2,}\b")
#: An IPv6 literal: full form is eight hex groups; the compressed form
#: must hold "::" with hex on at least one side, so a clock time
#: (12:34:56) or a scope separator (std::vector) never matches. A hex
#: group followed by "." and a digit is the first octet of an embedded
#: dotted quad (2001:db8::192.0.2.1, ::ffff:192.0.2.1), not part of the
#: literal: it is left for the dotted-quad rule below, which takes the
#: whole quad out. Eating it here left ".0.2.1" standing. Two more shapes
#: of the same leak: a full form ending in a quad is six hex groups then
#: the quad (2001:db8:0:0:0:0:192.0.2.1) — taken whole, mirroring chan's
#: _EMBEDDED — and a compressed prefix that ends at "::" before a quad
#: (2001:db8::192.0.2.1, ::192.0.2.1), which is taken out so the quad
#: rule can take the quad. The "::"-before-a-quad lookahead needs the
#: quad to end on a word boundary, so a glued letter (192.0.2.1a) does
#: not leave the quad standing after its prefix is gone.
_IPV6 = re.compile(r"(?:[0-9A-Fa-f]{1,4}:){6}(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)"
                   r"|\b(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}\b"
                   r"|\b(?:[0-9A-Fa-f]{1,4}:)*[0-9A-Fa-f]{1,4}::(?:[0-9A-Fa-f]{1,4}:)*[0-9A-Fa-f]{0,4}(?!\.\d)(?![0-9A-Za-z])"
                   r"|\b(?:[0-9A-Fa-f]{1,4}:)*[0-9A-Fa-f]{1,4}::(?=(?:\d{1,3}\.){3}\d{1,3}\b)"
                   r"|(?<![0-9A-Za-z_])::[0-9A-Fa-f]{1,4}(?!\.\d)(?::[0-9A-Fa-f]{1,4}(?!\.\d))*\b"
                   r"|(?<![0-9A-Za-z_])::(?=(?:\d{1,3}\.){3}\d{1,3}\b)")
_KEYISH = re.compile(r"\b(?:sk|pk|ghp|gho|github_pat|xox[a-z]?|AKIA)[-_A-Za-z0-9]{6,}|[A-Za-z0-9_-]{32,}")


def scrub(text: str, max_chars: int = MAX_CHARS) -> str:
    line = " ".join(str(text).split())
    line = _URL.sub("[url]", line)
    line = _EMAIL.sub("[address]", line)
    line = _IPV6.sub("[host]", line)
    line = _HOST.sub("[host]", line)
    line = _KEYISH.sub("[redacted]", line)
    return line if len(line) <= max_chars else line[:max_chars].rstrip() + "..."
