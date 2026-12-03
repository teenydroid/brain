"""The GitHub REST client: the transport and the handful of calls Teeny uses.

Nothing that leaves this module names a URL, a header or the token. An error
says the method and path it asked (`GET /repos/o/r/pulls/12/files`), which
status GitHub answered and GitHub's own short message for it, never the host
or the query, because a query can carry what the model wrote and a header
carries the token; under `contents/` the file's path is cut too (a pull
request names it). urllib's exceptions are not chained either: their repr
names the URL.

The raw writes here run no rule. The only way to one is
`teeny_hands.gh.actions`, which runs the guard, the rules and DRY_RUN first.
"""

from __future__ import annotations

import base64
import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping, Sequence

from .. import hand

#: Where GitHub's API lives. `GITHUB_API_BASE` moves it (the tests' fake).
GITHUB_API_BASE = "https://api.github.com"
#: The account Teeny codes as.
DEFAULT_USER = "tiny-terminal"
#: The name that account had until I renamed it (#793). Anyone may claim it
#: now, so nothing here trusts it. It is only how my own ledgers spell the
#: repositories they recorded before the rename.
FORMER_USER = "teenydroid"
#: A row recorded from here on (2026-12-02 18:00 UTC) under the former name is
#: about whoever took it: the name was still unclaimed then.
RENAMED_AT = 1796234400.0
TIMEOUT_SECONDS = 30.0
_MESSAGE_CHARS = 200
#: The most of a job's log that is kept, and how many times that is read.
MAX_LOG_BYTES = 2 * 1024 * 1024
MAX_LOG_CHUNKS = 50

Json = dict[str, Any]

_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,99})$")
_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


def user() -> str:
    """The account Teeny codes as: `GITHUB_USER`, default tiny-terminal."""
    return (hand.setting("GITHUB_USER", DEFAULT_USER) or DEFAULT_USER).lstrip("@")


def split_repo(value: Any) -> tuple[str, str]:
    """OWNER/REPO, checked, so nothing but a repository can reach a path."""
    if not isinstance(value, str) or value.count("/") != 1:
        raise hand.HandError("a repository is OWNER/REPO")
    owner, name = value.split("/")
    if not _OWNER.match(owner) or not _NAME.match(name) or name in (".", "..") or name.endswith(".git"):
        raise hand.HandError(f"not a repository name: {value!r}")
    return owner, name


def current_slug(slug: str) -> str:
    """A repository my own ledgers recorded, by the name it has now. Only for
    records I wrote, never for a name GitHub or a person gives: the old login
    may be somebody else's by then."""
    owner, sep, name = slug.partition("/")
    return f"{DEFAULT_USER}/{name}" if sep and owner.lower() == FORMER_USER else slug


def recorded_slugs(slug: str) -> tuple[str, str]:
    """Both names my ledgers may have recorded `slug` under: now and before
    the rename. The same name twice for a repository that was not renamed."""
    owner, sep, name = slug.partition("/")
    renamed = sep and owner.lower() in (DEFAULT_USER, FORMER_USER)
    return (f"{DEFAULT_USER}/{name}", f"{FORMER_USER}/{name}") if renamed else (slug, slug)


def is_own(owner: str) -> bool:
    return owner.lower() == user().lower()


class GitHubError(hand.HandError):
    """A failed GitHub call. `status` is GitHub's HTTP status, or None when it
    was not reached or answered something unreadable. `method` and `path`
    are the request's (`where`), when one was sent."""

    def __init__(self, message: str, status: int | None = None, method: str | None = None,
                 path: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.method = method
        self.path = path


def where(path: str) -> str:
    """A request's path as an error may name it: no query or fragment, and
    nothing after a repository's `contents/` (not a repository named so)."""
    path = path.split("?", 1)[0].split("#", 1)[0]
    parts = path.split("/")
    if len(parts) > 5 and parts[1] == "repos" and parts[4] == "contents":
        return "/".join(parts[:5]) + "/…"
    return path


def _message(body: bytes) -> str | None:
    try:
        parsed = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None
    if isinstance(parsed, Mapping) and isinstance(parsed.get("message"), str) and parsed["message"].strip():
        return parsed["message"].strip()[:_MESSAGE_CHARS]
    return None


def _tail(response: Any) -> str:
    """The end of a log, where it says what failed: its last MAX_LOG_BYTES."""
    kept = b""
    for _ in range(MAX_LOG_CHUNKS):
        chunk = response.read(MAX_LOG_BYTES)
        if not chunk:
            break
        kept = (kept + chunk)[-MAX_LOG_BYTES:]
    else:
        if response.read(1):
            kept += b"\n[the log goes on: its end was not read]\n"
    return kept.decode("utf-8", "replace")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class GitHubApi:
    """A client for the slice of the GitHub REST API Teeny uses."""

    def __init__(self, base: str, token: str) -> None:
        self._base = base.rstrip("/")
        self._token = token

    def __repr__(self) -> str:
        return "GitHubApi()"

    @classmethod
    def from_settings(cls) -> "GitHubApi":
        return cls(hand.setting("GITHUB_API_BASE", GITHUB_API_BASE) or GITHUB_API_BASE, hand.require("GITHUB_TOKEN"))

    # --- transport ----------------------------------------------------------------------

    def call(self, method: str, path: str, query: Sequence[tuple[str, str]] = (), body: Any = None) -> Any:
        """One request; its JSON. A 404 raises with status 404 (callers that
        expect one catch it)."""
        url = self._base + path
        if query:
            url += "?" + urllib.parse.urlencode(list(query))
        headers = {
            "authorization": f"Bearer {self._token}",
            "accept": "application/vnd.github+json",
            "x-github-api-version": "2022-11-28",
            "user-agent": "teeny-hands-gh",
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["content-type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        failure: GitHubError | None = None
        text = b""
        asked = where(path)
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                text = response.read()
        except urllib.error.HTTPError as exc:
            try:
                error_body = exc.read()
            except OSError:
                error_body = b""
            message = _message(error_body)
            said = f"GitHub {method} {asked} answered {exc.code}"
            failure = GitHubError(f"{said}: {message}" if message else said, exc.code, method, asked)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            failure = GitHubError(
                f"could not reach GitHub for {method} {asked} ({type(getattr(exc, 'reason', exc)).__name__})",
                None, method, asked)
        if failure is not None:
            raise failure
        if not text:
            return {}
        try:
            return json.loads(text)
        except (ValueError, UnicodeDecodeError):
            raise GitHubError(f"GitHub sent something unreadable for {method} {asked}", None, method, asked) from None

    def _path(self, *parts: str) -> str:
        return "/" + "/".join(urllib.parse.quote(part, safe="") for part in parts)

    # --- reads ----------------------------------------------------------------------------

    def whoami(self) -> Json:
        me = self.call("GET", "/user")
        if not isinstance(me, Mapping) or not isinstance(me.get("login"), str):
            raise GitHubError("GitHub did not say who the token belongs to")
        return {"login": me["login"], "id": me.get("id"), "name": me.get("name"), "html_url": me.get("html_url")}

    def repo(self, owner: str, name: str) -> Json | None:
        try:
            got = self.call("GET", self._path("repos", owner, name))
        except GitHubError as error:
            if error.status == 404:
                return None
            raise
        return to_repo(got)

    def issues(self, owner: str, name: str, label: str | None, max_results: int) -> list[Json]:
        query = [("state", "open"), ("per_page", str(max_results))]
        if label:
            query.append(("labels", label))
        got = self.call("GET", self._path("repos", owner, name, "issues"), query)
        return [to_issue(item) for item in (got if isinstance(got, list) else []) if "pull_request" not in item]

    def pr(self, owner: str, name: str, number: int) -> Json | None:
        try:
            got = self.call("GET", self._path("repos", owner, name, "pulls", str(number)))
        except GitHubError as error:
            if error.status == 404:
                return None
            raise
        return to_pr(got)

    def pulls(self, owner: str, name: str, head: str, state: str = "all", max_results: int = 10,
              base: str | None = None) -> list[Json]:
        """The pull requests on owner/name from HEAD (`owner:branch`), into
        BASE when given, newest first."""
        query = [("head", head), ("state", state), ("per_page", str(max_results))]
        if base is not None:
            query.append(("base", base))
        got = self.call("GET", self._path("repos", owner, name, "pulls"), query)
        return [to_pr(item) for item in (got if isinstance(got, list) else []) if isinstance(item, Mapping)]

    def graphql(self, query: str, variables: Mapping[str, Any]) -> Json:
        """One GraphQL read; its `data`. An answer with errors raises, naming
        none of them (they can quote the query)."""
        got = self.call("POST", "/graphql", body={"query": query, "variables": dict(variables)})
        if not isinstance(got, Mapping) or not isinstance(got.get("data"), Mapping):
            raise GitHubError("GitHub's GraphQL answered an error")
        errors = got.get("errors") or []
        # NOT_FOUND leaves its field null in `data`, which the caller reads as "none".
        if not isinstance(errors, list) or any(not isinstance(e, Mapping) or e.get("type") != "NOT_FOUND"
                                               for e in errors):
            raise GitHubError("GitHub's GraphQL answered an error")
        return dict(got["data"])

    def check_runs(self, owner: str, name: str, ref: str) -> list[Json]:
        """The check runs on a commit: `{id, name, status, conclusion}` each."""
        got = self.call("GET", self._path("repos", owner, name, "commits", ref, "check-runs"), [("per_page", "100")])
        runs = got.get("check_runs") if isinstance(got, Mapping) else None
        return [{"id": r.get("id"), "name": r.get("name"), "status": r.get("status"), "conclusion": r.get("conclusion")}
                for r in (runs if isinstance(runs, list) else []) if isinstance(r, Mapping)]

    def job_log(self, owner: str, name: str, job_id: int) -> str:
        """An Actions job's log (its id is its check run's). GitHub answers
        with a redirect to a signed address elsewhere, fetched without the
        token, which must not go there. Needs the token's Actions read."""
        request = urllib.request.Request(
            self._base + self._path("repos", owner, name, "actions", "jobs", str(job_id), "logs"),
            headers={"authorization": f"Bearer {self._token}", "accept": "application/vnd.github+json",
                     "x-github-api-version": "2022-11-28", "user-agent": "teeny-hands-gh"})
        status: int | None = None
        where = ""
        try:
            try:
                with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT_SECONDS) as response:
                    return _tail(response)
            except urllib.error.HTTPError as exc:
                status, where = exc.code, exc.headers.get("location") or ""
                exc.close()
            if status in (301, 302, 307, 308) and where.startswith(("https://", self._base + "/")):
                plain = urllib.request.Request(where, headers={"user-agent": "teeny-hands-gh"})
                with urllib.request.urlopen(plain, timeout=TIMEOUT_SECONDS) as response:
                    return _tail(response)
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
            pass
        raise GitHubError("the job's log could not be read", status)

    def file(self, owner: str, name: str, path: str) -> str | None:
        """A file's text from the default branch; None when there is none."""
        quoted = "/".join(urllib.parse.quote(part, safe="") for part in path.split("/"))
        try:
            got = self.call("GET", f"{self._path('repos', owner, name, 'contents')}/{quoted}")
        except GitHubError as error:
            if error.status == 404:
                return None
            raise
        if not isinstance(got, Mapping) or got.get("type", "file") != "file":
            return None
        content = got.get("content")
        if not isinstance(content, str):
            return None
        try:
            return base64.b64decode(content).decode("utf-8", "replace")
        except (ValueError, TypeError):
            return None

    def search_issues(self, q: str, max_results: int = 50) -> Json:
        got = self.call("GET", "/search/issues", [("q", q), ("per_page", str(max_results))])
        return got if isinstance(got, dict) else {}

    def search_commits(self, q: str, max_results: int = 50) -> Json:
        got = self.call("GET", "/search/commits", [("q", q), ("per_page", str(max_results))])
        return got if isinstance(got, dict) else {}

    # --- raw writes (only teeny_hands.gh.actions calls these) ---------------------------------

    def create_repo(self, name: str, description: str, private: bool) -> Json:
        return to_repo(self.call("POST", "/user/repos", body={"name": name, "description": description, "private": private}))

    def open_pr(self, owner: str, name: str, head: str, base: str, title: str, body: str, draft: bool = False) -> Json:
        fields: Json = {"title": title, "head": head, "base": base, "body": body}
        if draft:
            fields["draft"] = True
        got = self.call("POST", self._path("repos", owner, name, "pulls"), body=fields)
        return {"number": got.get("number"), "html_url": got.get("html_url")}

    def comment(self, owner: str, name: str, number: int, body: str) -> Json:
        got = self.call("POST", self._path("repos", owner, name, "issues", str(number), "comments"), body={"body": body})
        return {"id": got.get("id"), "html_url": got.get("html_url")}

    def fork(self, owner: str, name: str) -> Json:
        return to_repo(self.call("POST", self._path("repos", owner, name, "forks"), body={}))

    def open_issue(self, owner: str, name: str, title: str, body: str) -> Json:
        got = self.call("POST", self._path("repos", owner, name, "issues"), body={"title": title, "body": body})
        return {"number": got.get("number"), "html_url": got.get("html_url")}

    def set_status(self, owner: str, name: str, sha: str, state: str, context: str, description: str) -> Json:
        got = self.call("POST", self._path("repos", owner, name, "statuses", sha),
                        body={"state": state, "context": context, "description": description})
        return {"id": got.get("id"), "state": got.get("state"), "context": got.get("context")}

    def reply_thread(self, thread_id: str, body: str) -> Json:
        got = self.graphql(
            "mutation($id: ID!, $body: String!) { addPullRequestReviewThreadReply(input: "
            "{pullRequestReviewThreadId: $id, body: $body}) { comment { id url } } }", {"id": thread_id, "body": body})
        made = (got.get("addPullRequestReviewThreadReply") or {}).get("comment") or {}
        return {"id": made.get("id"), "html_url": made.get("url")}

    def resolve_thread(self, thread_id: str) -> Json:
        got = self.graphql(
            "mutation($id: ID!) { resolveReviewThread(input: {threadId: $id}) { thread { id isResolved "
            "comments(last: 1) { nodes { id author { __typename login } } } } } }", {"id": thread_id})
        thread = (got.get("resolveReviewThread") or {}).get("thread") or {}
        last = ((thread.get("comments") or {}).get("nodes") or [None])[-1]
        return {"id": thread.get("id"), "resolved": bool(thread.get("isResolved")), "last": last}

    def reopen_thread(self, thread_id: str) -> None:
        self.graphql("mutation($id: ID!) { unresolveReviewThread(input: {threadId: $id}) { thread { id } } }",
                     {"id": thread_id})

    def edit_pr(self, owner: str, name: str, number: int, fields: Mapping[str, str]) -> Json:
        got = self.call("PATCH", self._path("repos", owner, name, "pulls", str(number)), body=dict(fields))
        return {"number": got.get("number"), "html_url": got.get("html_url")}

    def close_pr(self, owner: str, name: str, number: int) -> Json:
        got = self.call("PATCH", self._path("repos", owner, name, "pulls", str(number)), body={"state": "closed"})
        return {"number": got.get("number"), "state": got.get("state"), "html_url": got.get("html_url")}

    def edit_issue(self, owner: str, name: str, number: int, fields: Mapping[str, str]) -> Json:
        got = self.call("PATCH", self._path("repos", owner, name, "issues", str(number)), body=dict(fields))
        return {"number": got.get("number"), "html_url": got.get("html_url")}

    def close_issue(self, owner: str, name: str, number: int) -> Json:
        got = self.call(
            "PATCH", self._path("repos", owner, name, "issues", str(number)),
            body={"state": "closed", "state_reason": "completed"},
        )
        return {"number": got.get("number"), "state": got.get("state"), "html_url": got.get("html_url")}


# --- shapes ----------------------------------------------------------------------------------

_BODY_CHARS = 4000


def _clip(text: Any) -> str | None:
    if not isinstance(text, str):
        return None
    return text if len(text) <= _BODY_CHARS else text[:_BODY_CHARS] + "…"


def _login(value: Any) -> str | None:
    return value.get("login") if isinstance(value, Mapping) else None


def to_repo(got: Any) -> Json:
    got = got if isinstance(got, Mapping) else {}
    return {
        key: got.get(key)
        for key in (
            "full_name",
            "description",
            "private",
            "fork",
            "archived",
            "default_branch",
            "language",
            "stargazers_count",
            "open_issues_count",
            "html_url",
            "pushed_at",
        )
    } | {"owner": _login(got.get("owner"))}


def to_issue(got: Mapping[str, Any]) -> Json:
    return {
        "number": got.get("number"),
        "title": got.get("title"),
        "user": _login(got.get("user")),
        "labels": [label.get("name") for label in got.get("labels") or [] if isinstance(label, Mapping)],
        "comments": got.get("comments"),
        "created_at": got.get("created_at"),
        "html_url": got.get("html_url"),
        "body": _clip(got.get("body")),
    }


def to_pr(got: Any) -> Json:
    got = got if isinstance(got, Mapping) else {}
    head = got.get("head") if isinstance(got.get("head"), Mapping) else {}
    base = got.get("base") if isinstance(got.get("base"), Mapping) else {}
    return {
        "number": got.get("number"),
        "title": got.get("title"),
        "state": got.get("state"),
        "draft": got.get("draft"),
        "merged": got.get("merged"),
        "merged_at": got.get("merged_at"),
        "closed_at": got.get("closed_at"),
        "merge_sha": got.get("merge_commit_sha") if got.get("merged") else None,
        "merged_by": _login(got.get("merged_by")),
        "user": _login(got.get("user")),
        "head": head.get("label"),
        "head_ref": head.get("ref"),
        "head_sha": head.get("sha"),
        "base": base.get("ref"),
        "comments": got.get("comments"),
        "review_comments": got.get("review_comments"),
        "html_url": got.get("html_url"),
        "body": _clip(got.get("body")),
    }
