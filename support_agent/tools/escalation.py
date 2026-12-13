"""Human handoff tool."""

from __future__ import annotations

from typing import Any

from langchain_core.tools import tool

from .store import get_store

QUEUES = {
    "complaint": "tier2_relations",
    "account_access": "identity_verification",
    "technical_issue": "hardware_support",
    "billing_dispute": "billing_operations",
}


@tool
def create_escalation(
    thread_id: str,
    reason: str,
    summary: str = "",
    priority: str = "normal",
    queue: str = "",
) -> dict[str, Any]:
    """Hand a ticket to a human queue and return the handoff reference.

    Use when the customer asks for a person, when the issue needs identity
    verification or ledger access, or when no knowledge-base article answers the
    question. Returns an escalation id, the queue it landed in and the response
    SLA.

    Args:
        thread_id: Conversation reference, so the human sees the history.
        reason: Short machine-readable reason, e.g. "customer_requested_human".
        summary: One or two sentences of context for the human agent.
        priority: "high" or "normal".
        queue: Target queue; defaults to the queue for the ticket's reason.
    """
    store = get_store()
    queue_name = queue or QUEUES.get(reason, "tier2_general")
    priority_name = priority if priority in {"high", "normal"} else "normal"
    record = store.record_escalation(
        thread_id=thread_id or "unknown",
        reason=reason,
        summary=summary,
        queue=queue_name,
        priority=priority_name,
    )
    record["handoff"] = (
        f"Escalated to {queue_name} as {record['escalation_id']} "
        f"(SLA {record['sla_hours']}h)."
    )
    return record
