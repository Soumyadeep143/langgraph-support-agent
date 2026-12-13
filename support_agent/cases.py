"""Case metadata: who owns a thread, how urgent it is, and what people said.

The graph owns the conversation and the decision. This owns the operational
layer around it: an assignee, a priority, and human comments including the
reason attached to a decision. None of it is written into the graph state,
because the thread may be parked at the approval interrupt and writing into that
state is the one thing that could disturb the suspension.

Two shapes, stored in the same decision store as the audit log so they survive a
redeploy:

* the current case record per thread (assignee, priority) - one row per thread,
  updated in place
* the comment stream - append only, never rewritten

Every assignment and every comment also lands in the audit log, so a case's
history is one feed rather than a story assembled from several places.
"""

from __future__ import annotations

import uuid
from typing import Any

from . import audit
from .persistence import FileDecisionStore, decision_store

PRIORITIES = ("low", "normal", "high", "urgent")
PRIORITY_RANK = {name: index for index, name in enumerate(PRIORITIES)}
MAX_COMMENT_CHARS = 2000
COMMENT_KINDS = ("comment", "decision_reason")

# What a triage urgency means for the queue when nobody has set a priority.
# Deliberately conservative: the agent's own read of a ticket is a starting
# point for a person, not a promise about severity.
URGENCY_TO_PRIORITY = {"urgent": "urgent", "high": "high", "normal": "normal", "low": "low"}


class BadCaseField(ValueError):
    """A field the caller sent cannot be stored."""


def normalise_priority(value: str | None) -> str | None:
    if value is None:
        return None
    priority = str(value).strip().lower()
    if not priority:
        return None
    if priority not in PRIORITY_RANK:
        raise BadCaseField(
            f"priority must be one of {', '.join(PRIORITIES)}; {value!r} is not"
        )
    return priority


def derive_priority(urgency: str | None) -> str:
    return URGENCY_TO_PRIORITY.get(str(urgency or "").strip().lower(), "normal")


def effective_priority(case: dict[str, Any] | None, urgency: str | None) -> tuple[str, str]:
    """The priority the queue sorts by, and where it came from.

    A person's explicit choice wins. Otherwise the triage urgency is shown as
    what it is, a derived value, so the console can say which one it is looking
    at instead of presenting a guess as a decision.
    """
    if case and case.get("priority"):
        return str(case["priority"]), "assigned"
    return derive_priority(urgency), "derived"


def for_thread(thread_id: str) -> dict[str, Any]:
    """The case record for a thread, empty fields included."""
    row = decision_store().get_case(thread_id) or {}
    return {
        "thread_id": thread_id,
        "assignee": row.get("assignee"),
        "priority": row.get("priority"),
        "updated_at": row.get("updated_at"),
        "updated_by": row.get("updated_by"),
    }


def all_cases() -> dict[str, dict[str, Any]]:
    return decision_store().all_cases()


def assign(
    thread_id: str,
    *,
    assignee: str | None = None,
    priority: str | None = None,
    by: str,
    role: str,
) -> dict[str, Any]:
    """Set who owns a case and how urgent it is, and record who changed it.

    ``assignee`` may be an empty string, which unassigns: a case that is taken
    off someone has to be able to go back into the pool.
    """
    fields: dict[str, Any] = {}
    if assignee is not None:
        cleaned = str(assignee).strip()[:120]
        fields["assignee"] = cleaned or None
    cleaned_priority = normalise_priority(priority)
    if cleaned_priority:
        fields["priority"] = cleaned_priority
    if not fields:
        raise BadCaseField("send assignee or priority; nothing to change")

    before = for_thread(thread_id)
    after = decision_store().upsert_case(thread_id, fields, by)
    audit.record(
        {
            "event": "case_assigned",
            "thread_id": thread_id,
            "actor": by,
            "actor_role": role,
            "assignee": after.get("assignee"),
            "priority": after.get("priority"),
            "previous_assignee": before.get("assignee"),
            "previous_priority": before.get("priority"),
            "outcome": "assigned",
        }
    )
    return after


def add_comment(
    thread_id: str,
    body: str,
    *,
    author: str,
    role: str,
    kind: str = "comment",
) -> dict[str, Any]:
    """Append one human comment to a case."""
    text = (body or "").strip()
    if not text:
        raise BadCaseField("a comment needs some text")
    if len(text) > MAX_COMMENT_CHARS:
        raise BadCaseField(f"a comment is limited to {MAX_COMMENT_CHARS} characters")
    if kind not in COMMENT_KINDS:
        raise BadCaseField(f"kind must be one of {', '.join(COMMENT_KINDS)}")
    row = decision_store().record_comment(
        {
            "id": f"c-{uuid.uuid4().hex[:12]}",
            "thread_id": thread_id,
            "author": author,
            "role": role,
            "kind": kind,
            "body": text,
        }
    )
    if kind == "comment":
        # A plain comment is its own event. A decision reason is deliberately not
        # a second audit row: the approval decision's own row already carries the
        # note, and duplicating it would make one decision look like two records.
        audit.record(
            {
                "event": "case_comment",
                "thread_id": thread_id,
                "actor": author,
                "actor_role": role,
                "comment_id": row["id"],
                "body": text,
                "outcome": "commented",
            }
        )
    return row


def comments(thread_id: str, limit: int = 200) -> list[dict[str, Any]]:
    return decision_store().read_comments(thread_id=thread_id, limit=limit)


def reset() -> None:
    """Clear the file store (tests). Postgres rows are left alone on purpose."""
    store = decision_store()
    if isinstance(store, FileDecisionStore):
        store.case_path.unlink(missing_ok=True)
        store.comment_path.unlink(missing_ok=True)
