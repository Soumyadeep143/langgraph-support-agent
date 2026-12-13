"""Approval safety: the demo token, per-thread serialisation and idempotency.

The console is public, so the routes that change state are gated and the
approval route is serialised per thread. These tests exercise the real code
paths, including two decisions that arrive at the same moment.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from support_agent import audit
from support_agent.api import app
from support_agent.config import DEFAULT_DEMO_TOKEN, demo_token
from support_agent.service import NoPendingApproval, SupportAgent

TOKEN = {"X-Demo-Token": demo_token()}
OPERATOR = {**TOKEN, "X-Operator-Token": "demo-approver"}
REFUND = "I want a refund for ORD-1007, the lamp arrived damaged."


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def _park(client: TestClient, thread_id: str) -> dict[str, Any]:
    response = client.post(
        "/tickets", json={"message": REFUND, "thread_id": thread_id}, headers=OPERATOR
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "awaiting_approval"
    body: dict[str, Any] = response.json()
    return body


# --------------------------------------------------------------------- token
def test_mutating_routes_refuse_a_missing_or_wrong_token(client: TestClient) -> None:
    missing = client.post("/tickets", json={"message": REFUND, "thread_id": "auth-1"})
    assert missing.status_code == 401
    assert missing.json()["detail"]["code"] == "demo_token_required"

    wrong = client.post(
        "/tickets",
        json={"message": REFUND, "thread_id": "auth-1"},
        headers={"X-Demo-Token": "nope"},
    )
    assert wrong.status_code == 401

    _park(client, "auth-1")
    no_token = client.post("/tickets/auth-1/approval", json={"decision": "approved"})
    assert no_token.status_code == 401


def test_the_same_token_unlocks_the_mutating_routes(client: TestClient) -> None:
    _park(client, "auth-2")
    approved = client.post(
        "/tickets/auth-2/approval",
        json={"decision": "approved", "approver": "ops"},
        headers=OPERATOR,
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "resolved"


def test_read_routes_stay_open(client: TestClient) -> None:
    _park(client, "auth-3")
    for path in ("/health", "/config", "/graph", "/tools", "/tickets", "/tickets/auth-3"):
        assert client.get(path).status_code == 200, path


def test_config_publishes_the_token_the_console_sends(client: TestClient) -> None:
    body = client.get("/config").json()
    assert body["demo_token"] == demo_token()
    assert body["demo_token_required"] is True
    assert body["demo_token"] == DEFAULT_DEMO_TOKEN
    assert "not authentication" in body["note"]


# ----------------------------------------------------------------- 409 shape
def test_a_second_decision_gets_a_structured_409(client: TestClient) -> None:
    _park(client, "conc-api-1")
    first = client.post(
        "/tickets/conc-api-1/approval",
        json={"decision": "approved", "approver": "A"},
        headers=OPERATOR,
    )
    assert first.status_code == 200

    second = client.post(
        "/tickets/conc-api-1/approval",
        json={"decision": "rejected", "approver": "B"},
        headers=OPERATOR,
    )
    assert second.status_code == 409
    detail = second.json()["detail"]
    assert detail["code"] == "no_pending_approval"
    assert detail["thread_id"] == "conc-api-1"
    assert "already resolved" in detail["hint"]

    state = client.get("/tickets/conc-api-1").json()
    assert state["status"] == "resolved"
    assert state["approval"]["decision"] == "approved"


# -------------------------------------------------------------- idempotency
def test_repeating_a_decision_with_the_same_key_replays_it(client: TestClient) -> None:
    _park(client, "idem-1")
    body = {"decision": "approved", "approver": "ops", "idempotency_key": "retry-1"}
    first = client.post("/tickets/idem-1/approval", json=body, headers=OPERATOR)
    second = client.post("/tickets/idem-1/approval", json=body, headers=OPERATOR)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["action_result"] == second.json()["action_result"]
    refunds = [
        turn for turn in client.get("/tickets/idem-1").json()["history"] if "RF-" in turn["content"]
    ]
    assert len(refunds) == 1


def test_the_idempotency_header_works_too(client: TestClient) -> None:
    _park(client, "idem-2")
    headers = {**OPERATOR, "Idempotency-Key": "header-key"}
    first = client.post("/tickets/idem-2/approval", json={"decision": "approved"}, headers=headers)
    second = client.post("/tickets/idem-2/approval", json={"decision": "approved"}, headers=headers)
    assert first.status_code == second.status_code == 200
    assert first.json()["action_result"] == second.json()["action_result"]


# --------------------------------------------------------- the real race
def test_two_simultaneous_decisions_serialise_on_the_thread() -> None:
    """Both decisions are released at the same instant, against one agent.

    Without the per-thread lock both would pass the ``pending()`` check and the
    graph would be resumed twice; with it, exactly one wins and the other is
    refused.
    """
    agent = SupportAgent()
    agent.handle_message("race-1", REFUND)

    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, Any]] = []
    guard = threading.Lock()

    def decide(decision: str) -> None:
        barrier.wait(timeout=5)
        try:
            result = agent.resume("race-1", decision, f"reviewer-{decision}")
            record: tuple[str, Any] = ("ok", result)
        except NoPendingApproval as exc:
            record = ("refused", str(exc))
        with guard:
            outcomes.append(record)

    threads = [
        threading.Thread(target=decide, args=(decision,)) for decision in ("approved", "rejected")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert sorted(kind for kind, _ in outcomes) == ["ok", "refused"]

    winner = next(result for kind, result in outcomes if kind == "ok")
    assert winner.status == "resolved"
    summary = agent.state_summary("race-1")
    assert summary["approval"]["decision"] in {"approved", "rejected"}
    # exactly one refund record, whichever decision won
    refunds = [turn for turn in summary["history"] if "RF-" in turn["content"]]
    assert len(refunds) <= 1


def test_two_simultaneous_messages_get_their_own_turns() -> None:
    """The same lock keeps two messages on one thread from sharing a turn number."""
    agent = SupportAgent()
    barrier = threading.Barrier(2)
    turns: list[int] = []
    guard = threading.Lock()

    def send(message: str) -> None:
        barrier.wait(timeout=5)
        result = agent.handle_message("race-2", message)
        with guard:
            turns.append(result.turn)

    threads = [
        threading.Thread(target=send, args=(text,))
        for text in ("Where is ORD-1001?", "And ORD-1004?")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert sorted(turns) == [1, 2]


# --------------------------------------------------------------- simulated
def test_every_tool_is_labelled_simulated(client: TestClient) -> None:
    tools = client.get("/tools").json()
    assert len(tools) == 6
    assert all(tool["kind"] == "simulated" for tool in tools)
    assert all(tool["source"] for tool in tools)
    assert client.get("/health").json()["tools_kind"] == "simulated"


def test_the_pending_action_carries_the_simulated_flag(client: TestClient) -> None:
    body = _park(client, "sim-1")
    action = body["pending_action"]
    assert action["simulated"] is True
    assert action["tool"] == "issue_refund"
    assert action["order_id"] == "ORD-1007"


# -------------------------------------------------------------- audit log
def test_a_decision_is_written_to_the_audit_log(client: TestClient) -> None:
    from support_agent import audit

    audit.reset()
    _park(client, "audit-1")
    client.post(
        "/tickets/audit-1/approval",
        json={"decision": "approved", "approver": "ops-lead", "note": "photo supplied"},
        headers=OPERATOR,
    )

    rows = client.get("/audit", params={"thread_id": "audit-1"}).json()
    assert rows["count"] == 1
    row = rows["rows"][0]
    assert row["decision"] == "approved"
    assert row["approver"] == "ops-lead"
    assert row["note"] == "photo supplied"
    assert row["amount"] == 89.0
    assert row["order_id"] == "ORD-1007"
    assert row["refund_id"].startswith("RF-")
    assert row["executed"] is True
    assert row["simulated"] is True
    assert row["request_id"]


def test_a_refused_decision_is_logged_without_a_refund(client: TestClient) -> None:
    from support_agent import audit

    audit.reset()
    _park(client, "audit-2")
    client.post("/tickets/audit-2/approval", json={"decision": "approved"}, headers=OPERATOR)
    second = client.post(
        "/tickets/audit-2/approval", json={"decision": "rejected"}, headers=OPERATOR
    )
    assert second.status_code == 409

    rows = client.get("/audit", params={"thread_id": "audit-2"}).json()["rows"]
    assert [row["event"] for row in rows] == ["approval_refused", "approval_decision"]
    assert rows[0]["refund_id"] is None


def test_the_audit_log_is_newest_first_and_filterable(client: TestClient) -> None:
    from support_agent import audit

    audit.reset()
    _park(client, "audit-3")
    _park(client, "audit-4")
    client.post("/tickets/audit-3/approval", json={"decision": "rejected"}, headers=OPERATOR)
    client.post("/tickets/audit-4/approval", json={"decision": "approved"}, headers=OPERATOR)

    everything = client.get("/audit").json()["rows"]
    assert [row["thread_id"] for row in everything] == ["audit-4", "audit-3"]
    only_three = client.get("/audit", params={"thread_id": "audit-3"}).json()["rows"]
    assert {row["thread_id"] for row in only_three} == {"audit-3"}


# ------------------------------------------------------- approval SLA + hand-off
def test_a_fresh_approval_is_not_overdue(client: TestClient) -> None:
    body = _park(client, "sla-1")
    assert body["pending_action"]["order_id"] == "ORD-1007"
    summary = client.get("/tickets/sla-1").json()
    assert summary["pending_age_seconds"] is not None
    assert summary["pending_overdue"] is False
    assert summary["approval_sla_minutes"] == 30
    row = next(r for r in client.get("/tickets").json()["tickets"] if r["thread_id"] == "sla-1")
    assert row["overdue"] is False


def test_an_approval_past_the_target_is_flagged_overdue(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _park(client, "sla-2")
    # the clock is injectable, so "two hours later" is a fact, not a sleep
    monkeypatch.setenv("SUPPORT_AGENT_NOW", "2026-12-13T12:00:00+05:30")
    summary = client.get("/tickets/sla-2").json()
    assert summary["pending_age_seconds"] == 7200
    assert summary["pending_overdue"] is True
    row = next(r for r in client.get("/tickets").json()["tickets"] if r["thread_id"] == "sla-2")
    assert row["overdue"] is True


def test_escalating_records_the_hand_off_and_an_audit_row(client: TestClient) -> None:
    from support_agent import audit

    audit.reset()
    _park(client, "esc-1")
    response = client.post(
        "/tickets/esc-1/escalate",
        json={"reason": "waited 40 minutes, nobody on shift", "by": "night-ops"},
        headers=OPERATOR,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["escalation"]["thread_id"] == "esc-1"
    assert body["escalation"]["by"] == "night-ops"

    summary = client.get("/tickets/esc-1").json()
    assert summary["escalation"]["reason"] == "waited 40 minutes, nobody on shift"
    # the approval is still parked: escalating hands it off, it does not decide it
    assert summary["pending_action"]["order_id"] == "ORD-1007"
    assert summary["status"] == "awaiting_approval"

    rows = client.get("/audit", params={"thread_id": "esc-1"}).json()["rows"]
    assert rows[0]["event"] == "approval_escalated"
    assert rows[0]["outcome"] == "escalated"


def test_escalating_needs_a_pending_approval_and_the_token(client: TestClient) -> None:
    _park(client, "esc-2")
    assert client.post("/tickets/esc-2/escalate", json={}).status_code == 401

    client.post("/tickets/esc-2/approval", json={"decision": "rejected"}, headers=OPERATOR)
    settled = client.post("/tickets/esc-2/escalate", json={}, headers=OPERATOR)
    assert settled.status_code == 409
    assert settled.json()["detail"]["code"] == "no_pending_approval"

    missing = client.post("/tickets/nope/escalate", json={}, headers=OPERATOR)
    assert missing.status_code == 404


# --------------------------------------------------------- operator permission
def test_approving_needs_an_operator_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The demo token opens the route; the operator token authorises the decision.

    On a private deployment the demo token does not stand in for an operator.
    """
    monkeypatch.setenv("SUPPORT_AGENT_DEMO_OPEN_APPROVALS", "false")
    _park(client, "perm-1")
    anonymous = client.post(
        "/tickets/perm-1/approval", json={"decision": "approved"}, headers=TOKEN
    )
    assert anonymous.status_code == 401
    assert anonymous.json()["detail"]["code"] == "operator_required"

    # nothing was decided by the refused attempt
    assert client.get("/tickets/perm-1").json()["status"] == "awaiting_approval"


def test_a_viewer_token_cannot_approve(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "SUPPORT_AGENT_OPERATORS",
        '{"watch-only": {"name": "watch only", "role": "viewer"}, '
        '"night-approver": {"name": "night approver", "role": "approver"}}',
    )
    _park(client, "perm-2")
    denied = client.post(
        "/tickets/perm-2/approval",
        json={"decision": "approved"},
        headers={**TOKEN, "X-Operator-Token": "watch-only"},
    )
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "insufficient_role"

    allowed = client.post(
        "/tickets/perm-2/approval",
        json={"decision": "approved"},
        headers={**TOKEN, "X-Operator-Token": "night-approver"},
    )
    assert allowed.status_code == 200


def test_the_audit_row_names_the_token_holder_not_the_typed_name(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "SUPPORT_AGENT_OPERATORS",
        '{"signed-token": {"name": "Priya Raman", "role": "approver"}}',
    )
    audit.reset()
    _park(client, "perm-3")
    response = client.post(
        "/tickets/perm-3/approval",
        json={"decision": "approved", "approver": "somebody else"},
        headers={**TOKEN, "X-Operator-Token": "signed-token"},
    )
    assert response.status_code == 200

    row = client.get("/audit", params={"thread_id": "perm-3"}).json()["rows"][0]
    assert row["operator"] == "Priya Raman"
    assert row["operator_role"] == "approver"
    assert row["approver"] == "somebody else"
    audit.reset()


def test_escalating_needs_an_operator_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_DEMO_OPEN_APPROVALS", "false")
    _park(client, "perm-4")
    refused = client.post("/tickets/perm-4/escalate", json={"reason": "stuck"}, headers=TOKEN)
    assert refused.status_code == 401
    assert refused.json()["detail"]["code"] == "operator_required"


def test_a_private_deployment_does_not_serve_the_operator_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    open_config = client.get("/config").json()
    assert open_config["operator_token"] == "demo-approver"
    assert open_config["demo_open_approvals"] is True
    assert open_config["operator_header"] == "X-Operator-Token"

    monkeypatch.setenv("SUPPORT_AGENT_DEMO_OPEN_APPROVALS", "false")
    private = client.get("/config").json()
    assert private["operator_token"] is None
    assert private["demo_open_approvals"] is False


def test_an_open_demo_still_accepts_the_demo_token_as_the_operator(
    client: TestClient,
) -> None:
    """A console build that predates the operator header must keep working.

    This deployment is a public demo and says so; when it stops serving the
    operator token the demo token stops standing in for one.
    """
    _park(client, "perm-5")
    response = client.post("/tickets/perm-5/approval", json={"decision": "approved"}, headers=TOKEN)
    assert response.status_code == 200

    row = client.get("/audit", params={"thread_id": "perm-5"}).json()["rows"][0]
    assert row["operator"] == "demo operator"
    audit.reset()


def test_a_private_deployment_refuses_the_demo_token_as_an_operator(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_DEMO_OPEN_APPROVALS", "false")
    _park(client, "perm-6")
    response = client.post("/tickets/perm-6/approval", json={"decision": "approved"}, headers=TOKEN)
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "operator_required"
