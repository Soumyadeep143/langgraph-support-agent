"""The LangGraph state graph.

    START
      |
    ingest            normalize ticket, resolve customer/order, reset turn state
      |
    triage            intent + urgency + sentiment (LLM, or deterministic rules)
      |
      +-- order intents ----> order_lookup ---+-- action intents --> policy_check
      |                                       +-- others ---------> draft_response
      +-- kb intents -------> kb_search ------+-- no hits --------> escalate
      |                                       +-- hits -----------> draft_response
      +-- complaint/unknown -> escalate

    policy_check -- eligible --> approval_gate ==(human interrupt)==> execute_action
                 -- not eligible --> draft_response   (or escalate, for billing)
                 -- rejected --> draft_response

The approval gate is a real graph suspension (``langgraph.types.interrupt``), not
a flag: the run stops, state is checkpointed, and it resumes only when a caller
sends a decision through ``Command(resume=...)``.
"""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from . import nodes
from .state import ACTION_INTENTS, KB_INTENTS, ORDER_INTENTS, SupportState


def route_after_triage(state: SupportState) -> str:
    intent = state.get("intent", "unknown")
    if intent in ORDER_INTENTS:
        return "order_lookup"
    if intent in KB_INTENTS:
        return "kb_search"
    return "escalate"


def route_after_order_lookup(state: SupportState) -> str:
    if state.get("needs_clarification"):
        return "draft_response"
    return "policy_check" if state.get("intent") in ACTION_INTENTS else "draft_response"


def route_after_policy(state: SupportState) -> str:
    if state.get("pending_action"):
        return "pending_notice"
    if state.get("intent") == "billing_dispute":
        return "escalate"
    return "draft_response"


def route_after_approval(state: SupportState) -> str:
    decision = (state.get("approval") or {}).get("decision")
    return "execute_action" if decision == "approved" else "draft_response"


def route_after_kb(state: SupportState) -> str:
    if not state.get("kb_hits"):
        return "escalate"
    return "draft_response"


def build_graph(
    checkpointer: BaseCheckpointSaver[Any] | None = None, *, compile: bool = True
) -> Any:
    """Assemble and (by default) compile the graph."""
    builder = StateGraph(SupportState)

    builder.add_node("ingest", nodes.ingest)
    builder.add_node("triage", nodes.triage_node)
    builder.add_node("order_lookup", nodes.order_lookup_node)
    builder.add_node("kb_search", nodes.kb_search_node)
    builder.add_node("policy_check", nodes.policy_check_node)
    builder.add_node("pending_notice", nodes.pending_notice)
    builder.add_node("approval_gate", nodes.approval_gate)
    builder.add_node("execute_action", nodes.execute_action)
    builder.add_node("escalate", nodes.escalate_node)
    builder.add_node("draft_response", nodes.draft_response)

    builder.add_edge(START, "ingest")
    builder.add_edge("ingest", "triage")
    builder.add_conditional_edges(
        "triage",
        route_after_triage,
        {"order_lookup": "order_lookup", "kb_search": "kb_search", "escalate": "escalate"},
    )
    builder.add_conditional_edges(
        "order_lookup",
        route_after_order_lookup,
        {"policy_check": "policy_check", "draft_response": "draft_response"},
    )
    builder.add_conditional_edges(
        "policy_check",
        route_after_policy,
        {
            "pending_notice": "pending_notice",
            "draft_response": "draft_response",
            "escalate": "escalate",
        },
    )
    builder.add_edge("pending_notice", "approval_gate")
    builder.add_conditional_edges(
        "approval_gate",
        route_after_approval,
        {"execute_action": "execute_action", "draft_response": "draft_response"},
    )
    builder.add_conditional_edges(
        "kb_search",
        route_after_kb,
        {"escalate": "escalate", "draft_response": "draft_response"},
    )
    builder.add_edge("escalate", "draft_response")
    builder.add_edge("execute_action", "draft_response")
    builder.add_edge("draft_response", END)

    return builder.compile(checkpointer=checkpointer) if compile else builder


def graph_mermaid(checkpointer: BaseCheckpointSaver[Any] | None = None) -> str:
    """Mermaid source for the graph, handy for the README or a slide."""
    return str(build_graph(checkpointer=checkpointer).get_graph().draw_mermaid())
