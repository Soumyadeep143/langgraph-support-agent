"""Escalations for approvals that have waited too long.

Kept beside the checkpointer rather than inside it: the thread is parked at an
interrupt, and writing into that state to record a hand-off would risk the very
suspension the gate depends on. So this is a small JSON map from thread id to
the hand-off, merged into the thread summary on read.

On disk, like the audit log, so it does not survive a redeploy. Stated in
DEPLOYMENT_REPORT.md.
"""

from __future__ import annotations

from typing import Any

from .persistence import FileDecisionStore, decision_store


def record(thread_id: str, reason: str, by: str | None = None) -> dict[str, Any]:
    return decision_store().record_escalation(thread_id, reason, by or "operator")


def get(thread_id: str) -> dict[str, Any] | None:
    return decision_store().get_escalation(thread_id)


def all_rows() -> dict[str, dict[str, Any]]:
    return decision_store().all_escalations()


def reset() -> None:
    """Clear the file store (tests). Postgres rows are left alone on purpose."""
    store = decision_store()
    if isinstance(store, FileDecisionStore):
        store.escalation_path.unlink(missing_ok=True)
