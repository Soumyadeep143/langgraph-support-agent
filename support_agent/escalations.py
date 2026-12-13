"""Escalations for approvals that have waited too long.

Kept beside the checkpointer rather than inside it: the thread is parked at an
interrupt, and writing into that state to record a hand-off would risk the very
suspension the gate depends on. So this is a small JSON map from thread id to
the hand-off, merged into the thread summary on read.

On disk, like the audit log, so it does not survive a redeploy. Stated in
DEPLOYMENT_REPORT.md.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import state_dir

_LOCK = threading.Lock()


def _path() -> Path:
    return state_dir() / "escalations.json"


def _load() -> dict[str, dict[str, Any]]:
    path = _path()
    if not path.exists():
        return {}
    try:
        data: dict[str, dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
        return data
    except (json.JSONDecodeError, OSError):
        return {}


def record(thread_id: str, reason: str, by: str | None = None) -> dict[str, Any]:
    row = {
        "thread_id": thread_id,
        "reason": reason,
        "by": by or "operator",
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with _LOCK:
        data = _load()
        data[thread_id] = row
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    return row


def get(thread_id: str) -> dict[str, Any] | None:
    return _load().get(thread_id)


def all_rows() -> dict[str, dict[str, Any]]:
    return _load()


def reset() -> None:
    _path().unlink(missing_ok=True)
