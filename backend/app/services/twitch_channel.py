"""Check that a Twitch login exists and that its public chat answers.

No OAuth. The lookup uses Twitch's public web client id. Chat is the same
anonymous IRC the ingest server joins (`justinfan`). A failure here is shown
to the user so they can correct the name.
"""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request

# Public client id shipped in the Twitch website. Not a secret.
_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
_GQL = "https://gql.twitch.tv/gql"
_UNAVAILABLE = "Impossible de vérifier Twitch pour le moment. Réessayez."
_MISSING = "Chaîne introuvable. Vérifiez le nom, sans le @."
_CHAT = "Chat injoignable. Vérifiez le nom, ou réessayez dans un instant."


def probe(login: str) -> tuple[str, str]:
    """Return `(channel_error, chat_error)`. Empty strings mean the check passed."""
    found = _user_exists(login)
    if found is None:
        return _UNAVAILABLE, _UNAVAILABLE
    if not found:
        return _MISSING, ""
    if not _chat_joins(login):
        return "", _CHAT
    return "", ""


def _user_exists(login: str) -> bool | None:
    body = json.dumps(
        {
            "query": "query($login:String!){user(login:$login){id}}",
            "variables": {"login": login},
        }
    ).encode()
    request = urllib.request.Request(
        _GQL,
        data=body,
        headers={"Client-ID": _CLIENT_ID, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None
    user = (payload.get("data") or {}).get("user") if isinstance(payload, dict) else None
    if not isinstance(user, dict):
        return False
    return bool(user.get("id"))


def _chat_joins(login: str) -> bool:
    try:
        sock = socket.create_connection(("irc.chat.twitch.tv", 6667), 8)
    except OSError:
        return False
    try:
        sock.settimeout(8)
        nick = f"justinfan{int(time.time()) % 100000}"
        sock.sendall(f"NICK {nick}\r\nJOIN #{login}\r\n".encode())
        pending = b""
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                chunk = sock.recv(4096)
            except socket.timeout:
                return False
            if not chunk:
                return False
            pending += chunk
            if b"No such channel" in pending or b"msg_channel_suspended" in pending:
                return False
            if b"ROOMSTATE" in pending or b" 366 " in pending or b" PRIVMSG " in pending:
                return True
        return False
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass
