"""Routing logic: the deterministic triage rules and the graph's edge functions."""

from __future__ import annotations

import pytest

from support_agent.graph import (
    route_after_approval,
    route_after_kb,
    route_after_order_lookup,
    route_after_policy,
    route_after_triage,
)
from support_agent.triage import (
    classify_rules,
    extract_entities,
    infer_condition,
    mentions_prior_order,
)

TRIAGE_CASES = [
    # (ticket, expected intent)
    ("Hi, where is my order ORD-1003? It was supposed to arrive this week.", "order_status"),
    ("My order ORD-1002 still hasn't arrived and tracking hasn't updated.", "order_status"),
    ("Can you tell me the tracking number for order ORD-1005?", "order_status"),
    ("Hey, any update on ORD-1012? Has it shipped yet?", "order_status"),
    ("When will my order arrive?", "order_status"),
    ("I want a refund for ORD-1007, the lamp arrived damaged.", "refund_request"),
    ("I'd like my money back for ORD-1004.", "refund_request"),
    ("Can I return the watch, it doesn't fit?", "refund_request"),
    ("Please refund ORD-1006.", "refund_request"),
    ("Please cancel order ORD-1012, I ordered it by mistake.", "cancel_order"),
    ("I need to cancel ORD-1003 before it goes out.", "cancel_order"),
    ("Actually please cancel it.", "cancel_order"),
    ("I was charged twice for ORD-1001.", "billing_dispute"),
    ("There is a duplicate charge on my card for ORD-1005.", "billing_dispute"),
    ("I was overcharged on ORD-1004 and nobody has fixed it.", "billing_dispute"),
    ("How often should I descale the AeroBrew 300?", "product_question"),
    ("Does the Pulse Watch work with an iPhone 15?", "product_question"),
    ("What's the warranty on the LumenDesk Lamp?", "product_question"),
    ("The AeroBrew app keeps disconnecting from my machine.", "technical_issue"),
    ("My NovaBuds won't pair with my laptop.", "technical_issue"),
    ("The LumenDesk lamp flickers and buzzes when dimmed.", "technical_issue"),
    ("I can't log in to my account, it says locked out.", "account_access"),
    ("I forgot my password and the reset link never arrived.", "account_access"),
    ("I've asked three times and nobody replies. I want to speak to a manager.", "complaint"),
    ("This is unacceptable. Get me a human.", "complaint"),
    ("Do you sell replacement gaskets for the LumenDesk lamp arm?", "unknown"),
    ("asdf qwerty", "unknown"),
]


@pytest.mark.parametrize("ticket,expected", TRIAGE_CASES)
def test_rule_classifier_routes_to_expected_intent(ticket: str, expected: str) -> None:
    assert classify_rules(ticket).intent == expected


def test_explicit_human_handoff_wins_over_other_intents() -> None:
    """A refund request that also demands a human is routed to a human."""
    result = classify_rules("I've emailed twice about a refund for ORD-1005. Escalate this.")
    assert result.intent == "complaint"
    assert result.confidence >= 0.8


def test_cancel_outranks_refund_when_both_are_named() -> None:
    result = classify_rules("Please cancel order ORD-1012 and refund me.")
    assert result.intent == "cancel_order"


def test_confidence_is_bounded_and_zero_for_unknown() -> None:
    assert classify_rules("asdf qwerty").confidence == 0.0
    for ticket, _ in TRIAGE_CASES:
        confidence = classify_rules(ticket).confidence
        assert 0.0 <= confidence <= 1.0


def test_urgency_and_sentiment_flags() -> None:
    urgent = classify_rules("This is urgent, I need it today.")
    assert urgent.urgency == "high"
    angry = classify_rules("This is ridiculous, I want to speak to a manager.")
    assert angry.sentiment == "negative"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("refund ORD-1007 please", "ORD-1007"),
        ("order ord 1007", "ORD-1007"),
        ("ORD1007 is broken", "ORD-1007"),
        ("no reference here", None),
    ],
)
def test_order_id_extraction(text: str, expected: str | None) -> None:
    assert extract_entities(text)["order_id"] == expected


def test_entity_extraction_reads_email_and_customer() -> None:
    entities = extract_entities("CUST-002 here, priya.nair@example.com, order ORD-1004")
    assert entities == {
        "order_id": "ORD-1004",
        "customer_id": "CUST-002",
        "email": "priya.nair@example.com",
    }


def test_condition_inference() -> None:
    damaged = infer_condition("the lamp arrived damaged and I opened the box")
    assert damaged["defective"] is True
    assert damaged["opened"] is True
    sealed = infer_condition("still sealed in the box, unopened")
    assert sealed["sealed"] is True and sealed["defective"] is False


def test_prior_order_reference_detection() -> None:
    assert mentions_prior_order("can I get a refund for it?") is True
    assert mentions_prior_order("refund ORD-1007 please") is False


# ------------------------------------------------------------------ graph edges
def test_route_after_triage_by_intent_family() -> None:
    assert route_after_triage({"intent": "order_status"}) == "order_lookup"
    assert route_after_triage({"intent": "refund_request"}) == "order_lookup"
    assert route_after_triage({"intent": "product_question"}) == "kb_search"
    assert route_after_triage({"intent": "account_access"}) == "kb_search"
    assert route_after_triage({"intent": "complaint"}) == "escalate"
    assert route_after_triage({"intent": "unknown"}) == "escalate"


def test_route_after_order_lookup() -> None:
    assert route_after_order_lookup({"intent": "order_status"}) == "draft_response"
    assert route_after_order_lookup({"intent": "refund_request"}) == "policy_check"
    assert route_after_order_lookup({"intent": "cancel_order"}) == "policy_check"
    assert (
        route_after_order_lookup({"intent": "refund_request", "needs_clarification": True})
        == "draft_response"
    )


def test_route_after_policy_sends_eligible_actions_to_the_gate() -> None:
    assert route_after_policy({"pending_action": {"type": "refund"}}) == "pending_notice"
    assert (
        route_after_policy({"intent": "refund_request", "pending_action": None}) == "draft_response"
    )
    assert route_after_policy({"intent": "billing_dispute", "pending_action": None}) == "escalate"


def test_route_after_approval_requires_an_explicit_approval() -> None:
    assert route_after_approval({"approval": {"decision": "approved"}}) == "execute_action"
    assert route_after_approval({"approval": {"decision": "rejected"}}) == "draft_response"
    assert route_after_approval({}) == "draft_response"


def test_route_after_kb_escalates_when_nothing_matched() -> None:
    assert route_after_kb({"kb_hits": [{"id": "KB-RET-01"}]}) == "draft_response"
    assert route_after_kb({"kb_hits": []}) == "escalate"
