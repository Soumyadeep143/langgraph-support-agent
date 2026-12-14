"""Graph nodes.

Flow: ingest -> triage -> (order_lookup | kb_search | escalate) -> policy_check
-> approval_gate (human interrupt) -> execute_action -> draft_response.

Every node is a pure function of state that returns a partial state update, so
the graph is replayable: LangGraph re-runs ``approval_gate`` from the top when a
human resumes it, and nothing outside state has been touched before the
interrupt.
"""

from __future__ import annotations

import re
from typing import Any

from langchain_core.messages import AIMessage
from langgraph.types import interrupt

from .config import now
from .llm import get_client
from .memory import get_customer_memory
from .state import SupportState
from .tools import TOOL_KIND, TOOL_MAP
from .tools.escalation import QUEUES
from .tools.store import get_store
from .triage import extract_entities, infer_condition, mentions_prior_order, triage

CITATION_RE = re.compile(r"\bKB-[A-Z]+-\d+\b")
APPROVE_WORDS = {"approved", "approve", "yes", "ok", "y", "true"}

ESCALATION_REASONS = {
    "complaint": "customer_requested_human",
    "account_access": "identity_verification_required",
    "technical_issue": "no_kb_answer",
    "product_question": "no_kb_answer",
    "billing_dispute": "ledger_review_required",
    "unknown": "triage_uncertain",
}


# Reads may be retried: a transient failure costs a second call, nothing else.
# The two irreversible tools are deliberately absent. Retrying issue_refund after
# a failure that happened *after* the write would refund twice, so a failure
# there is surfaced, never repeated.
RETRYABLE_TOOLS = frozenset(
    {"order_lookup", "refund_eligibility", "kb_search", "create_escalation"}
)
TOOL_RETRIES = 1


def call_tool(name: str, args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Invoke a LangChain tool and return (result, call record) without raising.

    A read tool gets one retry, and the record says how many attempts it took so
    the console shows a recovered failure instead of hiding it. An irreversible
    tool gets exactly one attempt.
    """
    tool = TOOL_MAP[name]
    allowed = TOOL_RETRIES if name in RETRYABLE_TOOLS else 0
    attempts = 0
    last_error: str | None = None
    while attempts <= allowed:
        attempts += 1
        try:
            result = tool.invoke(args)
            return result, {
                "name": name,
                "args": args,
                "ok": True,
                "attempts": attempts,
                "retried": attempts > 1,
            }
        except Exception as exc:  # noqa: BLE001 - a tool failure becomes a recorded result
            last_error = f"{type(exc).__name__}: {exc}"
            if attempts > allowed:
                break
    return {"error": last_error or "tool failed", "failed": True}, {
        "name": name,
        "args": args,
        "ok": False,
        "attempts": attempts,
        "retried": attempts > 1,
        "error": last_error,
    }


def _with_call(state: SupportState, call: dict[str, Any], key: str, result: Any) -> dict[str, Any]:
    return {
        "tool_calls": list(state.get("tool_calls", [])) + [call],
        "tool_results": {**state.get("tool_results", {}), key: result},
    }


# --------------------------------------------------------------------- ingest
def ingest(state: SupportState) -> dict[str, Any]:
    """Normalize the ticket, resolve who and what it is about, reset turn state."""
    text = (state.get("ticket") or "").strip()
    store = get_store()
    entities = extract_entities(text)

    customer_email = entities["email"] or state.get("customer_email")
    customer_id = entities["customer_id"]
    if not customer_id and customer_email:
        customer = store.find_customer(email=customer_email)
        customer_id = customer["customer_id"] if customer else None
    if not customer_id:
        customer_id = state.get("customer_id")
    if not customer_email and customer_id:
        customer = store.find_customer(customer_id=customer_id)
        customer_email = customer["email"] if customer else None

    order_id = entities["order_id"]
    order_source = "explicit" if order_id else None
    if not order_id and state.get("order_id") and mentions_prior_order(text):
        order_id = state["order_id"]
        order_source = "thread_memory"

    return {
        "ticket": text,
        "entities": {
            **entities,
            "condition": infer_condition(text),
            "order_source": order_source,
        },
        "customer_email": customer_email,
        "customer_id": customer_id,
        "order_id": order_id,
        # per-turn working memory is reset so each ticket triages from scratch
        "intent": "",
        "confidence": 0.0,
        "urgency": "normal",
        "sentiment": "neutral",
        "rationale": "",
        "triage_source": "",
        "triage_scores": {},
        "tool_calls": [],
        "tool_results": {},
        "kb_hits": [],
        "needs_clarification": False,
        "requires_approval": False,
        "pending_action": None,
        "approval": None,
        "action_result": None,
        "escalation": None,
        "response": "",
        "status": "",
        "memory_note": "",
        "trace": ["ingest"],
        "node_events": [],
    }


# --------------------------------------------------------------------- triage
def triage_node(state: SupportState) -> dict[str, Any]:
    """Classify intent, urgency and sentiment (LLM when configured, rules otherwise)."""
    result = triage(state.get("ticket", ""), get_client())
    prior = list(state.get("prior_intents", []))
    if result.intent not in prior:
        prior.append(result.intent)
    return {
        "intent": result.intent,
        "confidence": result.confidence,
        "urgency": result.urgency,
        "sentiment": result.sentiment,
        "rationale": result.rationale,
        "triage_source": result.source,
        "triage_scores": result.scores,
        "prior_intents": prior,
        "trace": list(state.get("trace", [])) + ["triage"],
    }


# ---------------------------------------------------------------- tool nodes
def order_lookup_node(state: SupportState) -> dict[str, Any]:
    result, call = call_tool(
        "order_lookup",
        {
            "order_id": state.get("order_id") or "",
            "customer_email": state.get("customer_email") or "",
            "customer_id": state.get("customer_id") or "",
            "hint": state.get("ticket") or "",
        },
    )
    updates: dict[str, Any] = _with_call(state, call, "order_lookup", result)
    if call.get("ok") is False:
        # the lookup failed twice: hand it to a person rather than answer from
        # nothing. No order id is invented and nothing is staged.
        updates.update(
            {
                "status": "escalated",
                "escalation": {
                    "reason": "order_lookup_failed",
                    "queue": "tier2_orders",
                    "summary": (
                        "The order lookup failed after a retry, so this ticket went to a person "
                        "instead of being answered from a guess."
                    ),
                    "tool_error": result.get("error"),
                },
                "trace": list(state.get("trace", [])) + ["order_lookup"],
            }
        )
        return updates
    if result.get("found"):
        order = result["order"]
        updates.update(
            {
                "order_id": order["order_id"],
                "customer_id": order["customer_id"],
                "customer_email": order.get("email") or state.get("customer_email"),
            }
        )
    # Never move money on a guessed order: when the only match was "your latest
    # order" and the account has several, ask which one before doing anything.
    if (
        result.get("matched_by") == "latest_order_for_customer"
        and int(result.get("orders_on_account") or 0) > 1
        and state.get("intent") in {"refund_request", "cancel_order", "billing_dispute"}
    ):
        updates["needs_clarification"] = True
    updates["trace"] = list(state.get("trace", [])) + ["order_lookup"]
    return updates


def kb_search_node(state: SupportState) -> dict[str, Any]:
    result, call = call_tool("kb_search", {"query": state.get("ticket", ""), "top_k": 3})
    hits = result.get("hits", []) if isinstance(result, dict) else []
    return {
        **_with_call(state, call, "kb_search", result),
        # a failed search has no hits, and no hits routes to a person already
        "kb_hits": hits,
        "trace": list(state.get("trace", [])) + ["kb_search"],
    }


def policy_check_node(state: SupportState) -> dict[str, Any]:
    """Run the policy tools and stage an action when the policy allows one."""
    store = get_store()
    intent = state.get("intent", "")
    condition = (state.get("entities") or {}).get("condition", {})
    order = store.get_order(state.get("order_id"))
    updates: dict[str, Any] = {}
    kb_hits = list(state.get("kb_hits", []))
    tool_calls = list(state.get("tool_calls", []))
    tool_results = dict(state.get("tool_results", {}))

    if intent == "billing_dispute":
        billing_query = f"duplicate charge billing policy {state.get('ticket', '')[:200]}"
        result, call = call_tool("kb_search", {"query": billing_query, "top_k": 2})
        tool_calls.append(call)
        tool_results["kb_search"] = result
        kb_hits = result.get("hits", []) if isinstance(result, dict) else []

    kind = {"cancel_order": "cancel", "billing_dispute": "credit"}.get(intent, "refund")
    eligibility, call = call_tool(
        "refund_eligibility",
        {
            "order_id": state.get("order_id") or "",
            "kind": kind,
            "reason": state.get("ticket", "")[:400],
            "defective": bool(condition.get("defective")),
            "opened": bool(condition.get("opened")) or bool((order or {}).get("opened")),
        },
    )
    tool_calls.append(call)
    tool_results["refund_eligibility"] = eligibility
    updates.update({"tool_calls": tool_calls, "tool_results": tool_results, "kb_hits": kb_hits})

    if isinstance(eligibility, dict) and eligibility.get("eligible"):
        action_type = {"cancel": "cancel", "credit": "credit"}.get(kind, "refund")
        updates["pending_action"] = {
            "type": action_type,
            "order_id": eligibility.get("order_id"),
            "amount": eligibility.get("amount", 0.0),
            "currency": eligibility.get("currency", "USD"),
            "reason_code": eligibility.get("reason_code"),
            "explanation": eligibility.get("explanation"),
            "policy_refs": eligibility.get("policy_refs", []),
        }
        updates["requires_approval"] = True

    updates["trace"] = list(state.get("trace", [])) + ["policy_check"]
    return updates


# --------------------------------------------------------------- approval gate
def approval_gate(state: SupportState) -> dict[str, Any]:
    """Stop the graph and wait for a human decision on the staged action.

    ``interrupt`` suspends the run and hands the payload to the caller (CLI or
    HTTP). Nothing irreversible has happened yet: the tools in ``execute_action``
    are the only ones that move money, and they are unreachable without an
    approved resume.
    """
    pending = state.get("pending_action") or {}
    action_tool = "cancel_order" if pending.get("type") == "cancel" else "issue_refund"
    requested_at = now().isoformat(timespec="seconds")
    payload = {
        "type": "approval_request",
        "thread_id": state.get("thread_id", ""),
        "requested_at": requested_at,
        # the console shows this on the approval screen itself: the action is
        # recorded locally, no payment provider is called and no money moves
        "simulated": TOOL_KIND.get(action_tool) == "simulated",
        "tool": action_tool,
        "action": {
            **pending,
            "simulated": TOOL_KIND.get(action_tool) == "simulated",
            "tool": action_tool,
        },
        "summary": (
            f"{str(pending.get('type', 'action')).title()} of "
            f"{pending.get('amount', 0):.2f} {pending.get('currency', 'USD')} "
            f"on {pending.get('order_id')} ({pending.get('reason_code')})"
        ),
        "customer_id": state.get("customer_id"),
        "intent": state.get("intent"),
    }
    decision = interrupt(payload)
    if isinstance(decision, str):
        decision = {"decision": decision}
    decision = decision or {}
    approved = str(decision.get("decision", "")).strip().lower() in APPROVE_WORDS
    return {
        "approval": {
            "decision": "approved" if approved else "rejected",
            "approver": decision.get("approver") or "human-reviewer",
            "note": decision.get("note") or "",
            "decided_at": now().isoformat(timespec="seconds"),
        },
        "trace": list(state.get("trace", [])) + ["approval_gate"],
    }


def execute_action(state: SupportState) -> dict[str, Any]:
    """Run the approved irreversible tool. Refuses anything not approved."""
    pending = state.get("pending_action") or {}
    approval = state.get("approval") or {}
    if approval.get("decision") != "approved":
        return {
            "action_result": {"status": "refused", "reason": "not approved"},
            "status": "resolved",
            "trace": list(state.get("trace", [])) + ["execute_action"],
        }

    approver = approval.get("approver") or "human-reviewer"
    if pending.get("type") == "cancel":
        result, call = call_tool(
            "cancel_order",
            {
                "order_id": pending.get("order_id", ""),
                "reason": pending.get("explanation", ""),
                "approver": approver,
            },
        )
    else:
        result, call = call_tool(
            "issue_refund",
            {
                "order_id": pending.get("order_id", ""),
                "amount": float(pending.get("amount", 0.0)),
                "reason": pending.get("explanation", ""),
                "approver": approver,
            },
        )
    return {
        **_with_call(state, call, call["name"], result),
        "action_result": result,
        "status": "resolved",
        "trace": list(state.get("trace", [])) + ["execute_action"],
    }


# ------------------------------------------------------------------ escalation
def escalate_node(state: SupportState) -> dict[str, Any]:
    intent = state.get("intent", "unknown")
    reason = ESCALATION_REASONS.get(intent, "triage_uncertain")
    summary = (
        f"Intent {intent} (confidence {state.get('confidence', 0):.2f}). "
        f"Customer: {(state.get('ticket') or '')[:220]}"
    )
    result, call = call_tool(
        "create_escalation",
        {
            "thread_id": state.get("thread_id", ""),
            "reason": reason,
            "summary": summary,
            "priority": "high" if state.get("urgency") == "high" else "normal",
            "queue": QUEUES.get(intent, "tier2_general"),
        },
    )
    return {
        **_with_call(state, call, "create_escalation", result),
        "escalation": result,
        "status": "escalated",
        "trace": list(state.get("trace", [])) + ["escalate"],
    }


# -------------------------------------------------------------- response drafting
def _money(value: Any) -> str:
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def _order_line(order: dict[str, Any]) -> str:
    items = ", ".join(
        f"{item.get('quantity', 1)}x {item.get('name', item.get('sku', 'item'))}"
        for item in order.get("items", [])
    )
    return f"Order {order['order_id']} ({items})"


def compose_stub_response(state: SupportState, status: str | None = None) -> str:
    """Deterministic reply templates, grounded in tool results only."""
    intent = state.get("intent", "unknown")
    status = status or state.get("status") or "resolved"
    results = state.get("tool_results", {}) or {}
    lookup = results.get("order_lookup") or {}
    eligibility = results.get("refund_eligibility") or {}
    action = results.get("issue_refund") or results.get("cancel_order") or {}
    escalation = state.get("escalation") or {}
    hits = state.get("kb_hits") or []
    order = lookup.get("order") if lookup.get("found") else None
    approval = state.get("approval") or {}
    pending = state.get("pending_action") or {}
    parts: list[str] = []

    if intent == "order_status":
        if order:
            line = _order_line(order)
            if order.get("tracking_number"):
                parts.append(
                    f"{line} is {order.get('status', 'in transit').replace('_', ' ')} with "
                    f"{order.get('carrier')}, tracking {order['tracking_number']}."
                )
            else:
                parts.append(
                    f"{line} is still {order.get('status', 'processing').replace('_', ' ')} "
                    "and has not been handed to a carrier yet, so there is no tracking number."
                )
            if order.get("eta"):
                parts.append(f"The estimated delivery date is {order['eta']}.")
            if lookup.get("matched_by") == "latest_order_for_customer":
                parts.append(
                    "I matched this to your most recent order; tell me if you meant a different one."
                )
            parts.append("Tracking can take 24 hours to update after dispatch [KB-SHIP-01].")
        else:
            parts.append(
                "I could not find an order with that reference. Send the order number "
                "(it looks like ORD-1234) or the email address you ordered with and I will "
                "check again."
            )

    elif intent in {"refund_request", "cancel_order", "billing_dispute"}:
        verb = {"cancel_order": "cancellation", "billing_dispute": "credit"}.get(intent, "refund")
        if state.get("needs_clarification"):
            candidates = lookup.get("candidate_orders") or []
            parts.append(
                f"I can see {lookup.get('orders_on_account', len(candidates))} orders on your "
                f"account: {', '.join(candidates)}. Which one do you mean? I will not start a "
                f"{verb} until you confirm the order."
            )
        elif status == "awaiting_approval":
            parts.append(f"Here is what the policy says: {eligibility.get('explanation', '')}")
            parts.append(
                f"I have staged a {verb} of {_money(pending.get('amount'))} "
                f"{pending.get('currency', 'USD')} on {pending.get('order_id')}. A colleague "
                "has to approve it before anything moves, so nothing has been refunded or "
                "cancelled yet. I will confirm as soon as it is approved."
            )
        elif approval.get("decision") == "approved" and action:
            parts.append(f"Approved, and done. {action.get('message', '')}")
        elif approval.get("decision") == "rejected":
            note = approval.get("note") or "no reason given"
            parts.append(
                f"A colleague reviewed the {verb} and did not approve it ({note}). Nothing has "
                "been changed on the order. Reply here if you have more context and I will add "
                "it to the request."
            )
        elif eligibility:
            parts.append(eligibility.get("explanation", ""))
            if not eligibility.get("eligible"):
                if intent == "billing_dispute":
                    parts.append(
                        "I am passing this to the billing team, who can review the payment "
                        "ledger for you."
                    )
                else:
                    parts.append(
                        "If you think this deserves a goodwill exception, say so and I will ask "
                        "a human agent to review it."
                    )
        else:
            parts.append(
                "I could not check that order. Send the order number (it looks like ORD-1234) "
                "and I will run the policy check."
            )

    elif intent in {"product_question", "technical_issue", "account_access"}:
        if hits:
            top = hits[0]
            parts.append(f"{top['title']} [{top['id']}]: {top['snippet']}")
            if intent == "technical_issue":
                parts.append(
                    "If it still misbehaves after those steps, reply here and I will pass the "
                    "case to the hardware team with your app version and phone model."
                )
            if intent == "account_access":
                parts.append(
                    "If you are still locked out after the reset link, I can escalate to "
                    "identity verification; a change of email or phone always needs a human."
                )
            if len(hits) > 1:
                parts.append(
                    "Also relevant: "
                    + ", ".join(f"{h['id']} ({h['title']})" for h in hits[1:3])
                    + "."
                )
        else:
            parts.append(
                "I could not find a help-centre article that answers this, so I have passed it "
                "to a specialist rather than guess."
            )

    if status == "escalated":
        parts = [
            "I am sorry this has not been sorted out.",
            f"I have passed it to {escalation.get('queue', 'a human queue')} as "
            f"{escalation.get('escalation_id', 'an escalation')}. A person will reply within "
            f"{escalation.get('sla_hours', 24)} hours and can see this whole conversation.",
        ]

    if intent == "unknown":
        parts = [
            "I want to make sure I route this correctly. Is it about an order, a refund, a "
            "product question, or something not working? If you would rather talk to a person, "
            "say so and I will hand it over."
        ]

    note = str(state.get("memory_note") or "")
    if note:
        parts.append(note)
    return "\n\n".join(part.strip() for part in parts if part and part.strip())


LLM_REPLY_PROMPT = (
    "You are a customer-support agent for an online hardware store. Write the reply to the "
    "customer using ONLY the facts in the tool results. Never invent order details, amounts, "
    "dates or policy. Keep policy citations such as [KB-RET-01] exactly as given. If a refund "
    "or cancellation is staged, say plainly that a colleague must approve it and nothing has "
    "moved yet. 90 words maximum, plain text, no greeting cliches, no markdown."
)


def compose_reply(state: SupportState, status: str) -> str:
    """LLM-written reply when a provider is healthy, deterministic template otherwise."""
    client = get_client()
    if client.available:
        context = {
            "ticket": state.get("ticket"),
            "intent": state.get("intent"),
            "urgency": state.get("urgency"),
            "status": status,
            "tool_results": state.get("tool_results"),
            "kb_hits": [{"id": h["id"], "title": h["title"]} for h in state.get("kb_hits", [])],
            "pending_action": state.get("pending_action"),
            "approval": state.get("approval"),
            "escalation": state.get("escalation"),
        }
        reply = client.complete_text(
            LLM_REPLY_PROMPT,
            f"Context JSON:\n{context}\n\nCustomer message: {state.get('ticket')}",
        )
        if reply and reply.strip():
            return reply.strip()
    return compose_stub_response(state, status)


def _remember(state: SupportState, status: str) -> str:
    profile = get_customer_memory().remember(
        state.get("customer_id"),
        last_intent=state.get("intent"),
        last_thread=state.get("thread_id"),
        last_status=status,
    )
    if profile.get("contacts", 0) > 1:
        return (
            f"(Internal note: returning customer, {profile['contacts']} contacts on record, "
            f"last topic {profile.get('last_intent')}.)"
        )
    return ""


def pending_notice(state: SupportState) -> dict[str, Any]:
    """Tell the customer what is staged, before the human gate holds the action.

    This runs before ``approval_gate`` so the customer gets an answer in the same
    turn the action is staged; the graph then suspends at the gate.
    """
    response = compose_reply(state, "awaiting_approval")
    return {
        "response": response,
        "status": "awaiting_approval",
        # Stamped here, one step before the gate suspends, because a node cannot
        # write state and interrupt in the same call: the update would be lost
        # with the suspension. The queue reads this from the checkpoint row it
        # already holds, so listing the queue costs no per-thread round trips.
        "approval_requested_at": now().isoformat(timespec="seconds"),
        "messages": [AIMessage(content=response)],
        "trace": list(state.get("trace", [])) + ["pending_notice"],
    }


def draft_response(state: SupportState) -> dict[str, Any]:
    """Compose the final customer reply, persist customer memory, close the turn."""
    approval = state.get("approval") or {}
    if state.get("escalation"):
        status = "escalated"
    elif approval.get("decision"):
        # approved and executed, or rejected: either way the gate is closed
        status = "resolved"
    else:
        status = state.get("status") or "resolved"
    response = compose_reply(state, status)
    memory_note = _remember(state, status)
    return {
        "response": response,
        "status": status,
        "memory_note": memory_note,
        "messages": [AIMessage(content=response)],
        "trace": list(state.get("trace", [])) + ["draft_response"],
    }
