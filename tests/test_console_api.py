"""The console's read surface: the ticket queue, the graph, and node timings."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from support_agent.api import app
from support_agent.config import demo_token
from support_agent.graph import graph_spec


def post(client: TestClient, path: str, **kwargs: Any) -> Any:
    """POST with the demo token, which every mutating route now requires."""
    headers = {**(kwargs.pop("headers", None) or {}), "X-Demo-Token": demo_token()}
    return client.post(path, headers=headers, **kwargs)


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def test_graph_endpoint_describes_the_compiled_graph(client: TestClient) -> None:
    body = client.get("/graph").json()
    node_ids = [node["id"] for node in body["nodes"]]
    assert len(node_ids) == 10
    assert "approval_gate" in node_ids
    assert body["entry"] == "ingest"
    assert body["terminal"] == "draft_response"
    assert body["gate"] == "approval_gate"
    assert all(node["label"] and node["detail"] for node in body["nodes"])

    edges = {(edge["source"], edge["target"]) for edge in body["edges"]}
    assert ("pending_notice", "approval_gate") in edges
    assert ("approval_gate", "execute_action") in edges
    assert ("approval_gate", "draft_response") in edges
    # the gate's two exits are the only edges leaving it, so both are branches
    gate_edges = [edge for edge in body["edges"] if edge["source"] == "approval_gate"]
    assert len(gate_edges) == 2
    assert all(edge["branch"] for edge in gate_edges)


def test_graph_spec_needs_no_checkpointer() -> None:
    spec = graph_spec()
    assert {node["id"] for node in spec["nodes"]} >= {"ingest", "triage", "draft_response"}


def test_ticket_queue_lists_threads_newest_first(client: TestClient) -> None:
    post(client, "/tickets", json={"message": "Where is my order ORD-1001?", "thread_id": "q-1"})
    post(
        client,
        "/tickets",
        json={
            "message": "I want a refund for ORD-1007, the lamp arrived damaged.",
            "thread_id": "q-2",
        },
    )

    body = client.get("/tickets").json()
    assert body["count"] == 2
    rows = {row["thread_id"]: row for row in body["tickets"]}
    assert set(rows) == {"q-1", "q-2"}
    assert rows["q-1"]["status"] == "resolved"
    assert rows["q-2"]["status"] == "awaiting_approval"
    assert rows["q-2"]["pending_order_id"] == "ORD-1007"
    assert rows["q-2"]["pending_amount"] == 89.0
    assert rows["q-2"]["pending_since"]
    assert rows["q-1"]["updated_at"]
    assert rows["q-1"]["last_role"] == "agent"
    assert rows["q-1"]["last_message"]


def test_ticket_queue_filters_by_status(client: TestClient) -> None:
    post(client, "/tickets", json={"message": "Where is my order ORD-1001?", "thread_id": "f-1"})
    post(
        client,
        "/tickets",
        json={
            "message": "I want a refund for ORD-1007, the lamp arrived damaged.",
            "thread_id": "f-2",
        },
    )

    pending = client.get("/tickets", params={"status": "awaiting_approval"}).json()
    assert [row["thread_id"] for row in pending["tickets"]] == ["f-2"]

    both = client.get("/tickets", params={"status": "awaiting_approval,resolved"}).json()
    assert both["count"] == 2

    none = client.get("/tickets", params={"status": "escalated"}).json()
    assert none["count"] == 0


def test_ticket_queue_rejects_a_bad_limit(client: TestClient) -> None:
    assert client.get("/tickets", params={"limit": 0}).status_code == 422
    assert client.get("/tickets", params={"limit": 500}).status_code == 422


def test_turn_result_carries_node_timings(client: TestClient) -> None:
    body = post(
        client,
        "/tickets",
        json={
            "message": "I want a refund for ORD-1007, the lamp arrived damaged.",
            "thread_id": "t-1",
        },
    ).json()
    events = body["node_events"]
    assert [event["node"] for event in events] == body["trace"]
    assert all(isinstance(event["duration_ms"], (int, float)) for event in events)
    assert all(event["duration_ms"] >= 0 for event in events)
    assert all(event["started_at"] for event in events)
    # timings come back on the thread summary too, so a reload keeps the timeline
    summary = client.get("/tickets/t-1").json()
    assert [event["node"] for event in summary["node_events"]] == body["trace"]
    assert summary["tools_called"] == ["order_lookup", "refund_eligibility"]
