"""Operator accounts and sessions.

The shared operator token was a stopgap: it proves someone holds a secret, not
who they are. This adds named accounts with a password, a signed session token,
and a role, so an approval can be attributed to a person and a token can be
revoked by removing the account.

Deliberately small: scrypt password hashes (stdlib), an HMAC-signed stateless
session, no database and no third-party identity provider. Accounts are declared
in SUPPORT_AGENT_ACCOUNTS as JSON:

    {"priya@example.com": {"name": "Priya Raman", "role": "approver",
                           "password_hash": "scrypt$<salt>$<hash>"}}

Roles are a ladder: viewer reads, reviewer assigns and comments, approver also
decides, admin also manages. A role can do everything the ones below it can.

`python -m support_agent.accounts hash <password>` prints a hash to paste in.
With no accounts configured the deployment keeps working on the shared operator
token, and /config says which mode it is in.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any

SESSION_TTL_SECONDS = 12 * 60 * 60
_ROLES = {"viewer": 0, "reviewer": 1, "approver": 2, "admin": 3}


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_b64, hash_b64 = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    salt = base64.b64decode(salt_b64)
    expected = base64.b64decode(hash_b64)
    candidate = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(candidate, expected)


def accounts() -> dict[str, dict[str, str]]:
    """Configured accounts keyed by email, or an empty dict when none exist."""
    raw = (os.environ.get("SUPPORT_AGENT_ACCOUNTS") or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        print("[support-agent] SUPPORT_AGENT_ACCOUNTS is not valid JSON; accounts are disabled.")
        return {}
    if not isinstance(parsed, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for email, value in parsed.items():
        if not isinstance(value, dict):
            continue
        out[str(email).lower()] = {
            "name": str(value.get("name") or email),
            "role": str(value.get("role") or "viewer").lower(),
            "password_hash": str(value.get("password_hash") or ""),
        }
    return out


def accounts_enabled() -> bool:
    return bool(accounts())


def _secret() -> bytes:
    # A stable secret matters: sessions must survive a restart. The deployment
    # sets SUPPORT_AGENT_SESSION_SECRET; the demo falls back to its token so a
    # restart does not silently sign everyone out.
    raw = (
        os.environ.get("SUPPORT_AGENT_SESSION_SECRET")
        or os.environ.get("SUPPORT_AGENT_DEMO_TOKEN")
        or "support-agent-demo-session"
    )
    return raw.encode("utf-8")


def _sign(payload: str) -> str:
    return hmac.new(_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_session(email: str) -> str:
    entry = accounts().get(email.lower())
    if not entry:
        raise KeyError(email)
    body = {
        "sub": email.lower(),
        "name": entry["name"],
        "role": entry["role"],
        "iat": int(time.time()),
        "exp": int(time.time()) + SESSION_TTL_SECONDS,
    }
    payload = base64.urlsafe_b64encode(json.dumps(body, sort_keys=True).encode()).decode()
    return f"{payload}.{_sign(payload)}"


def read_session(token: str) -> dict[str, Any] | None:
    """Return the session body for a valid, unexpired token, else None."""
    if not token or "." not in token:
        return None
    payload, signature = token.rsplit(".", 1)
    if not hmac.compare_digest(signature, _sign(payload)):
        return None
    try:
        body = json.loads(base64.urlsafe_b64decode(payload.encode()))
    except (ValueError, json.JSONDecodeError):
        return None
    if int(body.get("exp", 0)) < int(time.time()):
        return None
    # The account may have been removed since the session was issued.
    if body.get("sub") not in accounts():
        return None
    result: dict[str, Any] = body
    return result


def role_allows(role: str, minimum: str) -> bool:
    return _ROLES.get(role, 0) >= _ROLES.get(minimum, 1)


def login(email: str, password: str) -> str | None:
    entry = accounts().get(email.lower())
    if not entry or not entry["password_hash"]:
        return None
    if not verify_password(password, entry["password_hash"]):
        return None
    return issue_session(email)


def _main(argv: list[str] | None = None) -> int:
    import sys

    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) >= 2 and argv[0] == "hash":
        print(hash_password(argv[1]))
        return 0
    print("usage: python -m support_agent.accounts hash <password>")
    return 2


if __name__ == "__main__":
    raise SystemExit(_main())
