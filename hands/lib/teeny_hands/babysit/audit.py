"""One pull request, read end to end into findings and a verdict.

A finding is `{rule, severity, where}` and sometimes a `detail` that is
always the babysitter's own words (a rule name, a path, a check's name),
never the pull request's. The severities:

  block     never merged by the babysitter, approved or not
  fail      broken now: a red check, a conflict, changes requested
  operator  merged only with an operator's approval of the current head
  wait      not yet: a check is running, a draft, GitHub still computing
  note      in the report, changes nothing

The verdict is the first that holds, in this order:

  blocked         a block finding
  failing         a fail finding
  needs_operator  an operator finding and no operator approved this head
  needs_review    nobody trusted (an operator or a maintainer, never the
                  author and never Teeny) approved this head, and it is
                  not a self-merge candidate (below)
  waiting         a wait finding
  ready           the babysitter may merge it (`actions.merge`)

Every merge needs a person's approval of the exact head it merges: the
babysitter is the hand on the button (L4, "a person signs off the risky
steps"), never the one who decides the change is good.

A pull request from a teeny/frozen-* branch (policy.FROZEN_BRANCH: a change
of Teeny's to frozen paths, sent to a person as a draft) is `frozen_branch`,
a block, whoever approved it, and never a self-merge candidate: the
babysitter never merges it and its agent never works it. A person lands it.

One exception, the self-merge path (`self-merge` at L5 in
evals/autonomy.toml; the operator's decision of 2026-11-15, "if the
internal babysitter checks out, we merge"). With BABYSIT_SELF_MERGE=1, a
pull request on tiny-terminal/brain whose author is GITHUB_USER (tier teeny),
whose head branch is teeny/gen-<n>[-c<i>] on the same repository, skips
`needs_review`: the `teeny/eval` commit status on its exact head, set by
Teeny or an operator, stands in for the approval. A missing or untrusted
one is a wait (`eval_missing`, `eval_untrusted`), a pending one a wait and
a failed one a fail (the ordinary check rules). Nothing else changes: a
block, fail or operator finding stops it exactly as before, so a frozen
path, a sensitive path or an injection in Teeny's own diff still needs the
operator. `self_merge` in the answer says a ready verdict came this way.

With BABYSIT_SELF_MERGE_ALL=1 as well (the operator's decision of
2026-11-22, every self-change by a pull request that merges itself on green
CI), the candidate is Teeny's own pull request from any teeny/<slug> branch
(policy.TEENY_BRANCH) of tiny-terminal/brain itself, and the stand-in for the
approval is CI rather than teeny/eval (`gate` "checks" in the answer): every
check in policy.REQUIRED_CHECKS on the head, green. One missing is a wait
(`required_check_missing`), one running the ordinary wait, one finished any
other way (skipped, neutral, cancelled, red) a fail
(`required_check_not_green`); any other red check, teeny/eval's included,
still fails. Every block, fail and operator finding stops it as before, and
two more: `recently_rolled_back` (operator), a path a bad deploy changed in
the last day (rollback.py), and `outside_the_jail` (operator), any path
outside brain/, docs/ and home/ (policy.JAILED_PATHS). A hand, a hand's
tests, the site or anything else there runs outside the mind's jail, as the
spine's user, with secrets/ in reach; Teeny may write it, a person merges it.

With BABYSIT_EVAL_AFFECTED=1 (default off), such a candidate that touches
brain/ is measured first (evalgate.py): `eval_regressed` (fail) when the
targeted eval of its head says regressed, `eval_unmeasured` and
`eval_inconclusive` (operator) when tasks reach it and no verdict passed,
`eval_unmeasurable` and `eval_passed` notes otherwise. `eval_affected` in
the answer carries the counts and the verdict.

The babysitter's agent (the operator's decision of 2026-11-24, "full ability
to babysit ... and merge or close the PRs if everything is green"; on with
BABYSIT_SELF_MERGE_ALL, BABYSIT_SITTER=0 off) reads each such candidate, and
its `merge` at the exact head (the ledger) is needed besides the checks:
`sitter_pending` waits without one, unless an operator approved the head.
More waits: `open_threads`, an unresolved review thread of a review bot
or a trusted person, `threads_unreadable`, and `thread_unsettled`, one the
agent's answer resolved that may have to be reopened (sitter.unsettled). With it on, these are notes
on a candidate rather than the operator's: `too_large`, `removes_test`,
`unreadable_diff` (once the file's content at the head was read and scanned;
the operator's when it could not be), `lexicon`, an injection in somebody's
comment or review (a comment is not what merges, and anybody may leave one),
and one in a commit message of Teeny's (ordinary ones read as such, and a
pushed one cannot be reworded; bidi and tag characters block). What the
agent's `merge` never stands in for: `outside_the_jail` stays the operator's
(the agent reads a diff, it is not a person signing off code that holds
keys), and `module_shadow` (operator) says why a file there is worse still.
The agent still fixes, rebases and answers threads on such a pull request;
an operator's approval of its head is what merges it.
"""

from __future__ import annotations

import sys
from typing import Any, Callable

from .. import hand
from ..gh import reads as gh_reads
from ..gh import secretscan
from ..gh.client import GitHubError, user
from . import evalgate, injection, ledger, policy, rollback, sitter, threads
from .api import PullsApi

Json = dict[str, Any]

SEVERITIES = ("block", "fail", "operator", "wait", "note")
VERDICTS = ("blocked", "failing", "needs_operator", "needs_review", "waiting", "ready")

DEFAULT_MAX_FILES = 100
DEFAULT_MAX_LINES = 3000


def _screen(text: str) -> Any:
    """The guard's lexical screen, inbound reading (imported by name, so a
    test can stand in). No model and no hold row: the babysitter keeps its
    own ledger."""
    from ..guard.screen import INBOUND, screen_text

    return screen_text(text, INBOUND)


class _Audit:
    def __init__(self, repo: str, number: int, api: PullsApi) -> None:
        self.owner, self.name, self.repo = policy.watched(repo)
        self.number = number
        self.api = api
        self.findings: list[Json] = []
        self.injections: list[Json] = []
        self._roles: dict[str, str | None] = {}

    # --- helpers -----------------------------------------------------------------------

    def add(self, rule: str, severity: str, where: str, detail: str | None = None) -> None:
        assert severity in SEVERITIES
        finding = {"rule": rule, "severity": severity, "where": where}
        if detail:
            finding["detail"] = detail
        if finding not in self.findings:
            self.findings.append(finding)

    def where(self, path: str) -> str:
        """`path` as a finding may name it (injection.place)."""
        return injection.place(path)

    def role(self, login: str) -> str | None:
        if login not in self._roles:
            self._roles[login] = self.api.permission(self.owner, self.name, login)
        return self._roles[login]

    def tier(self, login: str | None) -> str:
        return policy.tier(login, self.role)

    def injected(self, hits: list[injection.Hit], who: str | None, who_tier: str, severity: Callable[[str], str]) -> None:
        for hit in hits:
            self.injections.append({**hit.as_dict(), "who": who, "tier": who_tier})
            self.add(f"injection:{hit.rule}", severity(hit.rule), hit.where)

    # --- the reads ------------------------------------------------------------------------

    def run(self) -> Json:
        pr = self.api.pull(self.owner, self.name, self.number)
        if pr is None:
            raise hand.Refused(f"{self.repo} has no pull request {self.number}", rule="not_found")
        self.pr = pr
        self.author = pr.get("user")
        self.author_tier = self.tier(self.author)
        self.head_sha = pr.get("head_sha")
        # What stands in for a person's approval of a self-merge candidate:
        # teeny/eval (an evolve PR), or the required checks (every teeny/
        # PR, BABYSIT_SELF_MERGE_ALL). None for everyone else.
        self.gate = "checks" if self._is_self_change() else "eval" if self._is_evolve_pr() else None
        self.evolve = self.gate is not None
        # A candidate the babysitter's agent reads (sitter.py).
        self.sitter = self.gate == "checks" and policy.sitter_on()
        self.threads: list[Json] = []
        self.eval_state: str | None = None
        self.eval_affected: Json | None = None
        if pr.get("state") != "open":
            return self._answer(closed=True)

        self._prose()
        files, files_cut = self.api.files(self.owner, self.name, self.number)
        self._files(files, files_cut)
        commits, commits_cut = self.api.commits(self.owner, self.name, self.number)
        self._commits(commits, commits_cut)
        self._conversation()
        self._shape()
        self._checks()
        if self.gate == "checks":
            self._eval_affected(files)
        if self.sitter:
            self._threads()
        reviews = self.api.reviews(self.owner, self.name, self.number)
        return self._answer(reviews=reviews)

    def _is_evolve_pr(self) -> bool:
        """A self-merge candidate: the switch on, tiny-terminal/brain, Teeny's
        own pull request from a teeny/gen-* branch of the same repository."""
        pr = self.pr
        return (policy.self_merge_on() and policy.is_brain(self.repo) and self.author_tier == policy.TEENY
                and bool(pr.get("head_repo")) and pr.get("head_repo") == pr.get("base_repo")
                and policy.is_evolve_branch(pr.get("head_ref")))

    def _is_self_change(self) -> bool:
        """A self-merge candidate on the required checks: BABYSIT_SELF_MERGE_ALL
        (and BABYSIT_SELF_MERGE) on, tiny-terminal/brain, Teeny's own pull
        request from any teeny/ branch of the same repository."""
        pr = self.pr
        return (policy.self_merge_all_on() and policy.is_brain(self.repo) and self.author_tier == policy.TEENY
                and bool(pr.get("head_repo")) and pr.get("head_repo") == pr.get("base_repo")
                and policy.is_teeny_branch(pr.get("head_ref")) and not policy.is_frozen_branch(pr.get("head_ref")))

    def _judgement(self) -> str:
        """The severity of what a reviewer weighs rather than a fence holds."""
        return "note" if self.sitter else "operator"

    def _threads(self) -> None:
        if sitter.unsettled(self.repo, self.number):
            # It reads as resolved until it is reopened, so nothing below sees it.
            self.add("thread_unsettled", "wait", "threads", "a resolve or a reopen is not seen through")
        try:
            self.threads, cut = threads.unresolved(self.api.gh, self.owner, self.name, self.number, self.tier)
        except hand.HandError:
            self.add("threads_unreadable", "wait", "threads")
            return
        if self.threads or cut:
            self.add("open_threads", "wait", "threads", f"{len(self.threads)} unresolved")

    def _prose_severity(self, rule: str) -> str:
        if self.author_tier == policy.STRANGER:
            return "block"
        return "operator"

    def _prose(self) -> None:
        """The words on the pull request itself, by its author."""
        for where, text in (("title", self.pr.get("title")), ("body", self.pr.get("body")),
                            ("branch", self.pr.get("head_ref"))):
            if not isinstance(text, str) or not text:
                continue
            # CodeRabbit appends its release notes to the body between its
            # markers; on tiny-terminal/brain those markers alone are spared
            # `hidden_comment`, by content (the author wrote the body).
            markers = injection.BODY_MARKERS if where == "body" and policy.is_brain(self.repo) else None
            self.injected(injection.scan(text, where, markers=markers), self.author, self.author_tier,
                          self._prose_severity)
            if where != "branch":
                found = _screen(text)
                if found is not None:
                    # A judged match (lexicon.JUDGED_TERMS: a bare kill,
                    # bullet or gun word) means nothing held on sight was in
                    # the text; the guard sends that to its judge rather than
                    # holding it, and the babysitter has no judge, so it is a
                    # note. "kill you", "rifle" and the rest stay operator.
                    self.add("lexicon", "note" if found.judged else self._judgement(), where, found.category)

    def _diff_severity(self, rule: str) -> str:
        if rule in injection.ALWAYS_HOSTILE:
            return "block"
        return {policy.STRANGER: "block", policy.TEENY: "operator"}.get(self.author_tier, "note")

    def _files(self, files: list[Json], cut: bool) -> None:
        max_files = hand.number("BABYSIT_MAX_FILES", DEFAULT_MAX_FILES, 1, 3000)
        max_lines = hand.number("BABYSIT_MAX_LINES", DEFAULT_MAX_LINES, 1, 100_000)
        lines = sum(int(f.get("additions") or 0) + int(f.get("deletions") or 0) for f in files)
        if cut or len(files) > max_files or lines > max_lines:
            # A list GitHub cut hides paths, and the path rules below need them all.
            self.add("too_large", "operator" if cut else self._judgement(), "diff", f"{len(files)} files, {lines} lines")
        if not files:
            self.add("empty_diff", "wait", "diff")
        frozen = policy.frozen_checker(self._frozen_list()) if policy.is_brain(self.repo) else None
        # A self-merge candidate touching what a bad deploy changed waits for
        # the operator for a day (rollback.py), on either gate.
        self.rolled_back = rollback.blocked_places() if self.evolve else set()
        if self.evolve and rollback.holds_everything():
            self.add("recently_rolled_back", "operator", "diff",
                     "a deploy looks bad and its changed paths are not all known yet")
        for f in files:
            raw = str(f.get("filename") or "")
            path = self.where(raw)
            status = f.get("status")
            names = [raw] + ([str(f["previous_filename"])] if f.get("previous_filename") else [])
            for name in names:
                if self.where(name) != name:
                    self.add("odd_path", "block" if self.author_tier == policy.STRANGER else "operator",
                             self.where(name), "a filename that is not a plain path")
                self._path(name, status, frozen)
            patch = f.get("patch")
            if patch is None:
                if status != "removed" and (self.sitter or f.get("additions") or f.get("deletions") or status == "added"):
                    read = self.sitter and self._whole_file(raw, path)
                    self.add("unreadable_diff", "note" if read else "operator", path,
                             "binary or too large for GitHub to show")
                continue
            added = "\n".join(line[1:] for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
            secret = secretscan.content_finding(path, added)
            if secret is not None:
                self.add("secret", "block", path, secret.rule)
            self.injected(injection.scan(added, f"diff:{path}", prose=False), self.author, self.author_tier,
                          self._diff_severity)

    def _whole_file(self, raw: str, path: str) -> bool:
        """A changed file whose patch GitHub left out, read whole at the head
        and scanned as added lines are. False when it could not be read."""
        try:
            data = self.api.content_at(self.owner, self.name, raw, str(self.head_sha))
        except hand.HandError:
            return False
        if data is None:
            return False
        text = data.decode("utf-8", "replace")
        if b"\0" in data:  # binary: its text, as a push reads it, for secrets alone
            text += "\n" + data.replace(b"\0", b"").decode("utf-8", "replace")
        secret = secretscan.content_finding(path, text)
        if secret is not None:
            self.add("secret", "block", path, secret.rule)
        severity = self._diff_severity
        hits = injection.scan(text, f"diff:{path}", prose=False)
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            # Not text: a picture's bytes can spell a control character by
            # chance, so one found here is the operator's to look at, and the
            # phrases are noise.
            hits = [h for h in hits if h.rule in injection.ALWAYS_HOSTILE]
            severity = lambda rule: "operator"  # noqa: E731
        self.injected(hits, self.author, self.author_tier, severity)
        return True

    def _frozen_list(self) -> str | None:
        try:
            return self.api.text_file(self.owner, self.name, "evals/frozen.txt")
        except hand.HandError:
            return None

    def _path(self, raw: str, status: Any, frozen: Callable[[str], str | None] | None) -> None:
        path = self.where(raw)
        stranger = self.author_tier == policy.STRANGER
        secret = secretscan.path_finding(raw)
        if secret is not None and status != "removed":
            self.add("secret_path", "block", path, secret.rule)
        what = policy.sensitive(raw)
        if what is not None:
            fork = self.pr.get("head_repo") and self.pr.get("head_repo") != self.pr.get("base_repo")
            self.add("sensitive", "block" if stranger and fork and raw.startswith(".github/") else "operator",
                     path, what)
        if policy.is_test_removal(raw, status):
            self.add("removes_test", self._judgement(), path)
        if path in self.rolled_back:
            self.add("recently_rolled_back", "operator", path)
        if self.sitter and status != "removed" and policy.module_shadow(raw):
            self.add("module_shadow", "operator", path, "would be imported in place of another module")
        # With the agent on as well as off: its `merge` is a model's reading,
        # and code outside the jail runs with every key in reach.
        if self.gate == "checks" and policy.outside_the_jail(raw):
            self.add("outside_the_jail", "operator", path, "runs outside the mind's jail: a person merges it")
        if frozen is not None:
            pattern = frozen(raw)
            if pattern is not None:
                # Teeny never sends a diff to a frozen path (docs/governance.md,
                # frozen-paths); only the operator merges one.
                severity = "block" if self.author_tier in (policy.TEENY, policy.STRANGER) else "operator"
                self.add("frozen", severity, path, pattern)
        if policy.is_brain(self.repo) and stranger and policy.prompt_surface(raw):
            self.add("prompt_surface", "block", path)
        if policy.is_diary(self.repo):
            self._diary_path(raw, path, status)

    def _diary_path(self, raw: str, path: str, status: Any) -> None:
        if not policy.any_match(raw, policy.DIARY_LAYOUT):
            self.add("diary_layout", "block", path, "not a file the diary has")
        elif policy.any_match(raw, policy.DIARY_APPEND_ONLY):
            if status in ("modified", "removed", "renamed", "changed"):
                self.add("diary_history", "block", path, "written once; an edit breaks every later hash")
            else:
                self.add("diary_data", "operator", path, "bin/receipts writes it, not a pull request")
        elif policy.any_match(raw, policy.DIARY_DATA):
            self.add("diary_data", "operator", path, "bin/receipts writes it, not a pull request")
        elif policy.any_match(raw, policy.DIARY_VERIFIER):
            self.add("diary_verifier", "operator", path, "what makes the receipts checkable")

    def _commits(self, commits: list[Json], cut: bool) -> None:
        if cut:
            self.add("too_many_commits", "operator", "commits")
        unverified = 0
        for c in commits:
            sha = str(c.get("sha") or "")[:12]
            who = c.get("author") or self.author
            who_tier = self.tier(who) if who != self.author else self.author_tier
            self.injected(injection.scan(c.get("message") or "", f"commit:{sha}"), who, who_tier,
                          lambda rule, t=who_tier: self._message_severity(rule, t))
            secret = secretscan.content_finding(f"commit:{sha}", c.get("message") or "")
            if secret is not None:
                self.add("secret", "block", f"commit:{sha}", secret.rule)
            if not c.get("verified"):
                unverified += 1
            if who and who != self.author and who_tier == policy.STRANGER:
                self.add("foreign_commit", "operator", f"commit:{sha}", "a commit by someone untrusted")
        if unverified:
            self.add("unsigned_commits", "note", "commits", f"{unverified} without a verified signature")

    def _message_severity(self, rule: str, who_tier: str) -> str:
        if who_tier == policy.STRANGER or (self.sitter and rule in injection.ALWAYS_HOSTILE):
            return "block"
        return "note" if self.sitter and who_tier == policy.TEENY else "operator"

    def _conversation(self) -> None:
        """Comments and review comments, by anyone. Trusted people's words are
        theirs to write; anyone else's are read for a try at the reviewer."""
        for c in self.api.comments(self.owner, self.name, self.number):
            who = c.get("user")
            who_tier = self.tier(who)
            if who_tier in policy.TRUSTED:
                continue
            where = f"{c.get('kind')}:{c.get('id')}"
            self.injected(injection.scan(c.get("body") or "", where, markers=self._markers(who)), who, who_tier,
                          lambda rule: self._judgement())

    def _markers(self, who: str | None) -> Any:
        """The hidden comments `who` may leave without a `hidden_comment`
        finding: on tiny-terminal/brain, each review tool's own markers in
        comments and reviews by the login that tool posts as (PR-Agent's
        workflow, CodeRabbit, Greptile), and no one else's. A content
        exemption, not trust: the author is still a stranger and every
        other rule still reads it."""
        if not policy.is_brain(self.repo):
            return None
        return {
            policy.PR_AGENT_LOGIN: injection.PR_AGENT_MARKERS,
            policy.CODERABBIT_LOGIN: injection.CODERABBIT_MARKERS,
            policy.GREPTILE_LOGIN: injection.GREPTILE_MARKERS,
        }.get(who or "")

    def _shape(self) -> None:
        pr = self.pr
        if policy.is_frozen_branch(pr.get("head_ref")):
            # A frozen-route draft (policy.FROZEN_BRANCH): never merged here,
            # whoever approved it. A person lands it from a branch of theirs.
            self.add("frozen_branch", "block", "pr", "a change to frozen paths, for a person to land by hand")
        if pr.get("draft"):
            self.add("draft", "wait", "pr")
        if pr.get("head_repo") and pr.get("head_repo") != pr.get("base_repo"):
            self.add("from_fork", "note", "pr", str(pr.get("head_repo")))
        if self.author_tier == policy.STRANGER:
            self.add("stranger", "note", "pr", "the author cannot write to this repository")
        mergeable, state = pr.get("mergeable"), pr.get("mergeable_state")
        if mergeable is False or state == "dirty":
            self.add("conflict", "fail", "pr")
        elif mergeable is None:
            self.add("mergeability_unknown", "wait", "pr")
        elif state == "behind":
            self.add("behind_base", "wait", "pr")

    def _checks(self) -> None:
        if not self.head_sha:
            self.add("no_head", "wait", "pr")
            return
        runs = self.api.check_runs(self.owner, self.name, self.head_sha)
        status = self.api.status(self.owner, self.name, self.head_sha)
        red = sorted({str(r["name"]) for r in runs if r.get("conclusion") in gh_reads.RED}
                     | {str(s["context"]) for s in status["statuses"] if s.get("state") in ("failure", "error")})
        pending = sorted({str(r["name"]) for r in runs if r.get("status") != "completed"}
                         | {str(s["context"]) for s in status["statuses"] if s.get("state") == "pending"})
        for name in red:
            self.add("check_red", "fail", f"check:{name}")
        for name in pending:
            self.add("check_pending", "wait", f"check:{name}")
        if not runs and not status["statuses"]:
            self.add("no_checks", "wait", "checks", "nothing has checked this head yet")
        if self.gate == "eval":
            self._eval(status["statuses"])
        elif self.gate == "checks":
            self._required(runs)

    def _required(self, runs: list[Json]) -> None:
        """Every one of policy.REQUIRED_CHECKS on the head, and green. One
        missing waits (it may not have started); one still running is
        already a wait (above); one that finished other than `success`
        (skipped, neutral, cancelled, red) fails: a check that did not run
        did not pass."""
        for name in policy.REQUIRED_CHECKS:
            found = [r for r in runs if r.get("name") == name]
            if not found:
                self.add("required_check_missing", "wait", f"check:{name}")
            elif all(r.get("status") == "completed" for r in found) and any(
                    r.get("conclusion") != "success" for r in found):
                self.add("required_check_not_green", "fail", f"check:{name}")

    def _eval(self, statuses: list[Json]) -> None:
        """teeny/eval on the head of a self-merge candidate. Its pending and
        failed states are already a wait and a fail (above)."""
        where = f"check:{policy.EVAL_CONTEXT}"
        found = [s for s in statuses if s.get("context") == policy.EVAL_CONTEXT]
        if not found:
            self.add("eval_missing", "wait", where, "no teeny/eval status on this head yet")
            return
        self.eval_state = str(found[0].get("state"))
        # The combined status names no creator: who set the newest teeny/eval
        # on this head comes from the statuses list. It must be that newest
        # one, in the same state the combined view shows, so an older trusted
        # status cannot vouch for a newer one someone else set.
        newest = self.api.status_creator(self.owner, self.name, self.head_sha, policy.EVAL_CONTEXT)
        if (newest is None or newest.get("state") != found[0].get("state")
                or self.tier(newest.get("creator")) not in (policy.TEENY, policy.OPERATOR)):
            self.add("eval_untrusted", "wait", where, "set by someone other than Teeny or an operator")

    # --- the verdict -----------------------------------------------------------------------

    def _eval_affected(self, files: list[Json]) -> None:
        """BABYSIT_EVAL_AFFECTED: the targeted eval of a self-change that
        touches brain/ (evalgate.py). Its findings are the audit's."""
        paths = [str(f.get(key)) for f in files for key in ("filename", "previous_filename") if f.get(key)]
        got = evalgate.judge(str(self.head_sha), paths)
        if got is None:
            return
        for rule, severity, where, detail in got.pop("findings"):
            self.add(rule, severity, where, detail)
        self.eval_affected = got

    def _reviews(self, reviews: list[Json]) -> tuple[list[str], list[str]]:
        """Who approved this head (trusted people other than the author and
        Teeny), and which trusted people's latest word is changes requested."""
        latest: dict[str, Json] = {}
        for r in reviews:
            who = r.get("user")
            if not who or r.get("state") not in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                continue
            latest[who] = r
            who_tier = self.tier(who)
            if who_tier not in policy.TRUSTED:
                self.injected(injection.scan(r.get("body") or "", f"review:{who}", markers=self._markers(who)),
                              who, who_tier,
                              lambda rule: self._judgement())
        approved, blocking = [], []
        for who, r in latest.items():
            if who.lower() in (str(self.author or "").lower(), user().lower()):
                continue
            if self.tier(who) not in policy.TRUSTED:
                continue
            if r.get("state") == "APPROVED" and r.get("commit_id") == self.head_sha:
                approved.append(who)
            elif r.get("state") == "CHANGES_REQUESTED":
                blocking.append(who)
        return sorted(approved), sorted(blocking)

    def _answer(self, reviews: list[Json] | None = None, closed: bool = False) -> Json:
        approved: list[str] = []
        self_merge = False
        if closed:
            verdict = "closed"
        else:
            approved, blocking = self._reviews(reviews or [])
            for who in blocking:
                self.add("changes_requested", "fail", f"review:{who}")
            by_operator = [who for who in approved if self.tier(who) == policy.OPERATOR]
            if self.sitter and not by_operator and ledger.sitter_decision(
                    self.repo, self.number, self.head_sha) != "merge":
                self.add("sitter_pending", "wait", "pr", "the babysitter's agent has not said merge at this head")
            severities = {f["severity"] for f in self.findings}
            if "block" in severities:
                verdict = "blocked"
            elif "fail" in severities:
                verdict = "failing"
            elif "operator" in severities and not by_operator:
                verdict = "needs_operator"
            elif not approved and not self.evolve:
                verdict = "needs_review"
            elif "wait" in severities:
                verdict = "waiting"
            elif not approved and self.gate == "eval" and self.eval_state != "success":
                # An evolve candidate merges unapproved only on a passed
                # teeny/eval, whatever else its status says. A self-change
                # candidate got here on its required checks (`_required`).
                verdict = "needs_review"
            else:
                verdict = "ready"
                self_merge = not approved
        title_hit = any(f["where"] == "title" for f in self.findings)
        result: Json = {
            "repo": self.repo,
            "number": self.number,
            "state": self.pr.get("state"),
            "author": self.author,
            "tier": self.author_tier,
            "head_sha": self.head_sha,
            "base": self.pr.get("base"),
            # The title is a stranger's text: shown only when nothing in it
            # tried to talk to a model or tripped the screen.
            "title": None if title_hit else self.pr.get("title"),
            "verdict": verdict,
            "approved_by": approved,
            "self_merge": self_merge,
            "gate": self.gate if self_merge else None,
            "eval": self.eval_state,
            "eval_affected": self.eval_affected,
            "labels": [str(label) for label in self.pr.get("labels") or []],
            "findings": sorted(self.findings, key=lambda f: (SEVERITIES.index(f["severity"]), f["rule"], f["where"])),
            "sitter": self.sitter,
            "branch": self.pr.get("head_ref") if self.sitter else None,
            "open_threads": [[t["id"], t["last"]] for t in self.threads],
            "injections": len(self.injections),
            "html_url": self.pr.get("html_url"),
        }
        if title_hit:
            result["title_withheld"] = True
        result["audit_id"] = ledger.record_audit(result, self.injections)
        return result


def audit(repo: str, number: int, api: PullsApi | None = None) -> Json:
    """The audit of one pull request, recorded in the ledger. Reads only."""
    return _Audit(repo, number, api or PullsApi()).run()


#: What a call about one pull request may answer and only that pull request
#: is skipped for: gone, or out of the token's reach.
SKIP_STATUSES = (403, 404)


def skip(repo: str, number: Any, exc: Exception, api: PullsApi) -> Json | None:
    """One pull request's 403 or 404, logged and recorded (`skipped`, with
    the request that answered it), as its entry in the queue; None for any
    other error."""
    if isinstance(exc, GitHubError) and exc.status in SKIP_STATUSES:
        method, path, status = exc.method, exc.path, exc.status
    elif isinstance(exc, hand.Refused) and exc.detail.get("rule") == "not_found":
        # `pull` takes its 404 for no pull request.
        owner, name, _ = policy.watched(repo)
        method, path, status = "GET", api._p(owner, name, "pulls", str(number)), 404
    else:
        return None
    print(f"hands/babysit: skipped {repo}#{number}: {exc}", file=sys.stderr)
    ledger.record_action("skipped", repo, int(number), None, method=method, path=path, status=status)
    return {"repo": repo, "number": number, "error": str(exc), "skipped": f"{method} {path}"}


def queue(repo: str | None, max_results: int, api: PullsApi | None = None) -> Json:
    """The watched repositories' open pull requests, each audited. One pull
    request's error is its entry; the run fails only when every one failed."""
    api = api or PullsApi()
    targets = [policy.watched(repo)[2]] if repo else list(policy.repos())
    out = []
    skipped = []
    first: Exception | None = None
    for target in targets:
        owner, name, full = policy.watched(target)
        try:
            pulls = api.open_pulls(owner, name, max_results)
        except GitHubError as exc:
            # A repository with pull requests turned off (or gone) answers
            # 404 here. It has nothing to audit, and it must not stop the
            # sweep for every other repository.
            if exc.status != 404:
                raise
            skipped.append({"repo": full, "error": str(exc)})
            continue
        for pr in pulls:
            try:
                out.append(audit(full, int(pr["number"]), api))
            except (hand.Refused, hand.HandError) as exc:
                first = first or exc
                out.append(skip(full, pr.get("number"), exc, api)
                           or {"repo": full, "number": pr.get("number"), "error": str(exc)})
    if out and all("error" in a for a in out):
        said = f"every pull request failed ({len(out)}); the first: {first}"
        if isinstance(first, GitHubError):
            raise GitHubError(said, first.status, first.method, first.path)
        raise hand.HandError(said)
    order = {v: i for i, v in enumerate(VERDICTS)}
    out.sort(key=lambda a: (order.get(a.get("verdict"), len(order)), a.get("repo"), a.get("number") or 0))
    counts: dict[str, int] = {}
    for a in out:
        counts[a.get("verdict", "error")] = counts.get(a.get("verdict", "error"), 0) + 1
    result = {"repos": targets, "counts": counts, "pulls": out}
    if skipped:
        result["skipped"] = skipped
    return result
