"""The account's OAuth 2.0 user token, for the X Chat API.

The X Chat API takes only an OAuth 2.0 user-context token (scopes `dm.read
dm.write tweet.read users.read offline.access`); the rest of hands/x signs
with OAuth 1.0a (oauth.py). The app's client id and secret are in
secrets/teeny.env (X_OAUTH2_CLIENT_ID, X_OAUTH2_CLIENT_SECRET).

An access token lives two hours; X rotates the refresh token every time it
is used, so the pair is state, not a setting. It is kept in `x_oauth2`
(hands.db), sealed with AES-256-GCM under X_DM_SEAL_KEY (secrets/xchat.env):
a copy of hands.db is not a copy of the account's DMs. The first pair comes
from secrets/x-oauth2.env (X_OAUTH2_ACCESS_TOKEN, X_OAUTH2_REFRESH_TOKEN),
read once when the table is empty; after that the file can go.

`connect` and `callback` are the operator's (`hands/x dm-connect`,
`hands/x dm-callback`): a fresh authorization, when the refresh token was
revoked or lost.

No token, code or verifier is ever printed, logged or put in an error.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets as _random
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping

from .. import hand
from . import xchat

SEED_FILE = "x-oauth2.env"
TOKEN_URL = "https://api.x.com/2/oauth2/token"
AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
SCOPES = "dm.read dm.write tweet.read users.read offline.access"
#: Refreshed this long before X says it expires.
MARGIN_SECONDS = 300
TIMEOUT_SECONDS = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS x_oauth2 (
    name       TEXT PRIMARY KEY,
    sealed     BLOB NOT NULL,
    expires_at REAL NOT NULL,
    at         REAL NOT NULL
);
"""

Json = dict[str, Any]
#: (url, form, basic auth) -> (status, parsed JSON). A test stands in.
Post = Callable[[str, Mapping[str, str], str], "tuple[int, Json]"]


def _db() -> sqlite3.Connection:
    return hand.open_db(SCHEMA)


def _aead() -> Any:
    key = xchat.seal_key()
    if key is None:
        raise hand.HandError("X_DM_SEAL_KEY is not set in secrets/xchat.env")
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        raise hand.HandError("python3-cryptography is not installed, so the X token cannot be sealed or opened") from None
    return AESGCM(key)


def _seal(name: str, value: Mapping[str, Any]) -> bytes:
    nonce = os.urandom(12)
    return nonce + _aead().encrypt(nonce, json.dumps(dict(value)).encode(), name.encode())


def _open(name: str, sealed: bytes) -> Json:
    aead = _aead()
    try:
        plain = aead.decrypt(sealed[:12], sealed[12:], name.encode())
    except Exception:  # noqa: BLE001 - InvalidTag: another key, or tampered
        raise hand.HandError("the sealed X token would not open (X_DM_SEAL_KEY changed?): run hands/x dm-connect") from None
    return json.loads(plain)


def _client() -> tuple[str, str]:
    return hand.require("X_OAUTH2_CLIENT_ID"), hand.require("X_OAUTH2_CLIENT_SECRET")


def _basic() -> str:
    client_id, secret = _client()
    return "Basic " + base64.b64encode(f"{client_id}:{secret}".encode()).decode()


def _post(url: str, form: Mapping[str, str], authorization: str) -> tuple[int, Json]:
    data = urllib.parse.urlencode(dict(form)).encode()
    request = urllib.request.Request(url, data=data, method="POST", headers={
        "authorization": authorization, "content-type": "application/x-www-form-urlencoded",
        "user-agent": "teeny-hands-x"})
    status, text = 0, b""
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            status, text = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        try:
            text = exc.read()
        except OSError:
            text = b""
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = type(getattr(exc, "reason", exc)).__name__
        raise hand.HandError(f"could not reach X for a token ({reason})") from None
    try:
        parsed = json.loads(text or b"{}")
    except (ValueError, UnicodeDecodeError):
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}


def _store(conn: sqlite3.Connection, name: str, value: Mapping[str, Any], expires_at: float) -> None:
    with hand.transaction(conn):
        conn.execute(
            "INSERT INTO x_oauth2 (name, sealed, expires_at, at) VALUES (?,?,?,?)"
            " ON CONFLICT(name) DO UPDATE SET sealed = excluded.sealed, expires_at = excluded.expires_at, at = excluded.at",
            (name, _seal(name, value), expires_at, hand.now()))


def _seed(conn: sqlite3.Connection) -> Json | None:
    """The first pair, from secrets/x-oauth2.env. Its access token's age is
    unknown, so it is stored as expired: the first use refreshes it."""
    try:
        values = hand._parse_env_file((hand.secrets_dir() / SEED_FILE).read_text())
    except FileNotFoundError:
        return None
    refresh = values.get("X_OAUTH2_REFRESH_TOKEN")
    if not refresh:
        return None
    pair = {"access": values.get("X_OAUTH2_ACCESS_TOKEN") or "", "refresh": refresh}
    _store(conn, "token", pair, 0.0)
    return pair


def _take(conn: sqlite3.Connection, answer: Json, what: str) -> Json:
    access, refresh = answer.get("access_token"), answer.get("refresh_token")
    if not isinstance(access, str) or not access:
        raise hand.HandError(f"X's {what} answer had no access token")
    expires_in = answer.get("expires_in")
    expires_in = float(expires_in) if isinstance(expires_in, (int, float)) and expires_in > 0 else 7200.0
    pair = {"access": access, "refresh": refresh if isinstance(refresh, str) and refresh else ""}
    _store(conn, "token", pair, hand.now() + expires_in)
    return pair


def access_token(post: Post | None = None) -> str:
    """A live access token, refreshed (and the rotated refresh token kept)
    when it is within MARGIN_SECONDS of expiring."""
    post = post or _post
    with hand.lock("x-oauth2", timeout=60):
        conn = _db()
        row = conn.execute("SELECT sealed, expires_at FROM x_oauth2 WHERE name = 'token'").fetchone()
        if row is None:
            pair = _seed(conn)
            if pair is None:
                raise hand.HandError("hands/x has no OAuth 2.0 token for DMs: run hands/x dm-connect")
            expires_at = 0.0
        else:
            pair, expires_at = _open("token", row["sealed"]), row["expires_at"]
        if pair.get("access") and expires_at - MARGIN_SECONDS > hand.now():
            return pair["access"]
        if not pair.get("refresh"):
            raise hand.HandError("the X token expired and there is no refresh token: run hands/x dm-connect")
        status, answer = post(TOKEN_URL, {"grant_type": "refresh_token", "refresh_token": pair["refresh"],
                                          "client_id": _client()[0]}, _basic())
        if status != 200:
            error = answer.get("error")
            why = f"{status} {error[:40]}" if isinstance(error, str) and error else str(status)
            raise hand.HandError(f"X refused to refresh the DM token ({why}): run hands/x dm-connect")
        return _take(conn, answer, "refresh")["access"]


def connect(redirect_uri: str | None = None) -> Json:
    """Starts a fresh authorization: the link the operator opens, signed in
    as the account. The PKCE verifier and state are kept sealed until the
    callback."""
    redirect_uri = redirect_uri or hand.require("X_OAUTH2_REDIRECT_URI")
    verifier = _random.token_urlsafe(64)
    state = _random.token_urlsafe(16)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    _store(_db(), "pending", {"verifier": verifier, "state": state, "redirect_uri": redirect_uri}, hand.now() + 900)
    query = urllib.parse.urlencode({"response_type": "code", "client_id": _client()[0], "redirect_uri": redirect_uri,
                                    "scope": SCOPES, "state": state, "code_challenge": challenge,
                                    "code_challenge_method": "S256"})
    return {"open": f"{AUTHORIZE_URL}?{query}",
            "then": "sign in as the account, approve, and run hands/x dm-callback with the whole address X sent you back to"}


def callback(returned_url: str, post: Post | None = None) -> Json:
    """Finishes `connect`: the address X redirected to, with its code."""
    post = post or _post
    conn = _db()
    row = conn.execute("SELECT sealed, expires_at FROM x_oauth2 WHERE name = 'pending'").fetchone()
    if row is None or row["expires_at"] < hand.now():
        raise hand.Refused("no authorization is waiting (or it is over 15 minutes old): run hands/x dm-connect")
    pending = _open("pending", row["sealed"])
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(returned_url.strip()).query)
    code, state = (query.get("code") or [""])[0], (query.get("state") or [""])[0]
    if not code or state != pending["state"]:
        raise hand.Refused("that address has no code, or is not the authorization hands/x started")
    status, answer = post(TOKEN_URL, {"grant_type": "authorization_code", "code": code,
                                      "redirect_uri": pending["redirect_uri"], "code_verifier": pending["verifier"],
                                      "client_id": _client()[0]}, _basic())
    if status != 200:
        raise hand.HandError(f"X refused the authorization code ({status})")
    _take(conn, answer, "authorization")
    with hand.transaction(conn):
        conn.execute("DELETE FROM x_oauth2 WHERE name = 'pending'")
    return {"connected": True, "scopes": answer.get("scope")}
