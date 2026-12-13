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

**Durability.** A container filesystem is not durable: a redeploy that replaces
the disk empties the queue. Set ``SUPPORT_AGENT_DATABASE_URL`` and the same
checkpointer runs on Postgres instead, in its own schema, so threads survive a
restart, a redeploy and a second instance. The SQLite path stays as the fallback
when no database is configured or the database cannot be reached, and
``/health`` says which one is live.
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


def database_url() -> str:
    """Postgres connection string for durable checkpoints, or an empty string."""
    return (os.environ.get("SUPPORT_AGENT_DATABASE_URL") or "").strip()


def pg_schema() -> str:
    return (os.environ.get("SUPPORT_AGENT_PG_SCHEMA") or "langgraph_support").strip()


# Why the last attempt to use Postgres failed. Surfaced by /health so a
# deployment that silently fell back can be diagnosed without log access.
_LAST_FALLBACK: dict[str, str] = {}


def build_checkpointer(kind: str | None = None) -> BaseCheckpointSaver[Any]:
    """Return a checkpointer: Postgres when configured, else SQLite, else memory."""
    choice = (kind or os.environ.get("SUPPORT_AGENT_CHECKPOINTER") or "").strip().lower()
    if choice in {"memory", "inmemory", "none"}:
        return InMemorySaver()
    wants_postgres = choice in {"postgres", "pg"} or (not choice and bool(database_url()))
    if wants_postgres:
        try:
            return _postgres_saver()
        except Exception as exc:  # noqa: BLE001 - never fail to boot on the database
            _LAST_FALLBACK["error"] = f"{type(exc).__name__}: {exc}"[:300]
            print(f"[support-agent] postgres checkpointer unavailable ({exc}); falling back.")
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver

        path = state_dir() / "sessions.sqlite"
        connection = sqlite3.connect(str(path), check_same_thread=False)
        return SqliteSaver(connection)
    except Exception as exc:  # noqa: BLE001 - memory saver keeps the demo running
        print(f"[support-agent] sqlite checkpointer unavailable ({exc}); using in-memory saver.")
        return InMemorySaver()


def _postgres_saver() -> BaseCheckpointSaver[Any]:
    """A PostgresSaver in its own schema, with the tables created if missing."""
    import psycopg
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row

    url = database_url()
    if not url:
        raise RuntimeError("SUPPORT_AGENT_DATABASE_URL is empty")
    schema = pg_schema()

    # the schema is created with the plain connection, then every checkpoint
    # statement runs with it first on the search_path
    with psycopg.connect(url, connect_timeout=20) as bootstrap:
        bootstrap.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        bootstrap.commit()

    connection = psycopg.connect(
        url,
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        options=f"-c search_path={schema}",
        connect_timeout=20,
    )
    saver = PostgresSaver(connection)
    saver.setup()
    return saver


def checkpointer_info(checkpointer: BaseCheckpointSaver[Any] | None) -> dict[str, Any]:
    """What ``/health`` reports about where state actually lives."""
    name = type(checkpointer).__name__ if checkpointer is not None else "none"
    durable = name == "PostgresSaver"
    info: dict[str, Any] = {
        "checkpointer": name,
        "durable": durable,
        "durable_why": (
            "checkpoints are written to Postgres, so threads survive a restart and a redeploy"
            if durable
            else "checkpoints are on the instance disk: a redeploy that replaces the disk empties the queue"
        ),
    }
    if durable:
        info["pg_schema"] = pg_schema()
    elif _LAST_FALLBACK.get("error"):
        info["checkpointer_error"] = _LAST_FALLBACK["error"]
    return info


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
