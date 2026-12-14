"""Admin account management: create, change, reset, remove, and never lock out.

The deployment had accounts only through an environment variable, which meant a
role change needed a redeploy. These routes let an admin manage them at runtime,
with the two refusals that matter: the last admin cannot be removed or demoted,
and an account declared in the environment is changed there, not here.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from support_agent import accounts, audit
from support_agent.api import app
from support_agent.config import demo_token

PASSWORD = "correct horse battery staple"
ADMIN_PASSWORD = "admin password long enough"


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def admin_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv(
        "SUPPORT_AGENT_ACCOUNTS",
        json.dumps(
            {
                "root@example.com": {
                    "name": "Root Admin",
                    "role": "admin",
                    "password_hash": accounts.hash_password(ADMIN_PASSWORD),
                }
            }
        ),
    )


def headers(**extra: str) -> dict[str, str]:
    return {"X-Demo-Token": demo_token(), **extra}


def sign_in(client: TestClient, email: str, password: str) -> dict[str, str]:
    token = client.post("/auth/login", json={"email": email, "password": password}).json()["token"]
    return headers(Authorization=f"Bearer {token}")


def as_root(client: TestClient) -> dict[str, str]:
    return sign_in(client, "root@example.com", ADMIN_PASSWORD)


def make_account(client: TestClient, email: str = "sam@example.com", role: str = "reviewer") -> Any:
    return client.post(
        "/admin/accounts",
        json={"email": email, "name": "Sam Reviewer", "role": role, "password": PASSWORD},
        headers=as_root(client),
    )


def test_an_admin_can_create_an_account_that_then_signs_in(
    client: TestClient, admin_env: None
) -> None:
    created = make_account(client)
    assert created.status_code == 200, created.text
    assert created.json()["account"]["role"] == "reviewer"

    token = client.post(
        "/auth/login", json={"email": "sam@example.com", "password": PASSWORD}
    ).json()["token"]
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert me["name"] == "Sam Reviewer"
    assert me["role"] == "reviewer"


def test_a_created_account_is_durable_and_visible(client: TestClient, admin_env: None) -> None:
    make_account(client)
    from support_agent.persistence import reset_store

    reset_store()
    listed = client.get("/admin/accounts", headers=as_root(client)).json()
    emails = {row["email"]: row for row in listed["accounts"]}
    assert emails["sam@example.com"]["source"] == "created here"
    # Never a hash, never a password.
    assert "password_hash" not in json.dumps(listed)
    assert PASSWORD not in json.dumps(listed)


def test_the_created_account_works_without_a_redeploy(client: TestClient, admin_env: None) -> None:
    make_account(client, "rev@example.com", "reviewer")
    reviewer = sign_in(client, "rev@example.com", PASSWORD)
    # A reviewer can comment and cannot decide, which is the role doing its job.
    client.post(
        "/tickets",
        json={"message": "Where is my order ORD-1001?", "thread_id": "a-1"},
        headers=headers(),
    )
    assert (
        client.post("/tickets/a-1/comments", json={"body": "mine"}, headers=reviewer).status_code
        == 200
    )
    assert client.post(
        "/tickets/a-1/approval", json={"decision": "approved"}, headers=reviewer
    ).status_code in {403, 409}


def test_a_role_change_takes_effect_on_the_next_request(
    client: TestClient, admin_env: None
) -> None:
    make_account(client, "promote@example.com", "viewer")
    session = sign_in(client, "promote@example.com", PASSWORD)
    client.post(
        "/tickets",
        json={"message": "Where is my order ORD-1001?", "thread_id": "a-2"},
        headers=headers(),
    )
    assert (
        client.post("/tickets/a-2/comments", json={"body": "hi"}, headers=session).status_code
        == 403
    )

    changed = client.patch(
        "/admin/accounts/promote@example.com",
        json={"role": "reviewer"},
        headers=as_root(client),
    )
    assert changed.status_code == 200, changed.text
    # Same session, new role: the account is re-read on every request.
    assert (
        client.post("/tickets/a-2/comments", json={"body": "hi"}, headers=session).status_code
        == 200
    )


def test_a_password_reset_lets_the_new_password_in(client: TestClient, admin_env: None) -> None:
    make_account(client, "pw@example.com")
    new_password = "a different long password"
    reset = client.post(
        "/admin/accounts/pw@example.com/password",
        json={"password": new_password},
        headers=as_root(client),
    )
    assert reset.status_code == 200, reset.text
    assert (
        client.post(
            "/auth/login", json={"email": "pw@example.com", "password": PASSWORD}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/auth/login", json={"email": "pw@example.com", "password": new_password}
        ).status_code
        == 200
    )


def test_disabling_an_account_stops_its_sessions(client: TestClient, admin_env: None) -> None:
    make_account(client, "off@example.com")
    session = sign_in(client, "off@example.com", PASSWORD)
    client.post(
        "/tickets",
        json={"message": "Where is my order ORD-1001?", "thread_id": "a-3"},
        headers=headers(),
    )
    assert (
        client.post("/tickets/a-3/comments", json={"body": "hi"}, headers=session).status_code
        == 200
    )

    client.patch(
        "/admin/accounts/off@example.com", json={"disabled": True}, headers=as_root(client)
    )
    assert (
        client.get("/auth/me", headers={"Authorization": session["Authorization"]}).status_code
        == 401
    )
    assert (
        client.post(
            "/auth/login", json={"email": "off@example.com", "password": PASSWORD}
        ).status_code
        == 401
    )


def test_deleting_an_account_removes_it_and_its_sessions(
    client: TestClient, admin_env: None
) -> None:
    make_account(client, "gone@example.com")
    session = sign_in(client, "gone@example.com", PASSWORD)
    deleted = client.delete("/admin/accounts/gone@example.com", headers=as_root(client))
    assert deleted.status_code == 200, deleted.text
    assert (
        client.get("/auth/me", headers={"Authorization": session["Authorization"]}).status_code
        == 401
    )
    assert (
        client.post(
            "/auth/login", json={"email": "gone@example.com", "password": PASSWORD}
        ).status_code
        == 401
    )


def test_the_last_admin_cannot_be_removed_or_demoted(client: TestClient, admin_env: None) -> None:
    demote = client.patch(
        "/admin/accounts/root@example.com", json={"role": "viewer"}, headers=as_root(client)
    )
    assert demote.status_code == 409
    assert demote.json()["detail"]["code"] == "account_from_environment"

    # A second admin created here can be removed, but not while it is the last.
    client.post(
        "/admin/accounts",
        json={
            "email": "second@example.com",
            "name": "Second",
            "role": "admin",
            "password": PASSWORD,
        },
        headers=as_root(client),
    )
    removed = client.delete("/admin/accounts/second@example.com", headers=as_root(client))
    assert removed.status_code == 200


def test_a_single_admin_created_here_cannot_remove_itself(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SUPPORT_AGENT_ACCOUNTS", raising=False)
    monkeypatch.setenv("SUPPORT_AGENT_SESSION_SECRET", "test-session-secret")
    # Bootstrap: the store is the only source of accounts here.
    from support_agent.persistence import decision_store

    decision_store().upsert_account(
        "solo@example.com",
        {
            "name": "Solo",
            "role": "admin",
            "password_hash": accounts.hash_password(ADMIN_PASSWORD),
            "disabled": False,
        },
        "test",
    )
    session = sign_in(client, "solo@example.com", ADMIN_PASSWORD)
    refused = client.delete("/admin/accounts/solo@example.com", headers=session)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "last_admin"


def test_only_an_admin_may_manage_accounts(client: TestClient, admin_env: None) -> None:
    make_account(client, "rev@example.com", "reviewer")
    reviewer = sign_in(client, "rev@example.com", PASSWORD)
    assert client.get("/admin/accounts", headers=reviewer).status_code == 403
    assert (
        client.post(
            "/admin/accounts",
            json={"email": "x@example.com", "name": "X", "role": "viewer", "password": PASSWORD},
            headers=reviewer,
        ).status_code
        == 403
    )
    assert client.delete("/admin/accounts/rev@example.com", headers=reviewer).status_code == 403


def test_a_duplicate_or_weak_account_is_refused(client: TestClient, admin_env: None) -> None:
    make_account(client)
    duplicate = make_account(client)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "account_exists"
    weak = client.post(
        "/admin/accounts",
        json={"email": "weak@example.com", "name": "W", "role": "viewer", "password": "short"},
        headers=as_root(client),
    )
    assert weak.status_code == 422


def test_every_account_change_is_audited(client: TestClient, admin_env: None) -> None:
    make_account(client)
    client.patch(
        "/admin/accounts/sam@example.com", json={"role": "approver"}, headers=as_root(client)
    )
    client.delete("/admin/accounts/sam@example.com", headers=as_root(client))
    events = [row["event"] for row in audit.read(limit=20)]
    assert "account_created" in events
    assert "account_updated" in events
    assert "account_deleted" in events


def test_a_bad_email_is_refused(client: TestClient, admin_env: None) -> None:
    bad = client.post(
        "/admin/accounts",
        json={"email": "not-an-address", "name": "X", "role": "viewer", "password": PASSWORD},
        headers=as_root(client),
    )
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "bad_email"


def test_an_unknown_account_cannot_have_its_password_reset(
    client: TestClient, admin_env: None
) -> None:
    response = client.post(
        "/admin/accounts/nobody@example.com/password",
        json={"password": PASSWORD},
        headers=as_root(client),
    )
    assert response.status_code == 404


def test_a_malformed_environment_reads_as_no_accounts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_ACCOUNTS", "{not json")
    assert accounts.env_accounts() == {}
    monkeypatch.setenv("SUPPORT_AGENT_ACCOUNTS", json.dumps({"a@b.c": "not a dict"}))
    assert accounts.env_accounts() == {}


def test_a_store_outage_does_not_break_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "SUPPORT_AGENT_ACCOUNTS",
        json.dumps({"a@b.c": {"name": "A", "role": "viewer", "password_hash": "x"}}),
    )

    class Broken:
        def list_accounts(self) -> dict[str, Any]:
            raise RuntimeError("database is down")

    monkeypatch.setattr("support_agent.accounts.decision_store", lambda: Broken())
    # The environment's accounts still work; only the stored ones are missing.
    assert accounts.accounts()["a@b.c"]["name"] == "A"


def test_the_public_list_never_carries_a_secret(admin_env: None) -> None:
    rows = {row["email"]: row for row in accounts.list_public_accounts()}
    assert rows["root@example.com"]["source"] == "environment"
    # Exactly these keys: no hash, no password, nothing else that could leak.
    assert set(rows["root@example.com"]) == {"email", "name", "role", "disabled", "source"}
    assert accounts.accounts_enabled_flag() is True
