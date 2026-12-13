"""Irreversible tools. Reachable only from the graph's ``execute_action`` node,
which runs exclusively after a human approves the pending action.
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import tool

from .store import get_store


@tool
def issue_refund(order_id: str, amount: float, reason: str, approver: str = "") -> dict[str, Any]:
    """Issue a refund against an order. Irreversible: requires human approval first.

    Args:
        order_id: Order reference such as ORD-1007.
        amount: Amount to refund, already validated by refund_eligibility.
        reason: Why the refund is being issued.
        approver: Who approved it, recorded on the refund record.
    """
    store = get_store()
    record = store.record_refund(
        order_id=order_id, amount=float(amount), reason=reason, approver=approver, kind="refund"
    )
    return {
        "status": "issued",
        "refund": record,
        "message": (
            f"Refund {record['refund_id']} for {record['amount']:.2f} {record['currency']} "
            f"issued on {order_id}. It usually appears on the statement in 5-7 business days."
        ),
    }


@tool
def cancel_order(order_id: str, reason: str, approver: str = "") -> dict[str, Any]:
    """Cancel an unshipped order. Irreversible: requires human approval first.

    Args:
        order_id: Order reference such as ORD-1012.
        reason: Why the order is being cancelled.
        approver: Who approved it, recorded on the cancellation.
    """
    store = get_store()
    record = store.record_cancellation(order_id=order_id, reason=reason, approver=approver)
    return {
        "status": "cancelled",
        "cancellation": record,
        "message": f"Order {order_id} has been cancelled and the warehouse has been notified.",
    }
