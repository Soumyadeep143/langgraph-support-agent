"""The FastAPI surface: a ticket, the gate, the approval, and the error paths."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from support_agent.api import app
from support_agent.config import demo_token


def post(client: TestClient, path: str, **kwargs: Any) -> Any:
    """POST with the write gate and an operator identity.

    Every mutating route needs the demo token; approving and escalating also
    need an operator token, which is the permission check in front of a decision.
    """
    headers = {
        **(kwargs.pop("headers", None) or {}),
        "X-Demo-Token": demo_token(),
        "X-Operator-Token": "demo-approver",
    }
    return client.post(path, headers=headers, **kwargs)


@pytest.fixture()
def client() -> Iterator[TestClient]:
    # the context manager runs the lifespan, which is what closes the checkpointer
    with TestClient(app) as test_client:
        yield test_client


def test_health_reports_provider_and_tools(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["provider"] == "stub"
    assert len(body["tools"]) == 6
    assert body["checkpointer"]


def test_tools_endpoint_exposes_schemas(client: TestClient) -> None:
    response = client.get("/tools")
    assert response.status_code == 200
    tools = {tool["name"]: tool for tool in response.json()}
    assert "order_id" in tools["order_lookup"]["args"]
    assert tools["refund_eligibility"]["description"]


def test_refund_round_trip_through_the_api(client: TestClient) -> None:
    created = post(
        client,
        "/tickets",
        json={
            "message": "I want a refund for ORD-1007, the lamp arrived damaged.",
            "thread_id": "api-1",
        },
    )
    assert created.status_code == 200
    body = created.json()
    assert body["status"] == "awaiting_approval"
    assert body["pending_action"]["order_id"] == "ORD-1007"
    assert body["tools_called"] == ["order_lookup", "refund_eligibility"]

    pending = client.get("/tickets/api-1").json()
    assert pending["pending_action"]["amount"] == 89.0
    assert pending["history"][0]["role"] == "customer"

    approved = post(
        client, "/tickets/api-1/approval", json={"decision": "approved", "approver": "ops-lead"}
    )
    assert approved.status_code == 200
    final = approved.json()
    assert final["status"] == "resolved"
    assert "issue_refund" in final["tools_called"]
    assert final["action_result"]["status"] == "issued"

    again = post(client, "/tickets/api-1/approval", json={"decision": "approved"})
    assert again.status_code == 409


def test_second_turn_on_the_same_thread_keeps_memory(client: TestClient) -> None:
    post(client, "/tickets", json={"message": "Where is my order ORD-1001?", "thread_id": "api-2"})
    follow_up = post(
        client, "/tickets", json={"message": "Can I get a refund for it?", "thread_id": "api-2"}
    ).json()
    assert follow_up["order_id"] == "ORD-1001"
    assert follow_up["turn"] == 2


def test_unknown_thread_is_a_404(client: TestClient) -> None:
    assert client.get("/tickets/does-not-exist").status_code == 404


def test_empty_message_is_rejected(client: TestClient) -> None:
    assert post(client, "/tickets", json={"message": ""}).status_code == 422
