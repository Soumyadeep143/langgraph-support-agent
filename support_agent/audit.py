"""Append-only audit log for decisions.

Every approval, rejection and refusal is written as one JSON line before the
response leaves the API: who decided, what the action was, how much, and what
happened. The file is opened in append mode only and is never rewritten, so a
row cannot be edited after the fact by this service.

It lives on the container disk, so it does not survive a redeploy. That is
stated in DEPLOYMENT_REPORT.md rather than hidden; moving it to Postgres is a
table, not a design decision.
"""

from __future__ import annotations

from typing import Any

from .persistence import decision_store


def audit_path() -> Any:
    """The file the store writes to, when it keeps files. Postgres returns None."""
    from .persistence import FileDecisionStore

    store = decision_store()
    return store.audit_path if isinstance(store, FileDecisionStore) else None


def record(event: dict[str, Any]) -> dict[str, Any]:
    """Append one row and return it as written.

    Written before the response leaves the API, to Postgres when a database is
    configured, so the record of a decision outlives the container.
    """
    return decision_store().record_audit(event)


def read(limit: int = 100, thread_id: str | None = None) -> list[dict[str, Any]]:
    """Newest first. An unreadable log reads as empty rather than failing."""
    return decision_store().read_audit(limit=limit, thread_id=thread_id)


def reset() -> None:
    """Clear the file store (tests). Postgres rows are left alone on purpose."""
    path = audit_path()
    if path is not None:
        path.unlink(missing_ok=True)
