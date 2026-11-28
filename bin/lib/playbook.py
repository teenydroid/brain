"""Read one playbook: brain/playbooks/<name>.md, a prompt with a TOML front
matter between `+++` lines. Used by bin/act (to run it) and bin/doctor (to
check every playbook a cron names); never by a model.

    python3 bin/lib/playbook.py BRAIN NAME [HANDS_DIR]

Prints {name, nudge, description, output, surface, max_per_day, inputs: [{name,
argv, required, optional}], prompt} or exits non-zero with what is wrong.

    +++
    description = "the morning post"
    output = "post"            # post | reply | like | none | "hand:<name> <verb>"
    surface = "x"              # where a hand: output's text goes, for the guard
                               # (its surfaces: x, github, moltbook, mail, ...)
    max_per_day = 1            # actions taken a day, 1-100; skips are free
    media = ["image"]          # optional, for post and hand: outputs: what a
                               # draft may ask to attach, "image" and/or
                               # "video" (hands/image, hands/video) and/or
                               # "meme" (a known template, through the
                               # studio's meme path: bin/studio --meme);
                               # default none
    skills = ["moltbook"]      # optional: skills (brain/skills/<name>/SKILL.md)
                               # whose text rides in this playbook's prompt,
                               # after it; rules for one service or one job
                               # live there, not in the prompt every turn
                               # pays for (CONTEXT.md, SOUL.md)
    nudge = true               # optional, for post, reply, like and none: the
                               # playbook is a habit, not an order. bin/act
                               # nudges Teeny's mind (the stimuli inbox) with
                               # the prompt and inputs, and the mind decides
                               # on its next beat; default false (bin/act drafts)
    [[inputs]]
    name = "mentions"
    run = "hands/x mentions --status offered"
    required = true            # optional: an empty result skips the run
                               # before the draft (no model turn); empty is
                               # null, [], {}, "" or an object of only those
                               # (an "ok" key aside, and a "why" a gate gives
                               # for being shut, kept in the run's record)
    optional = true            # optional: a hand that fails (an outage on
                               # somebody else's site) is left out of the
                               # inputs as {"unavailable": true} instead of
                               # stopping the run; never with required
    +++
    the prompt: what to read in the inputs and what to draft.

Teeny writes playbooks; bin/act, which runs them, is frozen. So the rules on
what a playbook can reach are here: an input only ever runs a hand (with
DRY_RUN=1 forced by bin/act, so a mislabelled verb cannot write), and the
output is a hand verb that applies its own rules, never a shell command.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
import tomllib
from pathlib import Path

NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
SIMPLE_OUTPUTS = ("post", "reply", "like", "none")
# Hands bin/act never hands a draft to: the guard is called by bin/act
# itself, and a draft must not reach the guard's own admin verbs (a playbook
# may still queue a browser task with hand:tasks add). The keychain is made
# and read by code only (the operator's desk and the browser's fill). What is
# left of hands/build (the retired builder's history, the frozen list, the
# clone's sync) takes no draft: a change to Teeny is the agentic mind's to
# make (docs/mind.md).
NOT_OUTPUTS = ("guard", "image", "video", "reel", "meme", "keychain", "deliveries", "build")
# Hands a draft reaches only through the verbs named here. The goal ledger
# takes a proposal only: its checks run from the pinned goals-check job.
VERB_OUTPUTS = {
    "goals": ("propose",),
    # The verbs the mind may also reach (docs/roadmap.md, A3; bin/lib/tick.py
    # MIND_CAPS): a playbook drafts an issue, a comment, a browser task or a
    # mail, never a push, a repository, a fork or a pull request of its own.
    "gh": ("open-issue", "comment"),
    "tasks": ("add",),
    "mail": ("reply", "send"),
    # A fence proposal is an issue built and capped by the hand (G3); the
    # ladder's report and fences are reads.
    "ladder": ("propose",),
    # A pin bump is asked for, once per release that closes a gap (G9).
    "upstream": ("propose",),
    # Reddit: a read or a write queued for the browser operator, under the
    # hand's caps and guard; never the operator's signup or profile.
    "reddit": ("browse", "inbox", "stats", "comment", "reply", "post", "upvote", "subscribe"),
}
#: What a draft may ask a post to carry (`media`), made by the hand of that
#: name; a `meme` by the studio's meme path (bin/studio --meme, hands/meme).
MEDIA_KINDS = ("image", "video", "meme")
# Hands that hold money: a draft reaches them only through the verbs named
# here (none for the wallet: a model never drafts a payment or a buy; none for
# hands/x402, whose search, contents and crawl pay from the wallet and whose
# fund converts it; none for hands/surplus, whose sweep bridges and pays), and
# an input runs only their read verbs. hands/giveaway (Tiny Drops, the
# `giveaway-pool` fence in docs/governance.md) takes `open`, a round checked
# against every GIVEAWAY_* cap by the hand, and `judge`, the best-reply pick
# of a tool-less turn (like `bounty pick`); who entered, the draw, the payout
# and the clawback are code's alone.
#: hands/rent spends only from the mind's rent_* intents (bin/lib/tick.py), never a draft's.
MONEY_OUTPUTS = {"wallet": (), "bounty": ("pick",), "x402": (), "surplus": (), "giveaway": ("open", "judge"),
                 "rent": ()}
MONEY_READS = {
    "wallet": ("address", "balance", "tiny", "ledger", "costs", "receipt", "receipts", "caps"),
    "bounty": ("list", "get", "announcements"),
    "x402": ("log",),
    "surplus": ("status", "log"),
    "giveaway": ("status", "announcements"),
    "rent": ("status", "list", "get", "humans"),
}
#: The verbs that move money, named so a change to MONEY_OUTPUTS above can
#: never let one through: `pay`, `swap`, `bridge`, `x402` (fetch), and
#: `buy-tiny`, which only the pinned tiny-buy job runs (bin/tiny-buy); and
#: hands/x402's paid requests and its top-up (the pinned x402-fund job's),
#: and hands/surplus's sweep (the pinned surplus-sweep job's); and
#: hands/giveaway's entries, draw, settle and clawback, which only its pinned
#: job runs: no draft adds anyone to a round, picks the drawn winners or pays.
#: The mind reaches `search` and `contents` only through its capped
#: `web_search` and `read_page` intents (bin/lib/tick.py).
NEVER_OUTPUTS = {"wallet": ("pay", "swap", "bridge", "x402", "buy-tiny"), "bounty": ("pay", "pay-due"),
                 "x402": ("search", "contents", "crawl", "fund"), "surplus": ("sweep",),
                 "giveaway": ("entries", "draw", "settle", "clawback"),
                 "rent": ("post", "accept", "review", "message", "poll", "cancel")}
#: Hands that hold secrets: an input runs only these verbs of theirs, so no
#: playbook (which Teeny writes) can pull a password into a model's prompt.
SECRET_READS = {"keychain": ("list",), "deliveries": ("list",)}
MAX_INPUTS = 8
#: How a playbook runs: `act` is bin/act's tool-less draft and its hand
#: (the default); `native` is an OpenClaw agent turn of its own, with a shell
#: that teeny-guardrails holds to the playbook's inputs and its one acting
#: hand (docs/native-playbooks.md).
RUNS = ("act", "native")
#: The acting hands a native playbook may use, each with the verbs allowed.
#: Only hands that run the guard, their own caps and DRY_RUN inside
#: themselves belong here (hands/x publish, hands/moltbook actions): bin/act's
#: own guard pass before a `hand:` output does not exist in a native turn.
#: Mirrored in core/src/playbooks/native.ts; a test compares the two.
NATIVE_HANDS = {"x": ("post", "reply", "like"), "moltbook": ("post", "comment")}
#: Playbooks bin/act holds to the studio's switch (bin/lib/studio_switch.py
#: REPLACED and VETOED): a native turn would run them whatever STUDIO says.
STUDIO_HELD = ("x-quote", "morning", "take", "show", "shiplog", "growth", "brief", "peer-quote")
#: The hand that makes each kind of media a native post may carry.
NATIVE_MEDIA = ("image", "video")


class PlaybookError(Exception):
    pass


def guard_surfaces() -> tuple[str, ...]:
    """The guard's own surface list (hands/guard holds.SURFACES), so a
    playbook cannot name a surface the guard would refuse at the action."""
    lib = Path(__file__).resolve().parents[2] / "hands" / "lib"
    if str(lib) not in sys.path:
        sys.path.insert(0, str(lib))
    from teeny_hands.guard.holds import SURFACES

    return tuple(SURFACES)


#: An input that runs a data job Teeny wrote (docs/roadmap.md, A17;
#: bin/lib/datajob.py): `datajob:<name>` runs brain/datajobs/<name>.py in its
#: jail, fed the inputs before it, and its JSON is the input.
DATAJOB = "datajob:"


def _datajob_argv(run: str, where: str, brain: Path) -> list[str]:
    name = run[len(DATAJOB):]
    if not NAME.fullmatch(name):
        raise PlaybookError(f"{where}: a data job input is datajob:<name>, got {run!r}")
    if not (brain / "datajobs" / f"{name}.py").is_file():
        raise PlaybookError(f"{where}: no data job datajobs/{name}.py")
    return ["datajob", name]


def _hand_argv(run: str, where: str, hands_dir: Path | None) -> list[str]:
    try:
        argv = shlex.split(run)
    except ValueError as exc:
        raise PlaybookError(f"{where}: {exc}") from None
    if not argv or not re.fullmatch(r"hands/[a-z0-9][a-z0-9-]*", argv[0]):
        raise PlaybookError(f"{where}: an input runs a hand (hands/<name> ...), got {run!r}")
    if hands_dir is not None and not (hands_dir / argv[0].split("/", 1)[1]).is_file():
        raise PlaybookError(f"{where}: no hand {argv[0]!r}")
    reads = MONEY_READS.get(argv[0].split("/", 1)[1]) or SECRET_READS.get(argv[0].split("/", 1)[1])
    if reads is not None and (len(argv) < 2 or argv[1] not in reads):
        raise PlaybookError(f"{where}: an input runs only a read verb of {argv[0]} ({', '.join(reads)})")
    return argv


def load(brain: Path, name: str, hands_dir: Path | None = None) -> dict:
    if not NAME.fullmatch(name):
        raise PlaybookError(f"bad playbook name {name!r}")
    path = brain / "playbooks" / f"{name}.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PlaybookError(f"{path}: {exc.strerror}") from None
    parts = text.split("+++", 2)
    if len(parts) != 3 or parts[0].strip():
        raise PlaybookError(f"{path}: must start with a +++ TOML front matter +++ block")
    try:
        meta = tomllib.loads(parts[1])
    except tomllib.TOMLDecodeError as exc:
        raise PlaybookError(f"{path}: {exc}") from None
    prompt = parts[2].strip()
    if not prompt:
        raise PlaybookError(f"{path}: the prompt is empty")

    extra = set(meta) - {"description", "output", "surface", "max_per_day", "inputs", "media", "nudge",
                       "skills", "run", "max_per_run"}
    if extra:
        raise PlaybookError(f"{path}: unknown keys: {', '.join(sorted(extra))}")
    description = meta.get("description")
    if not isinstance(description, str) or not description.strip():
        raise PlaybookError(f"{path}: needs a description")

    output = meta.get("output")
    if not isinstance(output, str):
        raise PlaybookError(f"{path}: needs an output")
    if output.startswith("hand:"):
        argv = output[len("hand:"):].split()
        if len(argv) != 2 or not all(NAME.fullmatch(a) for a in argv):
            raise PlaybookError(f"{path}: output hand:<name> <verb>, got {output!r}")
        if argv[0] in NOT_OUTPUTS:
            raise PlaybookError(f"{path}: hands/{argv[0]} cannot be an output")
        if argv[0] in VERB_OUTPUTS and argv[1] not in VERB_OUTPUTS[argv[0]]:
            allowed = ", ".join(VERB_OUTPUTS[argv[0]])
            raise PlaybookError(f"{path}: hands/{argv[0]} {argv[1]} cannot be an output (it may take: {allowed})")
        if argv[1] in NEVER_OUTPUTS.get(argv[0], ()):
            raise PlaybookError(f"{path}: hands/{argv[0]} {argv[1]} moves money and is never a playbook's output")
        if argv[0] in MONEY_OUTPUTS and argv[1] not in MONEY_OUTPUTS[argv[0]]:
            allowed = ", ".join(MONEY_OUTPUTS[argv[0]]) or "nothing"
            raise PlaybookError(f"{path}: hands/{argv[0]} {argv[1]} cannot be an output (it may take: {allowed})")
        if hands_dir is not None and not (hands_dir / argv[0]).is_file():
            raise PlaybookError(f"{path}: no hand hands/{argv[0]}")
    elif output not in SIMPLE_OUTPUTS:
        raise PlaybookError(f"{path}: output is one of {', '.join(SIMPLE_OUTPUTS)} or hand:<name> <verb>, got {output!r}")

    surface = meta.get("surface", "x")
    surfaces = guard_surfaces()
    if not isinstance(surface, str) or surface not in surfaces:
        raise PlaybookError(f"{path}: surface is one of {', '.join(surfaces)}, got {surface!r}")

    max_per_day = meta.get("max_per_day", 1)
    if not isinstance(max_per_day, int) or isinstance(max_per_day, bool) or not 1 <= max_per_day <= 100:
        raise PlaybookError(f"{path}: max_per_day is a whole number from 1 to 100")

    inputs = meta.get("inputs", [])
    if not isinstance(inputs, list) or len(inputs) > MAX_INPUTS:
        raise PlaybookError(f"{path}: inputs is a list of at most {MAX_INPUTS} [[inputs]] tables")
    parsed = []
    for i, entry in enumerate(inputs):
        where = f"{path}: inputs[{i}]"
        if (not isinstance(entry, dict) or set(entry) - {"name", "run", "required", "optional"}
                or not isinstance(entry.get("run"), str)):
            raise PlaybookError(f"{where}: an input is {{name, run, required?, optional?}}")
        if not isinstance(entry.get("required", False), bool):
            raise PlaybookError(f"{where}: required is true or false")
        if not isinstance(entry.get("optional", False), bool):
            raise PlaybookError(f"{where}: optional is true or false")
        if entry.get("optional") and entry.get("required"):
            raise PlaybookError(f"{where}: an input is optional or required, not both")
        input_name = entry.get("name", f"input-{i}")
        if not isinstance(input_name, str) or not NAME.fullmatch(input_name):
            raise PlaybookError(f"{where}: name must be lowercase letters, digits and dashes")
        parsed.append(
            {
                "name": input_name,
                "argv": _datajob_argv(entry["run"], where, brain) if entry["run"].startswith(DATAJOB)
                else _hand_argv(entry["run"], where, hands_dir),
                "required": entry.get("required", False),
                "optional": entry.get("optional", False),
            }
        )

    media = meta.get("media", [])
    if not isinstance(media, list) or not all(m in MEDIA_KINDS for m in media) or len(set(media)) != len(media):
        raise PlaybookError(f"{path}: media is a list of {', '.join(MEDIA_KINDS)}")
    if media and not (output == "post" or output.startswith("hand:")):
        raise PlaybookError(f"{path}: media goes with a post or a hand: output only")

    nudge = meta.get("nudge", False)
    if not isinstance(nudge, bool):
        raise PlaybookError(f"{path}: nudge is true or false")
    if nudge and output not in NUDGE_OUTPUTS:
        raise PlaybookError(f"{path}: a nudge goes to the mind, which can only {', '.join(NUDGE_OUTPUTS)}; not {output!r}")

    skills = meta.get("skills", [])
    if (not isinstance(skills, list) or not all(isinstance(k, str) and NAME.fullmatch(k) for k in skills)
            or len(set(skills)) != len(skills)):
        raise PlaybookError(f"{path}: skills is a list of distinct skill names (brain/skills/<name>/)")
    for skill in skills:
        try:
            body = (brain / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
        except OSError:
            raise PlaybookError(f"{path}: no skill brain/skills/{skill}/SKILL.md") from None
        prompt += "\n\n" + _skill_body(body)

    run = meta.get("run", "act")
    if run not in RUNS:
        raise PlaybookError(f"{path}: run is one of {', '.join(RUNS)}, got {run!r}")
    max_per_run = meta.get("max_per_run", 1)
    if not isinstance(max_per_run, int) or isinstance(max_per_run, bool) or not 1 <= max_per_run <= max_per_day:
        raise PlaybookError(f"{path}: max_per_run is a whole number from 1 to max_per_day")
    if run == "native":
        _check_native(path, name, output, nudge, media, parsed)

    return {
        "name": name,
        "run": run,
        "max_per_run": max_per_run,
        "nudge": nudge,
        "description": description.strip(),
        "media": media,
        "output": output,
        "surface": surface,
        "max_per_day": max_per_day,
        "inputs": parsed,
        "prompt": prompt,
    }


def _check_native(path: Path, name: str, output: str, nudge: bool, media: list, inputs: list) -> None:
    """What a playbook that runs natively may be: its one acting hand must be
    one that guards inside itself, and it needs nothing a shell cannot run."""
    if nudge:
        raise PlaybookError(f"{path}: a nudge goes to the mind and cannot run natively")
    if name in STUDIO_HELD:
        raise PlaybookError(f"{path}: bin/act holds {name} to the studio's switch (STUDIO), which a native turn would not")
    if output.startswith("hand:"):
        hand, verb = output[len("hand:"):].split()
    else:
        hand, verb = {"post": ("x", "post"), "reply": ("x", "reply"), "like": ("x", "like")}.get(output, ("", ""))
    if output != "none" and verb not in NATIVE_HANDS.get(hand, ()):
        native = "; ".join(h + " " + "/".join(v) for h, v in NATIVE_HANDS.items())
        raise PlaybookError(f"{path}: hands/{hand or output} {verb} cannot run natively (the native hands: {native})")
    if any(m not in NATIVE_MEDIA for m in media):
        raise PlaybookError(f"{path}: a native playbook's media is image and/or video, not meme")
    for entry in inputs:
        if entry["argv"][0] == "datajob":
            raise PlaybookError(f"{path}: a data job input cannot run natively (the shell runs hands only)")


def _skill_body(text: str) -> str:
    """A skill's text without its `---` front matter (that is for an index)."""
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            text = text[end + 5:]
    return text.strip()


#: What a nudged playbook may ask of the mind: the outputs bin/tick's
#: intents cover (post_x, reply_x, like_x, or just a thought).
NUDGE_OUTPUTS = ("post", "reply", "like", "none")


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 4):
        print("usage: playbook.py BRAIN NAME [HANDS_DIR]", file=sys.stderr)
        return 2
    try:
        book = load(Path(argv[1]), argv[2], Path(argv[3]) if len(argv) == 4 else None)
    except PlaybookError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(json.dumps(book))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
