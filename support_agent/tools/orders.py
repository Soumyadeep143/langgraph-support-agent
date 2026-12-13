"""Order lookup tool."""

from __future__ import annotations

from typing import Any

from langchain_core.tools import tool

from ..triage import keywords
from .store import get_store


def _match_by_item(text: str, orders: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, int]:
    """Find the customer's order whose items the message names, if exactly one fits."""
    tokens = set(keywords(text))
    if not tokens:
        return None, 0
    best: dict[str, Any] | None = None
    best_score = 0
    tie = False
    for order in orders:
        item_words: set[str] = set()
        for item in order.get("items", []):
            item_words |= set(keywords(f"{item.get('name', '')} {item.get('sku', '')}"))
        score = len(tokens & item_words)
        if score > best_score:
            best, best_score, tie = order, score, False
        elif score == best_score and score > 0:
            tie = True
    if best is None or tie:
        return None, best_score
    return best, best_score


@tool
def order_lookup(
    order_id: str = "", customer_email: str = "", customer_id: str = "", hint: str = ""
) -> dict[str, Any]:
    """Look up a customer order and its shipping status.

    Resolution order: the order id, then an order whose item names appear in the
    message ("the coffee machine", "the lamp"), then the customer's most recent
    order. ``matched_by`` says which path was used, so a caller can refuse to act
    on a guess. Returns the order with status, carrier, tracking number, items,
    total, delivery date and any refunds already issued, plus the customer record
    and every order id on the account.

    Args:
        order_id: Order reference such as ORD-1001.
        customer_email: Customer email address, if known.
        customer_id: Customer reference such as CUST-001, if known.
        hint: The customer's message, used to match an order by the product named.
    """
    store = get_store()
    order = store.get_order(order_id)
    matched_by = "order_id" if order else "none"

    customer = store.find_customer(email=customer_email, customer_id=customer_id)
    if order and not customer:
        customer = store.find_customer(customer_id=order["customer_id"])

    account_orders = store.orders_for_customer(customer["customer_id"]) if customer else []

    if order is None and customer:
        by_item, _score = _match_by_item(hint, account_orders)
        if by_item is not None:
            order = by_item
            matched_by = "item_match"
        elif account_orders:
            order = account_orders[0]
            matched_by = "latest_order_for_customer"

    if order is None:
        return {
            "found": False,
            "matched_by": "none",
            "order": None,
            "customer": customer,
            "candidate_orders": [o["order_id"] for o in account_orders],
            "orders_on_account": len(account_orders),
            "reason": "no order matched the reference",
        }

    return {
        "found": True,
        "matched_by": matched_by,
        "order": order,
        "customer": customer,
        "candidate_orders": [o["order_id"] for o in account_orders],
        "orders_on_account": len(account_orders),
    }
