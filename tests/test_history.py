"""Workflow history: the checkpointer's own record of what the graph did.

The console's "workflow history" has to be the same record the resume depends on,
not a second story assembled beside it. These tests read it from the API and
check it against what the graph actually ran.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from support_agent.api import app
from support_agent.config import demo_token

REFUND = "I want a refund for ORD-1007, the lamp arrived damaged."


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def headers() -> dict[str, str]:
    return {"X-Demo-Token": demo_token()}


def park(client: TestClient, thread_id: str) -> dict[str, Any]:
    response = client.post(
        "/tickets", json={"message": REFUND, "thread_id": thread_id}, headers=headers()
    )
    assert response.status_code == 200, response.text
    payload: dict[str, Any] = response.json()
    return payload


def test_the_history_is_the_checkpointers_record(client: TestClient) -> None:
    park(client, "h-1")
    body = client.get("/tickets/h-1/history").json()
    assert body["count"] > 0
    assert body["source"].startswith("the checkpointer")
    steps = body["steps"]
    # Newest first, with real step numbers and the nodes that wrote.
    assert all("step" in row for row in steps)
    ran = {row["ran"] for row in steps if row["ran"]}
    assert "ingest" in ran
    assert "order_lookup" in ran
    # A parked thread ends with the gate as the next node.
    assert steps[0]["next"] == ["approval_gate"]


def test_the_history_shows_the_resume_after_a_decision(client: TestClient) -> None:
    park(client, "h-2")
    before = client.get("/tickets/h-2/history").json()["count"]
    decided = client.post("/tickets/h-2/approval", json={"decision": "approved"}, headers=headers())
    assert decided.status_code == 200, decided.text
    after = client.get("/tickets/h-2/history").json()
    assert after["count"] > before
    ran = {row["ran"] for row in after["steps"] if row["ran"]}
    assert "execute_action" in ran


def test_reading_history_does_not_disturb_a_parked_thread(client: TestClient) -> None:
    park(client, "h-3")
    client.get("/tickets/h-3/history")
    client.get("/tickets/h-3/history")
    assert client.get("/tickets/h-3").json()["status"] == "awaiting_approval"


def test_history_honours_the_limit(client: TestClient) -> None:
    park(client, "h-4")
    assert client.get("/tickets/h-4/history?limit=2").json()["count"] == 2


def test_history_for_an_unknown_thread_is_a_404(client: TestClient) -> None:
    assert client.get("/tickets/nope/history").status_code == 404
