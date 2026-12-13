"""Fixture-backed data store for the demo backend.

Orders, customers, the refund policy and the knowledge base are JSON files in
``data/``. Refunds and cancellations mutate an in-process overlay so the demo
never rewrites its own fixtures; swap this class for your OMS / payment ledger
and the rest of the agent is unchanged.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime
from typing import Any

from ..config import data_dir, now


def _read_json(name: str) -> Any:
    with open(data_dir() / name, encoding="utf-8") as handle:
        return json.load(handle)


class SupportStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._escalation_seq = 0
        self._refund_seq = 0
        self.reset()

    # ------------------------------------------------------------------ loading
    def reset(self) -> None:
        """Reload fixtures and drop the runtime overlay (used by tests and the eval runner)."""
        with self._lock:
            self._orders: dict[str, dict[str, Any]] = {
                order["order_id"]: order for order in _read_json("orders.json")
            }
            self._customers: list[dict[str, Any]] = _read_json("customers.json")
            self._policy: dict[str, Any] = _read_json("refund_policy.json")
            self._kb: list[dict[str, Any]] = _read_json("kb.json")
            self.escalations: list[dict[str, Any]] = []
            self._escalation_seq = 0
            self._refund_seq = 0

    # ------------------------------------------------------------------ lookups
    @property
    def policy(self) -> dict[str, Any]:
        return self._policy

    @property
    def articles(self) -> list[dict[str, Any]]:
        return self._kb

    def get_order(self, order_id: str | None) -> dict[str, Any] | None:
        """Look up an order, tolerating "ORD-1007", "ord 1007", "ORD1007" and "1007"."""
        if not order_id:
            return None
        match = re.search(r"(\d{3,5})", str(order_id).upper())
        if not match:
            return None
        order = self._orders.get(f"ORD-{match.group(1)}")
        return dict(order) if order else None

    def find_customer(
        self, email: str | None = None, customer_id: str | None = None
    ) -> dict[str, Any] | None:
        for customer in self._customers:
            if customer_id and customer["customer_id"].lower() == str(customer_id).strip().lower():
                return dict(customer)
        for customer in self._customers:
            if email and customer["email"].lower() == str(email).strip().lower():
                return dict(customer)
        return None

    def orders_for_customer(self, customer_id: str | None) -> list[dict[str, Any]]:
        if not customer_id:
            return []
        orders = [dict(o) for o in self._orders.values() if o["customer_id"] == customer_id]
        orders.sort(key=lambda o: o["placed_at"], reverse=True)
        return orders

    def latest_order(self, customer_id: str | None) -> dict[str, Any] | None:
        orders = self.orders_for_customer(customer_id)
        return orders[0] if orders else None

    # ------------------------------------------------------------------ mutations
    def record_refund(
        self, order_id: str, amount: float, reason: str, approver: str, kind: str = "refund"
    ) -> dict[str, Any]:
        with self._lock:
            order = self._orders.get(order_id)
            if order is None:
                raise KeyError(f"unknown order {order_id}")
            self._refund_seq += 1
            entry = {
                "refund_id": f"RF-{self._refund_seq:05d}",
                "order_id": order_id,
                "amount": round(float(amount), 2),
                "currency": order.get("currency", "USD"),
                "kind": kind,
                "reason": reason,
                "approver": approver or "unspecified",
                "processed_at": now().isoformat(timespec="seconds"),
            }
            order.setdefault("refunds", []).append(entry)
            order["status"] = "refunded" if kind == "refund" else order["status"]
            return dict(entry)

    def record_cancellation(self, order_id: str, reason: str, approver: str) -> dict[str, Any]:
        with self._lock:
            order = self._orders.get(order_id)
            if order is None:
                raise KeyError(f"unknown order {order_id}")
            order["status"] = "cancelled"
            order["cancelled_at"] = now().isoformat(timespec="seconds")
            return {
                "order_id": order_id,
                "status": "cancelled",
                "reason": reason,
                "approver": approver or "unspecified",
                "cancelled_at": order["cancelled_at"],
            }

    def record_escalation(
        self, thread_id: str, reason: str, summary: str, queue: str, priority: str
    ) -> dict[str, Any]:
        with self._lock:
            self._escalation_seq += 1
            record = {
                "escalation_id": f"ESC-{self._escalation_seq:04d}",
                "thread_id": thread_id,
                "queue": queue,
                "priority": priority,
                "reason": reason,
                "summary": summary,
                "created_at": now().isoformat(timespec="seconds"),
                "sla_hours": 4 if priority == "high" else 24,
            }
            self.escalations.append(record)
            return dict(record)


_store: SupportStore | None = None


def get_store() -> SupportStore:
    global _store
    if _store is None:
        _store = SupportStore()
    return _store


def reset_store() -> SupportStore:
    global _store
    _store = SupportStore()
    return _store


def days_since(moment: str | None, reference: datetime | None = None) -> float | None:
    if not moment:
        return None
    parsed = datetime.fromisoformat(moment)
    return round(((reference or now()) - parsed).total_seconds() / 86400.0, 2)


def hours_since(moment: str | None, reference: datetime | None = None) -> float | None:
    if not moment:
        return None
    parsed = datetime.fromisoformat(moment)
    return round(((reference or now()) - parsed).total_seconds() / 3600.0, 2)
