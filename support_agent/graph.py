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

import functools
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from . import nodes
from .state import ACTION_INTENTS, KB_INTENTS, ORDER_INTENTS, SupportState

# Human-readable metadata for every node. The console renders the workflow from
# the compiled graph plus this map, so the picture on screen cannot drift away
# from the graph the service actually runs.
NODE_INFO: dict[str, dict[str, str]] = {
    "ingest": {
        "label": "Ingest",
        "detail": "Resolve the customer and the order, reset per-turn state",
        "group": "input",
    },
    "triage": {
        "label": "Triage",
        "detail": "Classify intent, urgency and sentiment",
        "group": "decide",
    },
    "order_lookup": {
        "label": "Order lookup",
        "detail": "Read the order from the store",
        "group": "tool",
    },
    "kb_search": {
        "label": "Knowledge base",
        "detail": "Search policy and help articles",
        "group": "tool",
    },
    "policy_check": {
        "label": "Policy check",
        "detail": "Apply refund and cancellation rules",
        "group": "tool",
    },
    "pending_notice": {
        "label": "Stage action",
        "detail": "Stage the action and tell the customer it is waiting",
        "group": "gate",
    },
    "approval_gate": {
        "label": "Approval gate",
        "detail": "Suspend the graph for a human decision",
        "group": "gate",
    },
    "execute_action": {
        "label": "Execute action",
        "detail": "Carry out the approved action",
        "group": "act",
    },
    "escalate": {
        "label": "Escalate",
        "detail": "Hand the ticket to a person",
        "group": "exit",
    },
    "draft_response": {
        "label": "Draft reply",
        "detail": "Compose the customer-facing answer",
        "group": "output",
    },
}


def _timed(name: str, fn: Callable[[SupportState], dict[str, Any]]) -> Any:
    """Wrap a node so it records when it started and how long it took.

    The event is appended to ``node_events`` the same way each node appends to
    ``trace``: read what is there, add one, return it. A node that raises (the
    approval gate raises on ``interrupt``) records nothing, because it did not
    finish; the console reads the gate's waiting state from the run status.
    """

    @functools.wraps(fn)
    def run(state: SupportState) -> dict[str, Any]:
        started_at = datetime.now(timezone.utc)
        started = time.perf_counter()
        result = fn(state)
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        update = dict(result or {})
        base = update.get("node_events")
        if base is None:
            base = list(state.get("node_events") or [])
        update["node_events"] = [
            *base,
            {
                "node": name,
                "started_at": started_at.isoformat(timespec="milliseconds"),
                "duration_ms": elapsed,
            },
        ]
        return update

    return run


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

    for name, fn in (
        ("ingest", nodes.ingest),
        ("triage", nodes.triage_node),
        ("order_lookup", nodes.order_lookup_node),
        ("kb_search", nodes.kb_search_node),
        ("policy_check", nodes.policy_check_node),
        ("pending_notice", nodes.pending_notice),
        ("approval_gate", nodes.approval_gate),
        ("execute_action", nodes.execute_action),
        ("escalate", nodes.escalate_node),
        ("draft_response", nodes.draft_response),
    ):
        builder.add_node(name, _timed(name, fn))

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


def graph_spec(checkpointer: BaseCheckpointSaver[Any] | None = None) -> dict[str, Any]:
    """Nodes and edges of the compiled graph, with the labels the console shows.

    Read from the compiled graph rather than a hand-written copy, so the
    workflow view is the graph the service runs. Edges into and out of the
    synthetic start/end nodes become ``entry`` and ``terminal``.
    """
    compiled = build_graph(checkpointer=checkpointer).get_graph()
    nodes: list[dict[str, Any]] = []
    for node_id in compiled.nodes:
        if node_id in ("__start__", "__end__"):
            continue
        info = NODE_INFO.get(node_id, {})
        nodes.append(
            {
                "id": node_id,
                "label": info.get("label", node_id),
                "detail": info.get("detail", ""),
                "group": info.get("group", "process"),
            }
        )
    edges = [
        {"source": edge.source, "target": edge.target}
        for edge in compiled.edges
        if edge.source != "__start__" and edge.target != "__end__"
    ]
    out_degree: dict[str, int] = {}
    for edge in edges:
        out_degree[edge["source"]] = out_degree.get(edge["source"], 0) + 1
    for edge in edges:
        edge["branch"] = out_degree[edge["source"]] > 1
    return {
        "nodes": nodes,
        "edges": edges,
        "entry": "ingest",
        "terminal": "draft_response",
        "gate": "approval_gate",
    }
