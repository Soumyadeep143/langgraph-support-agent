"""Accounts, sessions and the permission check they feed.

The shared operator token proves someone holds a secret. An account proves who
they are, which is what an audit row needs.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from support_agent import accounts, audit
from support_agent.api import app

PASSWORD = "correct horse battery staple"


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def two_accounts(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setenv("SUPPORT_AGENT_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv(
        "SUPPORT_AGENT_ACCOUNTS",
        json.dumps(
            {
                "priya@example.com": {
                    "name": "Priya Raman",
                    "role": "approver",
                    "password_hash": accounts.hash_password(PASSWORD),
                },
                "watch@example.com": {
                    "name": "Watch Only",
                    "role": "viewer",
                    "password_hash": accounts.hash_password(PASSWORD),
                },
            }
        ),
    )
    return {"password": PASSWORD}


def _park(client: TestClient, thread_id: str) -> None:
    response = client.post(
        "/tickets",
        json={
            "message": "I want a refund for ORD-1007, the lamp arrived damaged.",
            "thread_id": thread_id,
        },
        headers={"X-Demo-Token": "demo-approve"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "awaiting_approval"


def test_password_hashing_round_trip() -> None:
    hashed = accounts.hash_password("hunter2")
    assert hashed.startswith("scrypt$")
    assert accounts.verify_password("hunter2", hashed)
    assert not accounts.verify_password("hunter3", hashed)
    assert not accounts.verify_password("hunter2", "not-a-hash")


def test_login_issues_a_session_and_me_reads_it(
    client: TestClient, two_accounts: dict[str, str]
) -> None:
    response = client.post(
        "/auth/login", json={"email": "priya@example.com", "password": two_accounts["password"]}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Priya Raman"
    assert body["role"] == "approver"

    me = client.get("/auth/me", headers={"Authorization": f"Bearer {body['token']}"})
    assert me.status_code == 200
    assert me.json()["email"] == "priya@example.com"


def test_a_wrong_password_and_an_unknown_account_answer_the_same_way(
    client: TestClient, two_accounts: dict[str, str]
) -> None:
    wrong = client.post("/auth/login", json={"email": "priya@example.com", "password": "nope"})
    unknown = client.post("/auth/login", json={"email": "nobody@example.com", "password": "nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert (
        wrong.json()["detail"]["code"] == unknown.json()["detail"]["code"] == "invalid_credentials"
    )


def test_login_is_unavailable_when_no_accounts_are_configured(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SUPPORT_AGENT_ACCOUNTS", raising=False)
    response = client.post("/auth/login", json={"email": "a@b.c", "password": "x"})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "accounts_disabled"


def test_an_expired_or_tampered_session_is_refused(
    client: TestClient, two_accounts: dict[str, str]
) -> None:
    token = client.post(
        "/auth/login", json={"email": "priya@example.com", "password": two_accounts["password"]}
    ).json()["token"]
    tampered = token[:-4] + "0000"
    assert (
        client.get("/auth/me", headers={"Authorization": f"Bearer {tampered}"}).status_code == 401
    )
    assert client.get("/auth/me", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    assert client.get("/auth/me").status_code == 401


def test_an_approver_account_can_approve_and_is_named_in_the_audit(
    client: TestClient, two_accounts: dict[str, str]
) -> None:
    token = client.post(
        "/auth/login", json={"email": "priya@example.com", "password": two_accounts["password"]}
    ).json()["token"]
    audit.reset()
    _park(client, "acct-1")

    response = client.post(
        "/tickets/acct-1/approval",
        json={"decision": "approved"},
        headers={"X-Demo-Token": "demo-approve", "Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text

    row = client.get("/audit", params={"thread_id": "acct-1"}).json()["rows"][0]
    assert row["operator"] == "Priya Raman"
    assert row["operator_role"] == "approver"
    audit.reset()


def test_a_viewer_account_cannot_approve(client: TestClient, two_accounts: dict[str, str]) -> None:
    token = client.post(
        "/auth/login", json={"email": "watch@example.com", "password": two_accounts["password"]}
    ).json()["token"]
    _park(client, "acct-2")
    response = client.post(
        "/tickets/acct-2/approval",
        json={"decision": "approved"},
        headers={"X-Demo-Token": "demo-approve", "Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "insufficient_role"
    assert client.get("/tickets/acct-2").json()["status"] == "awaiting_approval"


def test_config_reports_whether_accounts_exist(
    client: TestClient, two_accounts: dict[str, str]
) -> None:
    assert client.get("/config").json()["accounts_enabled"] is True


def test_removing_an_account_invalidates_its_sessions(
    client: TestClient, two_accounts: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    token = client.post(
        "/auth/login", json={"email": "priya@example.com", "password": two_accounts["password"]}
    ).json()["token"]
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200

    monkeypatch.setenv("SUPPORT_AGENT_ACCOUNTS", "{}")
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_accounts_are_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SUPPORT_AGENT_ACCOUNTS", raising=False)
    assert accounts.accounts_enabled() is False
    assert accounts.login("a@b.c", "x") is None
