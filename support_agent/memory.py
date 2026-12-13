"""Two kinds of memory.

1. **Conversation memory** - a LangGraph checkpointer keyed by ``thread_id``.
   Every message, the resolved customer/order and the pending action survive
   between turns, so "what about a refund for it?" resolves "it" to the order
   discussed one turn earlier.

2. **Customer memory** - a small JSON profile per customer (contact count, last
   intent, last thread) that survives across threads and process restarts. It is
   advisory context for the reply, never an input to eligibility or routing.

SQLite is used when ``langgraph-checkpoint-sqlite`` is installed (the default, so
the CLI keeps sessions across processes); otherwise the graph falls back to the
in-process saver.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from .config import state_dir


def build_checkpointer(kind: str | None = None) -> BaseCheckpointSaver[Any]:
    """Return a checkpointer: sqlite when available, else in-process memory."""
    choice = (kind or os.environ.get("SUPPORT_AGENT_CHECKPOINTER") or "sqlite").strip().lower()
    if choice in {"memory", "inmemory", "none"}:
        return InMemorySaver()
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver

        path = state_dir() / "sessions.sqlite"
        connection = sqlite3.connect(str(path), check_same_thread=False)
        return SqliteSaver(connection)
    except Exception as exc:  # noqa: BLE001 - memory saver keeps the demo running
        print(f"[support-agent] sqlite checkpointer unavailable ({exc}); using in-memory saver.")
        return InMemorySaver()


def close_checkpointer(checkpointer: BaseCheckpointSaver[Any] | None) -> None:
    """Close the underlying SQLite connection on shutdown, if there is one.

    In-process savers have nothing to close; closing the SQLite connection is what
    lets the container exit cleanly instead of waiting on a lock.
    """
    connection = getattr(checkpointer, "conn", None)
    if connection is None:
        return
    with contextlib.suppress(Exception):  # shutdown must never raise
        connection.close()


class CustomerMemory:
    """Advisory per-customer profile stored as JSON in the state directory."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (state_dir() / "customer_memory.json")
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, Any]] = {}
        if self.path.exists():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self._data = {}

    def get(self, customer_id: str | None) -> dict[str, Any]:
        if not customer_id:
            return {}
        return dict(self._data.get(customer_id, {}))

    def remember(self, customer_id: str | None, **facts: Any) -> dict[str, Any]:
        if not customer_id:
            return {}
        with self._lock:
            profile = self._data.setdefault(customer_id, {"contacts": 0})
            profile["contacts"] = int(profile.get("contacts", 0)) + 1
            profile.update({key: value for key, value in facts.items() if value is not None})
            self._flush()
            return dict(profile)

    def _flush(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._data, indent=2, sort_keys=True), encoding="utf-8")
        except OSError:
            pass  # memory is advisory; never fail a ticket over it


_memory: CustomerMemory | None = None


def get_customer_memory() -> CustomerMemory:
    global _memory
    if _memory is None:
        _memory = CustomerMemory()
    return _memory


def reset_customer_memory(path: Path | None = None) -> CustomerMemory:
    global _memory
    _memory = CustomerMemory(path)
    if path is None:
        _memory.path.unlink(missing_ok=True)
        _memory._data = {}
    return _memory
