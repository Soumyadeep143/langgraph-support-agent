"""Refund, credit and cancellation eligibility, computed from data/refund_policy.json.

This is the policy brain of the agent: it decides eligibility and the amount, and
always sets ``requires_approval`` because every money-moving outcome in this
store is irreversible. The graph routes an eligible action to the human approval
gate; an ineligible one becomes an explanation instead.
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import tool

from .store import days_since, get_store, hours_since

POLICY_REFS = {
    "refund": ["KB-RET-01"],
    "defective": ["KB-RET-02", "KB-RET-01"],
    "cancel": ["KB-CANCEL-01"],
    "credit": ["KB-BILL-01"],
    "timing": ["KB-BILL-02"],
}


def _result(
    order_id: str,
    eligible: bool,
    amount: float,
    reason_code: str,
    explanation: str,
    policy_refs: list[str],
    **extra: Any,
) -> dict[str, Any]:
    return {
        "order_id": order_id,
        "eligible": eligible,
        "amount": round(amount, 2),
        "currency": "USD",
        "reason_code": reason_code,
        "explanation": explanation,
        "policy_refs": policy_refs,
        "requires_approval": eligible,
        **extra,
    }


@tool
def refund_eligibility(
    order_id: str,
    kind: str = "refund",
    reason: str = "",
    defective: bool = False,
    opened: bool = False,
) -> dict[str, Any]:
    """Check whether an order can be refunded, credited or cancelled, and for how much.

    Applies the store's current refund policy: a 30-day refund window from
    delivery, a 15-day window for opened items with a 10% restocking fee, full
    refunds for damaged or defective goods regardless of the window, a 12-hour
    free cancellation window while an order is still processing, and no refunds
    on gift cards or digital downloads. Returns eligibility, the amount, a
    machine-readable reason code, a customer-facing explanation and the policy
    articles that justify it. Any eligible result still needs human approval.

    Args:
        order_id: Order reference such as ORD-1007.
        kind: "refund" for money back, "cancel" for a pre-shipment cancellation,
            "credit" for a billing adjustment such as a duplicate charge.
        reason: The customer's stated reason, used in the explanation.
        defective: True when the customer reports damage or a fault.
        opened: True when the customer says the item has been opened or used.
    """
    store = get_store()
    policy = store.policy
    kind = (kind or "refund").strip().lower()
    if kind not in {"refund", "cancel", "credit"}:
        kind = "refund"

    order = store.get_order(order_id)
    if order is None:
        return _result(
            order_id or "",
            False,
            0.0,
            "order_not_found",
            f"No order matches {order_id!r}, so eligibility cannot be checked.",
            [],
        )

    order_id = order["order_id"]
    total = float(order.get("total", 0.0))
    status = order.get("status", "")
    if status in {"cancelled"}:
        return _result(
            order_id,
            False,
            0.0,
            "already_cancelled",
            "This order was already cancelled, so there is nothing left to refund.",
            POLICY_REFS["cancel"],
            order_status=status,
        )
    if order.get("refunds"):
        return _result(
            order_id,
            False,
            0.0,
            "already_refunded",
            "A refund has already been issued on this order; a second one needs a human review.",
            POLICY_REFS["refund"],
            order_status=status,
        )

    # ---------------------------------------------------------------- cancel
    if kind == "cancel":
        if status not in {"processing", "pending"}:
            return _result(
                order_id,
                False,
                0.0,
                "already_shipped",
                f"This order is {status}, so it can no longer be cancelled. It can be "
                "returned under the 30-day returns policy after delivery.",
                POLICY_REFS["cancel"],
                order_status=status,
            )
        elapsed = hours_since(order.get("placed_at"))
        window = float(policy.get("cancellation_window_hours", 12))
        if elapsed is not None and elapsed > window:
            return _result(
                order_id,
                False,
                0.0,
                "cancellation_window_closed",
                f"The free cancellation window is {window:g} hours from ordering and this "
                f"order is {elapsed:g} hours old, so it can no longer be cancelled for free.",
                POLICY_REFS["cancel"],
                order_status=status,
                hours_since_order=elapsed,
            )
        return _result(
            order_id,
            True,
            total,
            "cancellation_within_window",
            f"Order placed {elapsed:g} hours ago, inside the {window:g}-hour free "
            "cancellation window, and it has not shipped.",
            POLICY_REFS["cancel"],
            order_status=status,
            hours_since_order=elapsed,
        )

    # ---------------------------------------------------------------- credit
    if kind == "credit":
        delivered_days = days_since(order.get("delivered_at"))
        window = float(policy.get("refund_window_days", 30))
        if delivered_days is None:
            return _result(
                order_id,
                False,
                0.0,
                "not_delivered",
                "The order has not been delivered yet, so a billing adjustment cannot be "
                "settled against it.",
                POLICY_REFS["credit"],
                order_status=status,
            )
        if delivered_days > window:
            return _result(
                order_id,
                False,
                0.0,
                "outside_dispute_window",
                f"The charge is {delivered_days:g} days old, past the {window:g}-day window "
                "for automatic adjustments. A billing specialist has to review the ledger.",
                POLICY_REFS["credit"],
                order_status=status,
                days_since_delivery=delivered_days,
            )
        return _result(
            order_id,
            True,
            total,
            "duplicate_charge_credit",
            f"The ledger shows a second settled charge of {total:.2f} USD on this order. "
            "The duplicate can be credited back to the original payment method.",
            POLICY_REFS["credit"],
            order_status=status,
            days_since_delivery=delivered_days,
        )

    # ---------------------------------------------------------------- refund
    non_refundable = {c.lower() for c in policy.get("non_refundable_categories", [])}
    categories = {item.get("category", "").lower() for item in order.get("items", [])}
    if categories & non_refundable and not defective:
        blocked = ", ".join(sorted(categories & non_refundable))
        return _result(
            order_id,
            False,
            0.0,
            "category_non_refundable",
            f"This order contains a {blocked.replace('_', ' ')} item, which is not "
            "refundable under the returns policy.",
            POLICY_REFS["refund"],
            order_status=status,
            categories=sorted(categories),
        )

    delivered_days = days_since(order.get("delivered_at"))
    if delivered_days is None:
        return _result(
            order_id,
            False,
            0.0,
            "not_delivered",
            "This order has not been delivered yet. A refund can only be issued after "
            "delivery; if it has not shipped it can be cancelled instead.",
            POLICY_REFS["cancel"],
            order_status=status,
        )

    if defective:
        return _result(
            order_id,
            True,
            total,
            "defective_item",
            "Damaged or defective items are refundable in full regardless of the return "
            f"window, so the full {total:.2f} USD can be refunded.",
            POLICY_REFS["defective"],
            order_status=status,
            days_since_delivery=delivered_days,
        )

    window = float(policy.get("refund_window_days", 30))
    opened_window = float(policy.get("opened_item_window_days", 15))
    fee_pct = float(policy.get("restocking_fee_pct", 10))

    if delivered_days <= opened_window and opened:
        fee = round(total * fee_pct / 100.0, 2)
        return _result(
            order_id,
            True,
            total - fee,
            "opened_item_within_window",
            f"Delivered {delivered_days:g} days ago, inside the {opened_window:g}-day window "
            f"for opened items. A {fee_pct:g}% restocking fee of {fee:.2f} USD applies, so "
            f"{total - fee:.2f} USD is refundable.",
            POLICY_REFS["refund"],
            order_status=status,
            days_since_delivery=delivered_days,
            restocking_fee=fee,
        )

    if delivered_days <= window:
        return _result(
            order_id,
            True,
            total,
            "within_refund_window",
            f"Delivered {delivered_days:g} days ago, inside the {window:g}-day refund window, "
            f"so the full {total:.2f} USD is refundable.",
            POLICY_REFS["refund"],
            order_status=status,
            days_since_delivery=delivered_days,
        )

    return _result(
        order_id,
        False,
        0.0,
        "outside_refund_window",
        f"Delivered {delivered_days:g} days ago, past the {window:g}-day refund window, "
        "so this order is no longer refundable under the standard policy.",
        POLICY_REFS["refund"],
        order_status=status,
        days_since_delivery=delivered_days,
    )
