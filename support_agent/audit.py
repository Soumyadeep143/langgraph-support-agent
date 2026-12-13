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

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import state_dir

_LOCK = threading.Lock()


def audit_path() -> Path:
    return state_dir() / "audit.jsonl"


def record(event: dict[str, Any]) -> dict[str, Any]:
    """Append one row and return it as written."""
    row = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), **event}
    path = audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
            handle.flush()
    return row


def read(limit: int = 100, thread_id: str | None = None) -> list[dict[str, Any]]:
    """Newest first. An unreadable log reads as empty rather than failing."""
    path = audit_path()
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if thread_id and row.get("thread_id") != thread_id:
                    continue
                rows.append(row)
    except OSError:
        return []
    rows.reverse()
    return rows[: max(1, min(int(limit or 100), 500))]


def reset() -> None:
    audit_path().unlink(missing_ok=True)
