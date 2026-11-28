"""hands/x's OAuth 2.0 user token for DMs: seeded once, refreshed and rotated,
sealed at rest, and never in an answer or an error."""

from __future__ import annotations

import base64
import os
import sqlite3
import sys
import urllib.parse
from unittest import mock

from .support import Scratch

from teeny_hands import hand
from teeny_hands.x import oauth2

SEAL = base64.b64encode(b"s" * 32).decode()
NOW = 1_800_000_000.0


class Post:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, url, form, authorization):
        self.calls.append((url, dict(form), authorization))
        return self.answers.pop(0)


class OAuth2Test(Scratch):
    settings = {"X_OAUTH2_CLIENT_ID": "cid-FAKE", "X_OAUTH2_CLIENT_SECRET": "csec-FAKE",
                "X_OAUTH2_REDIRECT_URI": "https://example.test/cb"}

    def setUp(self):
        super().setUp()
        os.environ["TEENY_NOW"] = str(NOW)
        (self.root / "secrets" / "xchat.env").write_text(f"X_DM_SEAL_KEY={SEAL}\n")
        (self.root / "secrets" / "x-oauth2.env").write_text("X_OAUTH2_ACCESS_TOKEN=at-OLD\nX_OAUTH2_REFRESH_TOKEN=rt-ONE\n")
        hand._ENV_CACHE = None

    def stored(self):
        conn = sqlite3.connect(self.root / "state" / "hands.db")
        try:
            return conn.execute("SELECT name, sealed, expires_at FROM x_oauth2").fetchall()
        finally:
            conn.close()

    def test_the_seed_is_refreshed_at_once_and_the_rotated_pair_kept_sealed(self):
        post = Post((200, {"access_token": "at-NEW", "refresh_token": "rt-TWO", "expires_in": 7200}))
        self.assertEqual(oauth2.access_token(post), "at-NEW")
        url, form, auth = post.calls[0]
        self.assertEqual((url, form["grant_type"], form["refresh_token"]), (oauth2.TOKEN_URL, "refresh_token", "rt-ONE"))
        self.assertEqual(auth, "Basic " + base64.b64encode(b"cid-FAKE:csec-FAKE").decode())
        [(name, sealed, expires_at)] = self.stored()
        self.assertEqual((name, expires_at), ("token", NOW + 7200))
        for secret in (b"at-NEW", b"rt-TWO", b"rt-ONE"):
            self.assertNotIn(secret, sealed)

    def test_a_live_token_is_used_without_a_call_and_refreshed_near_its_end(self):
        oauth2.access_token(Post((200, {"access_token": "at-NEW", "refresh_token": "rt-TWO", "expires_in": 7200})))
        self.assertEqual(oauth2.access_token(Post()), "at-NEW")
        os.environ["TEENY_NOW"] = str(NOW + 7200 - 100)
        post = Post((200, {"access_token": "at-3", "refresh_token": "rt-THREE", "expires_in": 7200}))
        self.assertEqual(oauth2.access_token(post), "at-3")
        self.assertEqual(post.calls[0][1]["refresh_token"], "rt-TWO")

    def test_a_refused_refresh_says_what_to_do_and_never_shows_a_token(self):
        with self.assertRaises(hand.HandError) as caught:
            oauth2.access_token(Post((400, {"error": "invalid_grant", "error_description": "rt-ONE is revoked"})))
        message = str(caught.exception)
        self.assertIn("dm-connect", message)
        self.assertNotIn("rt-ONE", message)
        self.assertNotIn("at-OLD", message)

    def test_another_seal_key_will_not_open_the_token(self):
        oauth2.access_token(Post((200, {"access_token": "at-NEW", "refresh_token": "rt-TWO", "expires_in": 7200})))
        (self.root / "secrets" / "xchat.env").write_text("X_DM_SEAL_KEY=" + base64.b64encode(b"t" * 32).decode() + "\n")
        with self.assertRaises(hand.HandError) as caught:
            oauth2.access_token(Post())
        self.assertIn("dm-connect", str(caught.exception))

    def test_missing_cryptography_is_said_plainly_not_as_a_changed_key(self):
        oauth2.access_token(Post((200, {"access_token": "at-NEW", "refresh_token": "rt-TWO", "expires_in": 7200})))
        with mock.patch.dict(sys.modules, {"cryptography.hazmat.primitives.ciphers.aead": None}):
            with self.assertRaises(hand.HandError) as caught:
                oauth2.access_token(Post())
        self.assertIn("python3-cryptography", str(caught.exception))
        self.assertNotIn("dm-connect", str(caught.exception))

    def test_no_seal_key_no_token(self):
        (self.root / "secrets" / "xchat.env").write_text("")
        with self.assertRaises(hand.HandError):
            oauth2.access_token(Post())

    def test_connect_and_callback(self):
        started = oauth2.connect()
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(started["open"]).query))
        self.assertEqual((query["scope"], query["code_challenge_method"]), (oauth2.SCOPES, "S256"))
        with self.assertRaises(hand.Refused):
            oauth2.callback("https://example.test/cb?code=c1&state=forged", Post())
        post = Post((200, {"access_token": "at-C", "refresh_token": "rt-C", "expires_in": 7200, "scope": oauth2.SCOPES}))
        self.assertEqual(oauth2.callback(f"https://example.test/cb?code=c1&state={query['state']}", post),
                         {"connected": True, "scopes": oauth2.SCOPES})
        form = post.calls[0][1]
        self.assertEqual((form["grant_type"], form["code"]), ("authorization_code", "c1"))
        self.assertEqual([r[0] for r in self.stored()], ["token"])
        self.assertEqual(oauth2.access_token(Post()), "at-C")
