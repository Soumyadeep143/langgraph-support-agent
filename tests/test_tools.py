"""Tool behaviour: order resolution, the refund policy matrix and KB search."""

from __future__ import annotations

from typing import Any

import pytest

from support_agent.tools import TOOL_MAP
from support_agent.tools.kb import kb_search
from support_agent.tools.orders import order_lookup
from support_agent.tools.refunds import refund_eligibility


def lookup(**kwargs: Any) -> dict[str, Any]:
    result = order_lookup.invoke(kwargs)
    assert isinstance(result, dict)
    return result


def eligibility(**kwargs: Any) -> dict[str, Any]:
    result = refund_eligibility.invoke(kwargs)
    assert isinstance(result, dict)
    return result


def test_registry_exposes_langchain_tools_with_schemas() -> None:
    assert set(TOOL_MAP) == {
        "order_lookup",
        "refund_eligibility",
        "kb_search",
        "create_escalation",
        "issue_refund",
        "cancel_order",
    }
    assert "order_id" in TOOL_MAP["order_lookup"].args
    assert TOOL_MAP["issue_refund"].description


# ---------------------------------------------------------------- order lookup
def test_order_lookup_by_id() -> None:
    result = lookup(order_id="ORD-1007")
    assert result["found"] is True
    assert result["matched_by"] == "order_id"
    assert result["order"]["total"] == 89.0
    assert result["customer"]["customer_id"] == "CUST-003"


def test_order_lookup_normalises_reference_format() -> None:
    assert lookup(order_id="ord 1007")["order"]["order_id"] == "ORD-1007"


def test_order_lookup_by_email_falls_back_to_latest_order() -> None:
    result = lookup(customer_email="priya.nair@example.com")
    assert result["matched_by"] == "latest_order_for_customer"
    assert result["order"]["order_id"] == "ORD-1003"
    assert result["orders_on_account"] == 3


def test_order_lookup_matches_by_product_named_in_the_message() -> None:
    result = lookup(customer_email="tomas.berger@example.com", hint="the AeroBrew 300 is leaking")
    assert result["matched_by"] == "item_match"
    assert result["order"]["order_id"] == "ORD-1010"


def test_order_lookup_unknown_reference_is_graceful() -> None:
    result = lookup(order_id="ORD-9999")
    assert result["found"] is False
    assert result["order"] is None


# ------------------------------------------------------------------ refund policy
def test_defective_item_is_refundable_in_full_regardless_of_window() -> None:
    result = eligibility(order_id="ORD-1004", kind="refund", defective=True)
    assert result["eligible"] is True
    assert result["amount"] == 159.0
    assert result["reason_code"] == "defective_item"
    assert result["requires_approval"] is True


def test_outside_window_is_not_eligible() -> None:
    result = eligibility(order_id="ORD-1004", kind="refund")
    assert result["eligible"] is False
    assert result["reason_code"] == "outside_refund_window"
    assert result["requires_approval"] is False


def test_opened_item_inside_window_carries_restocking_fee() -> None:
    result = eligibility(order_id="ORD-1009", kind="refund", opened=True)
    assert result["eligible"] is True
    assert result["reason_code"] == "opened_item_within_window"
    assert result["amount"] == pytest.approx(229.0 * 0.9)
    assert result["restocking_fee"] == pytest.approx(22.9)


def test_unopened_item_inside_window_is_refunded_in_full() -> None:
    result = eligibility(order_id="ORD-1002", kind="refund", opened=False)
    assert result["eligible"] is True
    assert result["amount"] == 18.5


def test_gift_card_is_not_refundable() -> None:
    result = eligibility(order_id="ORD-1006", kind="refund")
    assert result["eligible"] is False
    assert result["reason_code"] == "category_non_refundable"


def test_digital_download_is_not_refundable() -> None:
    assert (
        eligibility(order_id="ORD-1011", kind="refund")["reason_code"] == "category_non_refundable"
    )


def test_cancellation_inside_the_window_is_eligible() -> None:
    result = eligibility(order_id="ORD-1012", kind="cancel")
    assert result["eligible"] is True
    assert result["reason_code"] == "cancellation_within_window"
    assert result["amount"] == 134.0


def test_cancellation_after_the_window_is_refused() -> None:
    result = eligibility(order_id="ORD-1008", kind="cancel")
    assert result["eligible"] is False
    assert result["reason_code"] == "cancellation_window_closed"


def test_cancellation_after_shipping_is_refused() -> None:
    assert eligibility(order_id="ORD-1003", kind="cancel")["reason_code"] == "already_shipped"


def test_duplicate_charge_credit_inside_window() -> None:
    result = eligibility(order_id="ORD-1001", kind="credit")
    assert result["eligible"] is True
    assert result["reason_code"] == "duplicate_charge_credit"
    assert result["amount"] == 249.0


def test_duplicate_charge_outside_window_needs_a_human() -> None:
    assert eligibility(order_id="ORD-1004", kind="credit")["eligible"] is False


def test_unknown_order_is_not_eligible() -> None:
    result = eligibility(order_id="ORD-0000", kind="refund")
    assert result["eligible"] is False
    assert result["reason_code"] == "order_not_found"


def test_second_refund_on_the_same_order_is_blocked() -> None:
    from support_agent.tools.actions import issue_refund

    assert eligibility(order_id="ORD-1007", kind="refund", defective=True)["eligible"] is True
    issue_refund.invoke({"order_id": "ORD-1007", "amount": 89.0, "reason": "test", "approver": "t"})
    result = eligibility(order_id="ORD-1007", kind="refund", defective=True)
    assert result["eligible"] is False
    assert result["reason_code"] == "already_refunded"


# --------------------------------------------------------------------- kb search
@pytest.mark.parametrize(
    "query,expected_id",
    [
        ("how often should I descale the AeroBrew", "KB-PROD-01"),
        ("does the Pulse Watch work with an iPhone", "KB-PROD-02"),
        ("what does the warranty cover", "KB-PROD-03"),
        ("password reset locked out", "KB-ACC-01"),
        ("charged twice duplicate charge", "KB-BILL-01"),
        ("app keeps disconnecting bluetooth", "KB-APP-01"),
        ("cancel before shipping", "KB-CANCEL-01"),
        ("where is my order tracking", "KB-SHIP-01"),
    ],
)
def test_kb_search_returns_the_right_article_first(query: str, expected_id: str) -> None:
    result = kb_search.invoke({"query": query})
    assert result["found"] is True
    assert result["hits"][0]["id"] == expected_id


def test_kb_search_reports_no_hits_for_nonsense() -> None:
    result = kb_search.invoke({"query": "zzz qqq xyzzy"})
    assert result["found"] is False
    assert result["hits"] == []


# -------------------------------------------------------------------- escalation
def test_escalation_returns_a_reference_and_queue() -> None:
    from support_agent.tools.escalation import create_escalation

    result = create_escalation.invoke(
        {"thread_id": "t-1", "reason": "customer_requested_human", "priority": "high"}
    )
    assert result["escalation_id"].startswith("ESC-")
    assert result["sla_hours"] == 4
    assert result["handoff"]


def test_a_read_tool_is_retried_once_and_the_record_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from support_agent import nodes
    from support_agent.tools import TOOL_MAP

    calls = {"n": 0}
    real = TOOL_MAP["order_lookup"]

    class Flaky:
        name = "order_lookup"

        def invoke(self, args: dict[str, object]) -> object:
            calls["n"] += 1
            if calls["n"] == 1:
                raise TimeoutError("upstream timed out")
            return real.invoke(args)

    monkeypatch.setitem(TOOL_MAP, "order_lookup", Flaky())
    result, call = nodes.call_tool("order_lookup", {"order_id": "ORD-1001"})
    assert calls["n"] == 2
    assert call["ok"] is True
    assert call["attempts"] == 2
    assert call["retried"] is True
    assert result["found"] is True


def test_an_irreversible_tool_is_never_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    from support_agent import nodes
    from support_agent.tools import TOOL_MAP

    calls = {"n": 0}

    class Broken:
        name = "issue_refund"

        def invoke(self, args: dict[str, object]) -> object:
            calls["n"] += 1
            raise RuntimeError("ledger unavailable")

    monkeypatch.setitem(TOOL_MAP, "issue_refund", Broken())
    result, call = nodes.call_tool("issue_refund", {"order_id": "ORD-1001", "amount": 1.0})
    assert calls["n"] == 1
    assert call["ok"] is False
    assert call["attempts"] == 1
    assert result["failed"] is True


def test_a_failed_order_lookup_escalates_instead_of_guessing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from support_agent import nodes
    from support_agent.state import SupportState
    from support_agent.tools import TOOL_MAP

    class Broken:
        name = "order_lookup"

        def invoke(self, args: dict[str, object]) -> object:
            raise ConnectionError("store unreachable")

    monkeypatch.setitem(TOOL_MAP, "order_lookup", Broken())
    state: SupportState = {
        "ticket": "I want a refund for ORD-1001",
        "order_id": "ORD-1001",
        "trace": ["ingest", "triage"],
    }
    updates = nodes.order_lookup_node(state)
    assert updates["status"] == "escalated"
    assert updates["escalation"]["reason"] == "order_lookup_failed"
    assert "ConnectionError" in updates["escalation"]["tool_error"]
    assert "pending_action" not in updates
