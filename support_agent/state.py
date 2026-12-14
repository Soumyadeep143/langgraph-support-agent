"""The graph state.

Conversation memory lives in ``messages`` (reduced with ``add_messages`` and
persisted by the checkpointer per ``thread_id``). Everything else is per-turn
working memory that the ``ingest`` node resets so each ticket is triaged fresh.
"""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class SupportState(TypedDict, total=False):
    # --- conversation memory (persisted across turns by the checkpointer) ---
    messages: Annotated[list[AnyMessage], add_messages]
    thread_id: str
    turn: int
    customer_email: str | None
    customer_id: str | None
    order_id: str | None
    prior_intents: list[str]

    # --- current ticket ---
    ticket: str
    entities: dict[str, Any]

    # --- triage ---
    intent: str
    confidence: float
    urgency: str
    sentiment: str
    rationale: str
    triage_source: str

    # --- tool layer (reset each turn) ---
    tool_calls: list[dict[str, Any]]
    tool_results: dict[str, Any]
    kb_hits: list[dict[str, Any]]

    needs_clarification: bool

    # --- approval gate ---
    requires_approval: bool
    pending_action: dict[str, Any] | None
    approval: dict[str, Any] | None
    # When the gate asked for a decision, so a queue row can report the wait
    # without reading the interrupt payload.
    approval_requested_at: str | None
    action_result: dict[str, Any] | None
    escalation: dict[str, Any] | None

    # --- output ---
    response: str
    status: str
    trace: list[str]
    # one entry per node that finished this turn: {node, started_at, duration_ms}.
    # The graph wraps every node (see ``graph._timed``) so the console can show a
    # real timeline with real durations instead of a guessed one.
    node_events: list[dict[str, Any]]


INTENTS = (
    "cancel_order",
    "refund_request",
    "billing_dispute",
    "account_access",
    "complaint",
    "technical_issue",
    "order_status",
    "product_question",
    "unknown",
)

ORDER_INTENTS = ("order_status", "refund_request", "cancel_order", "billing_dispute")
ACTION_INTENTS = ("refund_request", "cancel_order", "billing_dispute")
KB_INTENTS = ("product_question", "technical_issue", "account_access")

STATUSES = ("resolved", "awaiting_approval", "escalated")
