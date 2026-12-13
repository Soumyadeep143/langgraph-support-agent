"""The human approval gate: nothing irreversible happens without a decision."""

from __future__ import annotations

import pytest

from support_agent.graph import build_graph
from support_agent.memory import build_checkpointer
from support_agent.service import NoPendingApproval
from support_agent.tools.store import get_store


def test_eligible_refund_parks_at_the_gate_without_executing() -> None:
    from support_agent.service import SupportAgent

    agent = SupportAgent()
    result = agent.handle_message(
        "gate-1", "I want a refund for ORD-1007, the lamp arrived damaged."
    )

    assert result.status == "awaiting_approval"
    assert result.requires_approval is True
    pending = result.pending_action
    assert pending is not None
    assert pending["type"] == "refund"
    assert pending["amount"] == 89.0
    assert pending["order_id"] == "ORD-1007"
    assert "approve" in result.response.lower()
    assert "issue_refund" not in result.tools_called
    order = get_store().get_order("ORD-1007")
    assert order is not None and order["refunds"] == []


def test_approval_executes_the_refund_exactly_once() -> None:
    from support_agent.service import SupportAgent

    agent = SupportAgent()
    agent.handle_message("gate-2", "I want a refund for ORD-1007, the lamp arrived damaged.")
    result = agent.resume("gate-2", "approved", approver="ops-lead")

    assert result.status == "resolved"
    assert result.tools_called[-1] == "issue_refund"
    approval = result.approval
    assert approval is not None
    assert approval["decision"] == "approved"
    assert approval["approver"] == "ops-lead"
    order = get_store().get_order("ORD-1007")
    assert order is not None
    refunds = order["refunds"]
    assert len(refunds) == 1
    assert refunds[0]["amount"] == 89.0
    assert refunds[0]["approver"] == "ops-lead"

    with pytest.raises(NoPendingApproval):
        agent.resume("gate-2", "approved")


def test_rejection_leaves_the_order_untouched() -> None:
    from support_agent.service import SupportAgent

    agent = SupportAgent()
    agent.handle_message("gate-3", "Please cancel order ORD-1012, I ordered it by mistake.")
    result = agent.resume("gate-3", "rejected", approver="ops-lead", note="address confirmed twice")

    assert result.status == "resolved"
    approval = result.approval
    assert approval is not None
    assert approval["decision"] == "rejected"
    assert "cancel_order" not in result.tools_called
    order = get_store().get_order("ORD-1012")
    assert order is not None and order["status"] == "processing"
    assert "did not approve" in result.response


def test_ineligible_refund_never_reaches_the_gate() -> None:
    from support_agent.service import SupportAgent

    agent = SupportAgent()
    result = agent.handle_message("gate-4", "I'd like my money back for ORD-1004.")
    assert result.status == "resolved"
    assert result.pending_action is None
    assert agent.pending("gate-4") is None


def test_resume_on_a_thread_without_a_pending_action_is_refused() -> None:
    from support_agent.service import SupportAgent

    agent = SupportAgent()
    agent.handle_message("gate-5", "Where is my order ORD-1001?")
    with pytest.raises(NoPendingApproval):
        agent.resume("gate-5", "approved")


def test_execute_action_is_only_reachable_through_the_gate() -> None:
    graph = build_graph(build_checkpointer("memory"))
    edges = graph.get_graph().edges
    predecessors = {edge.source for edge in edges if edge.target == "execute_action"}
    assert predecessors == {"approval_gate"}


def test_gate_node_refuses_to_execute_without_an_approval() -> None:
    """Defence in depth: even a direct call to the executor refuses."""
    from support_agent.nodes import execute_action

    result = execute_action(
        {"pending_action": {"type": "refund", "order_id": "ORD-1007", "amount": 89.0}}
    )
    action_result = result["action_result"]
    assert isinstance(action_result, dict)
    assert action_result["status"] == "refused"
    order = get_store().get_order("ORD-1007")
    assert order is not None and order["refunds"] == []
