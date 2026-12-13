"""Checkpointer selection: Postgres when configured, SQLite as the fallback.

The live database is exercised separately (it is not available in CI), but the
selection rules and the fallback path are pure logic and belong in the suite.
"""

from __future__ import annotations

from typing import Any

import pytest
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from support_agent import memory


def test_postgres_is_chosen_when_a_database_is_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_DATABASE_URL", "postgresql://user:secret@db.example/support")
    monkeypatch.delenv("SUPPORT_AGENT_CHECKPOINTER", raising=False)
    sentinel = InMemorySaver()
    called: list[str] = []

    def fake_saver() -> BaseCheckpointSaver[Any]:
        called.append("postgres")
        return sentinel

    monkeypatch.setattr(memory, "_postgres_saver", fake_saver)
    assert memory.build_checkpointer() is sentinel
    assert called == ["postgres"]


def test_an_explicit_choice_still_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_DATABASE_URL", "postgresql://user:secret@db.example/support")
    monkeypatch.setenv("SUPPORT_AGENT_CHECKPOINTER", "memory")
    assert type(memory.build_checkpointer()).__name__ == "InMemorySaver"


def test_a_broken_database_falls_back_instead_of_failing_to_boot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pytest.TempPathFactory
) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_DATABASE_URL", "postgresql://user:secret@127.0.0.1:1/none")
    monkeypatch.delenv("SUPPORT_AGENT_CHECKPOINTER", raising=False)
    monkeypatch.setenv("SUPPORT_AGENT_STATE_DIR", str(tmp_path))

    def explode() -> BaseCheckpointSaver[Any]:
        raise RuntimeError("connection refused")

    monkeypatch.setattr(memory, "_postgres_saver", explode)
    saver = memory.build_checkpointer()
    assert type(saver).__name__ in {"SqliteSaver", "InMemorySaver"}
    assert memory.checkpointer_info(saver)["durable"] is False


def test_health_reports_where_state_lives() -> None:
    info = memory.checkpointer_info(InMemorySaver())
    assert info["checkpointer"] == "InMemorySaver"
    assert info["durable"] is False
    assert "disk" in info["durable_why"]
