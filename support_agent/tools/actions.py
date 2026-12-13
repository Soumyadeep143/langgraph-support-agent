"""Irreversible tools. Reachable only from the graph's ``execute_action`` node,
which runs exclusively after a human approves the pending action.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from langchain_core.tools import tool

from ..config import (
    refund_provider_configured,
    refund_provider_key,
    refund_provider_url,
    tool_mode,
)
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
    mode = tool_mode()
    if mode == "live":
        return _issue_refund_live(order_id, float(amount), reason, approver)

    store = get_store()
    record = store.record_refund(
        order_id=order_id, amount=float(amount), reason=reason, approver=approver, kind="refund"
    )
    return {
        "status": "issued",
        "refund": record,
        "simulated": True,
        "provider_confirmed": False,
        "mode": "simulated",
        "message": (
            f"Refund {record['refund_id']} for {record['amount']:.2f} {record['currency']} "
            f"recorded on {order_id} in this deployment's local ledger. No payment provider was "
            f"called and no money moved."
        ),
    }


def _issue_refund_live(order_id: str, amount: float, reason: str, approver: str) -> dict[str, Any]:
    """Ask a real provider to refund, and only report success if it confirms.

    A live deployment with no provider configured refuses here rather than
    inventing a confirmation: the caller sees a failed tool, the graph records
    the failure, and nothing claims a refund happened.
    """
    if not refund_provider_configured():
        raise RuntimeError(
            "SUPPORT_AGENT_TOOL_MODE=live but no refund provider is configured "
            "(SUPPORT_AGENT_REFUND_PROVIDER_URL and SUPPORT_AGENT_REFUND_PROVIDER_KEY). "
            "Refusing to report a refund that no provider confirmed."
        )
    payload = json.dumps(
        {"order_id": order_id, "amount": amount, "reason": reason, "approved_by": approver}
    ).encode("utf-8")
    request = urllib.request.Request(
        refund_provider_url(),
        data=payload,
        method="POST",
        headers={
            "content-type": "application/json",
            "authorization": f"Bearer {refund_provider_key()}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = json.loads(response.read().decode("utf-8") or "{}")
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"the refund provider did not confirm the refund: {exc}") from exc

    reference = body.get("id") or body.get("refund_id")
    if not reference or str(body.get("status", "")).lower() not in {
        "succeeded",
        "issued",
        "confirmed",
    }:
        raise RuntimeError(
            f"the refund provider answered without a confirmation: {json.dumps(body)[:300]}"
        )
    return {
        "status": "issued",
        "refund": {
            "refund_id": reference,
            "order_id": order_id,
            "amount": amount,
            "approved_by": approver,
            "provider_reference": reference,
        },
        "simulated": False,
        "provider_confirmed": True,
        "mode": "live",
        "message": f"Refund {reference} for {amount:.2f} confirmed by the payment provider on {order_id}.",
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
