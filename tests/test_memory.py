"""Conversation memory across turns, and per-customer memory across threads."""

from __future__ import annotations

from pathlib import Path

from pytest import MonkeyPatch

from support_agent.memory import get_customer_memory
from support_agent.service import SupportAgent


def test_second_turn_resolves_it_to_the_order_from_the_first_turn() -> None:
    agent = SupportAgent()
    first = agent.handle_message("mem-1", "Where is my order ORD-1004?")
    assert first.order_id == "ORD-1004"

    second = agent.handle_message("mem-1", "Thanks. Can I get a refund for it?")
    assert second.intent == "refund_request"
    assert second.order_id == "ORD-1004"
    assert second.tools_called == ["order_lookup", "refund_eligibility"]


def test_a_new_thread_does_not_inherit_the_previous_order() -> None:
    agent = SupportAgent()
    agent.handle_message("mem-2", "Where is my order ORD-1004?")
    other = agent.handle_message("mem-3", "Can I get a refund for it?")
    assert other.order_id != "ORD-1004"


def test_history_keeps_both_sides_of_the_conversation() -> None:
    agent = SupportAgent()
    agent.handle_message("mem-4", "Where is my order ORD-1001?")
    agent.handle_message("mem-4", "How long until it arrives?")
    history = agent.history("mem-4")
    assert [item["role"] for item in history] == ["customer", "agent", "customer", "agent"]


def test_customer_memory_counts_contacts_across_threads() -> None:
    agent = SupportAgent()
    agent.handle_message("mem-5", "Where is my order ORD-1007?", "mei.lin@example.com")
    profile = get_customer_memory().get("CUST-003")
    assert profile["contacts"] == 1
    assert profile["last_intent"] == "order_status"

    agent.handle_message("mem-6", "What is the warranty on the LumenDesk?", "mei.lin@example.com")
    profile = get_customer_memory().get("CUST-003")
    assert profile["contacts"] == 2
    assert profile["last_intent"] == "product_question"


def test_state_summary_reports_pending_action_and_history() -> None:
    agent = SupportAgent()
    agent.handle_message("mem-7", "I want a refund for ORD-1007, the lamp arrived damaged.")
    summary = agent.state_summary("mem-7")
    assert summary["status"] == "awaiting_approval"
    assert summary["pending_action"]["order_id"] == "ORD-1007"
    assert summary["history"][0]["role"] == "customer"


def test_sqlite_checkpointer_survives_a_new_connection(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    """The default checkpointer is on disk, so a second process sees the thread."""
    from support_agent.memory import build_checkpointer, close_checkpointer
    from support_agent.service import SupportAgent

    monkeypatch.setenv("SUPPORT_AGENT_STATE_DIR", str(tmp_path))
    first_saver = build_checkpointer("sqlite")
    assert type(first_saver).__name__ == "SqliteSaver"
    agent = SupportAgent(checkpointer=first_saver)
    agent.handle_message("sqlite-1", "Where is my order ORD-1004?")
    close_checkpointer(first_saver)

    second_saver = build_checkpointer("sqlite")
    other = SupportAgent(checkpointer=second_saver)
    follow_up = other.handle_message("sqlite-1", "Can I get a refund for it?")
    assert follow_up.order_id == "ORD-1004"
    close_checkpointer(second_saver)


def test_closing_an_in_memory_checkpointer_is_a_no_op() -> None:
    from support_agent.memory import build_checkpointer, close_checkpointer

    close_checkpointer(build_checkpointer("memory"))
    close_checkpointer(None)
