"""The decision store: file fallback, Postgres selection, and what /health says.

The Postgres path is exercised against the real database during deployment
verification, not here: the suite must run with no database at all. What is
tested here is the contract both implementations share, the selection rules, and
the fallback when a database is configured but unreachable.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from support_agent import audit, escalations, persistence


@pytest.fixture(autouse=True)
def file_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    monkeypatch.delenv("SUPPORT_AGENT_DATABASE_URL", raising=False)
    monkeypatch.setenv("SUPPORT_AGENT_DECISION_STORE", "file")
    monkeypatch.setenv("SUPPORT_AGENT_STATE_DIR", str(tmp_path))
    persistence.reset_store()
    yield
    persistence.reset_store()


def test_audit_rows_are_written_read_newest_first_and_filtered_by_thread(tmp_path: Path) -> None:
    audit.record({"event": "approval_decision", "thread_id": "t-1", "outcome": "approved"})
    audit.record({"event": "approval_refused", "thread_id": "t-2", "outcome": "refused"})

    rows = audit.read(limit=10)
    assert [row["event"] for row in rows] == ["approval_refused", "approval_decision"]
    assert all("ts" in row for row in rows)

    only_one = audit.read(limit=10, thread_id="t-1")
    assert len(only_one) == 1
    assert only_one[0]["thread_id"] == "t-1"


def test_audit_limit_is_honoured() -> None:
    for index in range(5):
        audit.record({"event": "approval_decision", "thread_id": f"t-{index}"})
    assert len(audit.read(limit=2)) == 2


def test_a_corrupt_audit_line_is_skipped_not_fatal(tmp_path: Path) -> None:
    audit.record({"event": "approval_decision", "thread_id": "t-good"})
    path = tmp_path / "audit.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write("{not json}\n")
    audit.record({"event": "approval_escalated", "thread_id": "t-good"})
    rows = audit.read(limit=10)
    assert {row["event"] for row in rows} == {"approval_decision", "approval_escalated"}


def test_escalations_round_trip_and_overwrite(tmp_path: Path) -> None:
    first = escalations.record("t-1", "approval_sla_exceeded", "console operator")
    assert first["by"] == "console operator"
    assert escalations.get("t-1") == first

    second = escalations.record("t-1", "customer_called", "night shift")
    assert escalations.get("t-1") == second
    assert escalations.all_rows()["t-1"]["reason"] == "customer_called"

    assert escalations.get("missing") is None
    assert (tmp_path / "escalations.json").exists()


def test_a_corrupt_escalation_file_reads_as_empty(tmp_path: Path) -> None:
    (tmp_path / "escalations.json").write_text("not json", encoding="utf-8")
    assert escalations.all_rows() == {}
    assert escalations.get("t-1") is None


def test_store_selection_defaults_to_files_without_a_database() -> None:
    store = persistence.decision_store()
    assert store.kind == "file"
    assert persistence.store_info() == {"decision_store": "file", "decisions_durable": False}


def test_a_configured_database_that_cannot_be_reached_falls_back_to_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A URL that cannot connect: the store must degrade, not raise, because a
    # database outage must never stop a decision from being recorded.
    monkeypatch.setenv("SUPPORT_AGENT_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    monkeypatch.setenv("SUPPORT_AGENT_DECISION_STORE", "postgres")
    persistence.reset_store()
    store = persistence.decision_store()
    assert store.kind == "file"


def test_forcing_file_wins_over_a_configured_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    monkeypatch.setenv("SUPPORT_AGENT_DECISION_STORE", "file")
    persistence.reset_store()
    assert persistence.decision_store().kind == "file"


def test_postgres_store_requires_a_url() -> None:
    with pytest.raises(RuntimeError):
        persistence.PostgresDecisionStore()


def test_health_reports_where_decisions_live() -> None:
    from fastapi.testclient import TestClient

    from support_agent.api import app

    body = TestClient(app).get("/health").json()
    assert body["decision_store"] == "file"
    assert body["decisions_durable"] is False


def test_the_file_store_writes_jsonl_the_report_can_read(tmp_path: Path) -> None:
    audit.record({"event": "approval_decision", "thread_id": "t-1", "approver": "operator"})
    line = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").strip().splitlines()[0]
    row = json.loads(line)
    assert row["approver"] == "operator"
    assert row["event"] == "approval_decision"
