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

from . import audit
from .persistence import decision_store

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


def env_accounts() -> dict[str, dict[str, Any]]:
    """Accounts declared in SUPPORT_AGENT_ACCOUNTS, keyed by email."""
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


def stored_accounts() -> dict[str, dict[str, Any]]:
    """Accounts an admin created here, keyed by email. Durable like decisions."""
    from .persistence import decision_store

    out: dict[str, dict[str, Any]] = {}
    try:
        rows = decision_store().list_accounts()
    except Exception:  # noqa: BLE001 - a store outage must not break sign-in
        return out
    for email, row in rows.items():
        out[str(email).lower()] = {
            "name": str(row.get("name") or email),
            "role": str(row.get("role") or "viewer").lower(),
            "password_hash": str(row.get("password_hash") or ""),
            "disabled": bool(row.get("disabled")),
            "source": "created here",
        }
    return out


def accounts() -> dict[str, dict[str, Any]]:
    """Every account this deployment knows about.

    The environment's accounts, with any account created at runtime layered on
    top: an admin can change a role or reset a password without a redeploy, and
    the declaration in the environment stays the baseline.
    """
    merged: dict[str, dict[str, Any]] = {
        email: {**entry, "source": "environment"} for email, entry in env_accounts().items()
    }
    merged.update(stored_accounts())
    return merged


def accounts_enabled() -> bool:
    return bool(accounts())


def list_public_accounts() -> list[dict[str, Any]]:
    """What an admin may see: never a hash, never a password."""
    return sorted(
        (
            {
                "email": email,
                "name": entry.get("name") or email,
                "role": entry.get("role") or "viewer",
                "disabled": bool(entry.get("disabled")),
                "source": entry.get("source") or "environment",
            }
            for email, entry in accounts().items()
        ),
        key=lambda row: row["email"],
    )


class AccountError(ValueError):
    """A change to the accounts that cannot be made, with the reason."""

    def __init__(self, message: str, code: str = "bad_account", status: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


MIN_PASSWORD_CHARS = 12


def _clean_role(role: str | None) -> str:
    value = str(role or "").strip().lower()
    if value not in _ROLES:
        raise AccountError(f"role must be one of {', '.join(_ROLES)}; {role!r} is not")
    return value


def _clean_email(email: str) -> str:
    value = str(email or "").strip().lower()
    if "@" not in value or len(value) < 5:
        raise AccountError("that is not an email address", code="bad_email")
    return value


def _admin_count(excluding: str | None = None) -> int:
    return sum(
        1
        for email, entry in accounts().items()
        if entry.get("role") == "admin" and not entry.get("disabled") and email != excluding
    )


def create_account(
    email: str, name: str, role: str, password: str, by: str
) -> dict[str, Any]:
    """Add an account. Refuses a duplicate and a password short enough to guess."""
    address = _clean_email(email)
    if address in accounts():
        raise AccountError(f"{address} already has an account", code="account_exists", status=409)
    if len(password or "") < MIN_PASSWORD_CHARS:
        raise AccountError(
            f"a password needs at least {MIN_PASSWORD_CHARS} characters", code="weak_password"
        )
    row = decision_store().upsert_account(
        address,
        {
            "name": (name or address).strip()[:120],
            "role": _clean_role(role),
            "password_hash": hash_password(password),
            "disabled": False,
        },
        by,
    )
    audit.record(
        {
            "event": "account_created",
            "actor": by,
            "target": address,
            "role": row.get("role"),
            "outcome": "created",
        }
    )
    return row


def update_account(
    email: str, *, name: str | None, role: str | None, disabled: bool | None, by: str
) -> dict[str, Any]:
    """Change a name, a role, or whether an account can sign in.

    Refuses to leave the deployment with no admin: an account system that can
    lock everyone out of itself is a defect, not a permission.
    """
    address = _clean_email(email)
    current = accounts().get(address)
    if not current:
        raise AccountError(f"no account for {address}", code="account_not_found", status=404)
    if current.get("source") == "environment":
        raise AccountError(
            f"{address} is declared in SUPPORT_AGENT_ACCOUNTS; change it there",
            code="account_from_environment",
            status=409,
        )
    fields: dict[str, Any] = {}
    if name is not None:
        fields["name"] = name.strip()[:120] or address
    if role is not None:
        new_role = _clean_role(role)
        if current.get("role") == "admin" and new_role != "admin" and _admin_count(address) == 0:
            raise AccountError(
                "this is the last admin; make another admin first", code="last_admin", status=409
            )
        fields["role"] = new_role
    if disabled is not None:
        if disabled and current.get("role") == "admin" and _admin_count(address) == 0:
            raise AccountError(
                "this is the last admin; make another admin first", code="last_admin", status=409
            )
        fields["disabled"] = bool(disabled)
    if not fields:
        raise AccountError("send a name, a role or disabled; nothing to change")
    fields.setdefault("name", current.get("name") or address)
    fields.setdefault("role", current.get("role") or "viewer")
    fields.setdefault("password_hash", current.get("password_hash") or "")
    row = decision_store().upsert_account(address, fields, by)
    audit.record(
        {
            "event": "account_updated",
            "actor": by,
            "target": address,
            "role": row.get("role"),
            "disabled": bool(row.get("disabled")),
            "outcome": "updated",
        }
    )
    return row


def set_password(email: str, password: str, by: str) -> None:
    """Set a new password. Every existing session for the account still stands
    until it expires; removing the account is what invalidates sessions."""
    address = _clean_email(email)
    current = accounts().get(address)
    if not current:
        raise AccountError(f"no account for {address}", code="account_not_found", status=404)
    if current.get("source") == "environment":
        raise AccountError(
            f"{address} is declared in SUPPORT_AGENT_ACCOUNTS; change it there",
            code="account_from_environment",
            status=409,
        )
    if len(password or "") < MIN_PASSWORD_CHARS:
        raise AccountError(
            f"a password needs at least {MIN_PASSWORD_CHARS} characters", code="weak_password"
        )
    decision_store().upsert_account(
        address,
        {
            "name": current.get("name") or address,
            "role": current.get("role") or "viewer",
            "password_hash": hash_password(password),
            "disabled": bool(current.get("disabled")),
        },
        by,
    )
    audit.record(
        {"event": "account_password_set", "actor": by, "target": address, "outcome": "updated"}
    )


def delete_account(email: str, by: str) -> None:
    """Remove an account, which invalidates every session it issued."""
    address = _clean_email(email)
    current = accounts().get(address)
    if not current:
        raise AccountError(f"no account for {address}", code="account_not_found", status=404)
    if current.get("source") == "environment":
        raise AccountError(
            f"{address} is declared in SUPPORT_AGENT_ACCOUNTS; remove it there",
            code="account_from_environment",
            status=409,
        )
    if current.get("role") == "admin" and _admin_count(address) == 0:
        raise AccountError(
            "this is the last admin; make another admin first", code="last_admin", status=409
        )
    decision_store().delete_account(address)
    audit.record(
        {"event": "account_deleted", "actor": by, "target": address, "outcome": "deleted"}
    )


def accounts_enabled_flag() -> bool:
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
    # The account may have been removed or disabled since the session was issued.
    entry = accounts().get(body.get("sub") or "")
    if not entry or entry.get("disabled"):
        return None
    # The session is a pointer to the account, not a copy of its permissions: a
    # role change or a rename applies on the next request, and a demotion cannot
    # be outlived by an old token.
    body["role"] = entry.get("role") or body.get("role")
    body["name"] = entry.get("name") or body.get("name")
    result: dict[str, Any] = body
    return result


def role_allows(role: str, minimum: str) -> bool:
    return _ROLES.get(role, 0) >= _ROLES.get(minimum, 1)


def login(email: str, password: str) -> str | None:
    entry = accounts().get(email.lower())
    if not entry or not entry["password_hash"] or entry.get("disabled"):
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
