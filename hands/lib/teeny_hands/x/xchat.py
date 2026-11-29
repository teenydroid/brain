"""XChat: the account's encrypted DMs, decrypted and encrypted here only.

X's DMs are end-to-end encrypted (XChat). The legacy `/2/dm_events` API
never sees them; the X Chat API (`/2/chat/...`) carries ciphertext, and
X's Chat XDK (`pip install chatxdk`, imported as `chat_xdk`) turns it into
text and back. The account's private keys came out of its Juicebox backup
once, with the passcode, and live as a 64-byte blob in
`secrets/xchat.env`:

  XCHAT_KEYS_B64             the blob `Chat.export_keys()` returned, base64
  XCHAT_SIGNING_KEY_VERSION  the account's registered `public_key_version`

Whoever holds the blob can read and write as the account. So it is read
here and nowhere else, never written to a ledger, a log or an error, and
zeroed once imported. secrets/xchat.env is a file of its own, not
teeny.env, so no other hand that reads settings ever loads it.

Signatures are verified (the XDK's `reject_unverified`, on by default): an
event whose signature does not verify never reaches the mind.

The SDK is imported only when a session is opened, so the rest of hands/x,
and its tests, run without it; a test hands `Session` a stand-in.
"""

from __future__ import annotations

import base64
from typing import Any, Callable, Mapping, Sequence

from .. import hand

KEY_FILE = "xchat.env"
PUBLIC_KEY_FIELDS = "public_key_version,public_key,signing_public_key,identity_public_key_signature"

Json = dict[str, Any]


def _key_file() -> Mapping[str, str]:
    path = hand.secrets_dir() / KEY_FILE
    try:
        return hand._parse_env_file(path.read_text())
    except FileNotFoundError:
        return {}


def configured() -> bool:
    """Whether the account's XChat keys are on this box."""
    return bool(_key_file().get("XCHAT_KEYS_B64"))


def seal_key() -> bytes | None:
    """The key hands/x seals its OAuth 2.0 tokens under (X_DM_SEAL_KEY in
    secrets/xchat.env, 32 bytes base64), or None when there is none."""
    raw = _key_file().get("X_DM_SEAL_KEY")
    if not raw:
        return None
    try:
        key = base64.b64decode(raw, validate=True)
    except ValueError:
        raise hand.HandError("X_DM_SEAL_KEY in secrets/xchat.env is not base64") from None
    if len(key) != 32:
        raise hand.HandError("X_DM_SEAL_KEY in secrets/xchat.env must be 32 bytes")
    return key


def _sdk() -> Any:
    try:
        import chat_xdk  # type: ignore[import-not-found]
    except ImportError:
        raise hand.HandError("the X Chat XDK (chatxdk) is not installed, so DMs cannot be read or sent") from None
    return chat_xdk


class Session:
    """One decrypting and encrypting session as the account.

    `fetch_public_keys(user_ids)` answers `{user_id: [public key records]}`
    from `GET /2/users/{id}/public_keys`; the XDK calls it for every sender
    whose signing key it has not seen, so each event is verified."""

    def __init__(self, me_id: str, fetch_public_keys: Callable[[list[str]], Mapping[str, Any]],
                 chat: Any = None) -> None:
        self.me_id = str(me_id)
        if chat is not None:
            self._chat = chat
            return
        sdk = _sdk()
        values = _key_file()
        blob, version = values.get("XCHAT_KEYS_B64"), values.get("XCHAT_SIGNING_KEY_VERSION")
        if not blob or not version:
            raise hand.HandError("XCHAT_KEYS_B64 and XCHAT_SIGNING_KEY_VERSION are not set in secrets/xchat.env")
        try:
            keys = bytearray(base64.b64decode(blob, validate=True))
        except ValueError:
            raise hand.HandError("XCHAT_KEYS_B64 in secrets/xchat.env is not base64") from None
        chat = sdk.Chat()
        try:
            chat.import_keys(sdk.ImportKeysParams(bytes(keys), signing_key_version=version))
        except Exception:  # noqa: BLE001 - the SDK's error could describe the keys
            raise hand.HandError("the XChat keys in secrets/xchat.env would not import") from None
        finally:
            keys[:] = b"\x00" * len(keys)
        chat.set_identity(sdk.SetIdentityParams(self.me_id, version))
        chat.set_resolve_public_keys(lambda ids: dict(fetch_public_keys([str(i) for i in ids])))
        chat.set_reject_unverified(True)
        self._sdk = sdk
        self._chat = chat

    def _params(self, name: str, *args: Any, **kwargs: Any) -> Any:
        sdk = getattr(self, "_sdk", None)
        return getattr(sdk, name)(*args, **kwargs) if sdk is not None else (args, kwargs)

    def decrypt(self, key_events: Sequence[str], encoded_events: Sequence[str]) -> list[Json]:
        """The messages among `encoded_events`, decrypted and verified, oldest
        first: {id, sequence_id, conversation_id, sender_id, created_at_msec,
        text, encoded}. `key_events` are the conversations' KeyChange events
        (`meta.conversation_key_events`, or a webhook's
        `conversation_key_change_event`); they go first, so each message's key
        is known. Key changes, receipts and anything that did not decrypt or
        verify are left out."""
        events = [e for e in (*key_events, *encoded_events) if isinstance(e, str) and e]
        if not events:
            return []
        try:
            result = self._chat.decrypt_events(self._params("DecryptEventsParams", events))
        except Exception as exc:  # noqa: BLE001 - never pass the SDK's text on
            raise hand.HandError(f"the XChat events would not decrypt ({type(exc).__name__})") from None
        out = []
        for item in (result or {}).get("events") or []:
            event = item.get("event") if isinstance(item, Mapping) else None
            if not isinstance(event, Mapping) or event.get("type") != "Message" or event.get("verified") is not True:
                continue
            content = event.get("content")
            text = content.get("text") if isinstance(content, Mapping) else None
            if not isinstance(text, str) or not text.strip():
                continue  # a picture or a sticker alone: nothing to read yet
            out.append({
                "id": str(event.get("id")),
                "sequence_id": str(event.get("sequence_id") or ""),
                "conversation_id": str(event.get("conversation_id") or ""),
                "sender_id": str(event.get("sender_id") or ""),
                "created_at_msec": event.get("created_at_msec"),
                "text": text,
                "encoded": item.get("original_b64"),
            })
        out.sort(key=lambda m: int(m["sequence_id"]) if m["sequence_id"].isdigit() else 0)
        return out

    def reply(self, conversation_id: str, text: str, reply_to: str | None, key_events: Sequence[str]) -> Json:
        """The body of `POST /2/chat/conversations/{id}/messages` for `text`,
        a reply quoting the event `reply_to` (its encoded form) when given.
        The SDK mints the message id; a retry must resend this same body."""
        try:
            if reply_to:
                payload = self._chat.encrypt_reply(self._params(
                    "EncryptReplyParams", conversation_id, text, reply_to_event=reply_to,
                    reply_to_ckces=list(key_events)))
            else:
                payload = self._chat.encrypt_message(self._params("EncryptMessageParams", conversation_id, text))
        except Exception as exc:  # noqa: BLE001
            raise hand.HandError(f"the DM would not encrypt ({type(exc).__name__})") from None
        return {
            "message_id": payload.message_id,
            "encoded_message_create_event": payload.encoded_message_create_event,
            "encoded_message_event_signature": payload.encoded_message_event_signature,
        }


def path_id(conversation_id: str) -> str:
    """A conversation id as the API's path takes it (`a:b` is written `a-b`)."""
    return str(conversation_id).replace(":", "-")
