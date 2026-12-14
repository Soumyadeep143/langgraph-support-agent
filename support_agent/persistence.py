"""Durable decision store: the audit log and the escalation records.

Both used to be JSON on the container disk, which meant a redeploy erased the
record of what had been decided. Threads survive because they are checkpoints in
Postgres; these two are now stored the same way, so the answer to "who approved
this and when" outlives the container.

Two implementations behind one interface:

* :class:`FileDecisionStore` - JSON files under the state directory. Used by the
  CLI, the test suite and any deployment with no database configured.
* :class:`PostgresDecisionStore` - two tables in the same schema as the
  checkpoints, so one connection string covers all of it.

``SUPPORT_AGENT_DECISION_STORE=postgres|file`` forces a choice; otherwise
Postgres is used when ``SUPPORT_AGENT_DATABASE_URL`` is set. ``/health`` reports
which one is live, so a deployment that fell back says so instead of pretending.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Protocol

from .config import state_dir

AUDIT_TABLE = "decision_audit"
ESCALATION_TABLE = "decision_escalations"
CASE_TABLE = "case_records"
COMMENT_TABLE = "case_comments"
ACCOUNT_TABLE = "operator_accounts"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _case_conflict_set(has_assignee: bool, has_priority: bool) -> str:
    """The ON CONFLICT clause for a case row, built from the fields that came in.

    A field that was not supplied keeps its old value. A field that was supplied
    takes the new one, including an explicit NULL, which is how unassigning is
    expressed. COALESCE looked like the tidy way to do both and cannot: it cannot
    tell "not supplied" from "cleared", so releasing a case silently kept the
    assignee and the API answered 200. The file store never had the bug, so it
    only appeared against Postgres.
    """
    assignee = "EXCLUDED.assignee" if has_assignee else f"{CASE_TABLE}.assignee"
    priority = "EXCLUDED.priority" if has_priority else f"{CASE_TABLE}.priority"
    return (
        f"assignee = {assignee}, priority = {priority}, "
        "updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by"
    )


class DecisionStore(Protocol):
    kind: str

    def record_audit(self, row: dict[str, Any]) -> dict[str, Any]: ...

    def read_audit(
        self, limit: int = 100, thread_id: str | None = None
    ) -> list[dict[str, Any]]: ...

    def record_escalation(self, thread_id: str, reason: str, by: str) -> dict[str, Any]: ...

    def get_escalation(self, thread_id: str) -> dict[str, Any] | None: ...

    def all_escalations(self) -> dict[str, dict[str, Any]]: ...

    def upsert_case(self, thread_id: str, fields: dict[str, Any], by: str) -> dict[str, Any]: ...

    def get_case(self, thread_id: str) -> dict[str, Any] | None: ...

    def all_cases(self) -> dict[str, dict[str, Any]]: ...

    def record_comment(self, row: dict[str, Any]) -> dict[str, Any]: ...

    def read_comments(
        self, thread_id: str | None = None, limit: int = 200
    ) -> list[dict[str, Any]]: ...

    def upsert_account(self, email: str, fields: dict[str, Any], by: str) -> dict[str, Any]: ...

    def list_accounts(self) -> dict[str, dict[str, Any]]: ...

    def delete_account(self, email: str) -> bool: ...


class FileDecisionStore:
    """JSON files beside the service. Correct for one host, lost on redeploy."""

    kind = "file"

    def __init__(self, directory: Path | None = None) -> None:
        self._dir = directory or state_dir()
        self._lock = threading.Lock()

    @property
    def audit_path(self) -> Path:
        return self._dir / "audit.jsonl"

    @property
    def escalation_path(self) -> Path:
        return self._dir / "escalations.json"

    def record_audit(self, row: dict[str, Any]) -> dict[str, Any]:
        written = {"ts": _now(), **row}
        path = self.audit_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(written, sort_keys=True) + "\n")
            handle.flush()
        return written

    def read_audit(self, limit: int = 100, thread_id: str | None = None) -> list[dict[str, Any]]:
        path = self.audit_path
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
        # Newest first. Timestamps can collide within a millisecond, so the file
        # order breaks the tie: later lines were written later.
        rows.reverse()
        return rows[:limit]

    def _read_escalations(self) -> dict[str, dict[str, Any]]:
        path = self.escalation_path
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8")) or {}
        except (OSError, json.JSONDecodeError):
            return {}

    def record_escalation(self, thread_id: str, reason: str, by: str) -> dict[str, Any]:
        row = {"thread_id": thread_id, "reason": reason, "by": by, "at": _now()}
        with self._lock:
            data = self._read_escalations()
            data[thread_id] = row
            path = self.escalation_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return row

    def get_escalation(self, thread_id: str) -> dict[str, Any] | None:
        return self._read_escalations().get(thread_id)

    def all_escalations(self) -> dict[str, dict[str, Any]]:
        return self._read_escalations()

    @property
    def case_path(self) -> Path:
        return self._dir / "cases.json"

    @property
    def comment_path(self) -> Path:
        return self._dir / "comments.jsonl"

    def _read_cases(self) -> dict[str, dict[str, Any]]:
        path = self.case_path
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8")) or {}
        except (OSError, json.JSONDecodeError):
            return {}

    def upsert_case(self, thread_id: str, fields: dict[str, Any], by: str) -> dict[str, Any]:
        with self._lock:
            data = self._read_cases()
            row = {**data.get(thread_id, {}), **fields, "updated_at": _now(), "updated_by": by}
            data[thread_id] = row
            path = self.case_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return {"thread_id": thread_id, **row}

    def get_case(self, thread_id: str) -> dict[str, Any] | None:
        row = self._read_cases().get(thread_id)
        return {"thread_id": thread_id, **row} if row else None

    def all_cases(self) -> dict[str, dict[str, Any]]:
        return {key: {"thread_id": key, **row} for key, row in self._read_cases().items()}

    def record_comment(self, row: dict[str, Any]) -> dict[str, Any]:
        written = {"at": _now(), **row}
        path = self.comment_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(written, sort_keys=True) + "\n")
            handle.flush()
        return written

    @property
    def account_path(self) -> Path:
        return self._dir / "accounts.json"

    def _read_accounts(self) -> dict[str, dict[str, Any]]:
        path = self.account_path
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8")) or {}
        except (OSError, json.JSONDecodeError):
            return {}

    def upsert_account(self, email: str, fields: dict[str, Any], by: str) -> dict[str, Any]:
        with self._lock:
            data = self._read_accounts()
            row = {
                **data.get(email, {}),
                **fields,
                "email": email,
                "updated_at": _now(),
                "updated_by": by,
            }
            data[email] = row
            path = self.account_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return row

    def list_accounts(self) -> dict[str, dict[str, Any]]:
        return self._read_accounts()

    def delete_account(self, email: str) -> bool:
        with self._lock:
            data = self._read_accounts()
            if email not in data:
                return False
            data.pop(email)
            path = self.account_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            return True

    def read_comments(self, thread_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        path = self.comment_path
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
        return rows[: max(1, int(limit))]


class _ReusedConnection:
    """A psycopg connection whose context manager does not close it.

    psycopg's own ``with connection`` commits and closes on exit, which is right
    for a one-shot connection and wrong for a store that answers four queries per
    request: each one paid a TCP handshake, an auth round trip and a search_path.
    Autocommit is on, so there is no transaction to manage here; the only thing the
    context manager has to do is hand the connection back.
    """

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)

    def __enter__(self) -> Any:
        return self._connection

    def __exit__(self, *exc_info: object) -> Literal[False]:
        return False


class PostgresDecisionStore:
    """Two tables in the checkpoint schema, so decisions outlive the container."""

    kind = "postgres"

    def __init__(self) -> None:
        from .memory import database_url, pg_schema

        self._url = database_url()
        if not self._url:
            raise RuntimeError("SUPPORT_AGENT_DATABASE_URL is empty")
        self._schema = pg_schema()
        self._lock = threading.Lock()
        self._conn: Any | None = None
        self._ready = False
        # Prove the database answers before anyone depends on it: a store that
        # only fails on first use would make /health claim durable decisions it
        # cannot actually keep.
        probe = self._connect()
        probe.close()

    def _reused(self) -> Any:
        """The cached connection, opened once and reused, guarded by a lock."""
        with self._lock:
            connection = self._conn
            if connection is not None and not getattr(connection, "closed", False):
                return _ReusedConnection(connection)
            connection = self._connect()
            self._conn = connection
            return _ReusedConnection(connection)

    def _connect(self) -> Any:
        import psycopg
        from psycopg.rows import dict_row

        connection = psycopg.connect(
            self._url,
            autocommit=True,
            prepare_threshold=0,
            row_factory=dict_row,
            options=f"-c search_path={self._schema}",
            connect_timeout=20,
        )
        if not self._ready:
            connection.execute(f"CREATE SCHEMA IF NOT EXISTS {self._schema}")
            connection.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {AUDIT_TABLE} (
                    id bigserial PRIMARY KEY,
                    ts timestamptz NOT NULL,
                    thread_id text,
                    event text,
                    payload jsonb NOT NULL
                )
                """
            )
            connection.execute(
                f"CREATE INDEX IF NOT EXISTS {AUDIT_TABLE}_thread_idx ON {AUDIT_TABLE} (thread_id, ts DESC)"
            )
            connection.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {ESCALATION_TABLE} (
                    thread_id text PRIMARY KEY,
                    at timestamptz NOT NULL,
                    handled_by text NOT NULL,
                    reason text NOT NULL
                )
                """
            )
            connection.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {CASE_TABLE} (
                    thread_id text PRIMARY KEY,
                    assignee text,
                    priority text,
                    updated_at timestamptz NOT NULL,
                    updated_by text NOT NULL
                )
                """
            )
            connection.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {COMMENT_TABLE} (
                    id text PRIMARY KEY,
                    thread_id text NOT NULL,
                    at timestamptz NOT NULL,
                    author text NOT NULL,
                    role text NOT NULL,
                    kind text NOT NULL,
                    body text NOT NULL
                )
                """
            )
            connection.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {ACCOUNT_TABLE} (
                    email text PRIMARY KEY,
                    name text NOT NULL,
                    role text NOT NULL,
                    password_hash text NOT NULL,
                    disabled boolean NOT NULL DEFAULT false,
                    updated_at timestamptz NOT NULL,
                    updated_by text NOT NULL
                )
                """
            )
            connection.execute(
                f"CREATE INDEX IF NOT EXISTS {COMMENT_TABLE}_thread_idx "
                f"ON {COMMENT_TABLE} (thread_id, at DESC)"
            )
            self._ready = True
        return connection

    def record_audit(self, row: dict[str, Any]) -> dict[str, Any]:
        written = {"ts": _now(), **row}
        with self._lock, self._connect() as connection:
            connection.execute(
                f"INSERT INTO {AUDIT_TABLE} (ts, thread_id, event, payload) VALUES (%s, %s, %s, %s)",
                (
                    written["ts"],
                    written.get("thread_id"),
                    written.get("event"),
                    json.dumps(written, sort_keys=True),
                ),
            )
        return written

    def read_audit(self, limit: int = 100, thread_id: str | None = None) -> list[dict[str, Any]]:
        query = f"SELECT payload FROM {AUDIT_TABLE}"
        params: list[Any] = []
        if thread_id:
            query += " WHERE thread_id = %s"
            params.append(thread_id)
        query += " ORDER BY ts DESC, id DESC LIMIT %s"
        params.append(max(1, min(int(limit), 1000)))
        with self._reused() as connection:
            rows = connection.execute(query, params).fetchall()
        return [row["payload"] for row in rows]

    def record_escalation(self, thread_id: str, reason: str, by: str) -> dict[str, Any]:
        at = _now()
        with self._lock, self._connect() as connection:
            connection.execute(
                f"""
                INSERT INTO {ESCALATION_TABLE} (thread_id, at, handled_by, reason)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (thread_id) DO UPDATE
                    SET at = EXCLUDED.at, handled_by = EXCLUDED.handled_by, reason = EXCLUDED.reason
                """,
                (thread_id, at, by, reason),
            )
        return {"thread_id": thread_id, "reason": reason, "by": by, "at": at}

    def get_escalation(self, thread_id: str) -> dict[str, Any] | None:
        with self._reused() as connection:
            row = connection.execute(
                f"SELECT thread_id, reason, handled_by, at FROM {ESCALATION_TABLE} WHERE thread_id = %s",
                (thread_id,),
            ).fetchone()
        return _escalation_row(row) if row else None

    def all_escalations(self) -> dict[str, dict[str, Any]]:
        with self._reused() as connection:
            rows = connection.execute(
                f"SELECT thread_id, reason, handled_by, at FROM {ESCALATION_TABLE}"
            ).fetchall()
        return {row["thread_id"]: _escalation_row(row) for row in rows}

    def upsert_case(self, thread_id: str, fields: dict[str, Any], by: str) -> dict[str, Any]:
        at = _now()
        with self._lock, self._connect() as connection:
            connection.execute(
                f"""
                INSERT INTO {CASE_TABLE} (thread_id, assignee, priority, updated_at, updated_by)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (thread_id) DO UPDATE SET
                    {_case_conflict_set("assignee" in fields, "priority" in fields)}
                """,
                (thread_id, fields.get("assignee"), fields.get("priority"), at, by),
            )
        return self.get_case(thread_id) or {
            "thread_id": thread_id,
            "updated_at": at,
            "updated_by": by,
        }

    def get_case(self, thread_id: str) -> dict[str, Any] | None:
        with self._reused() as connection:
            row = connection.execute(
                f"SELECT thread_id, assignee, priority, updated_at, updated_by FROM {CASE_TABLE} "
                "WHERE thread_id = %s",
                (thread_id,),
            ).fetchone()
        return _case_row(row) if row else None

    def all_cases(self) -> dict[str, dict[str, Any]]:
        with self._reused() as connection:
            rows = connection.execute(
                f"SELECT thread_id, assignee, priority, updated_at, updated_by FROM {CASE_TABLE}"
            ).fetchall()
        return {row["thread_id"]: _case_row(row) for row in rows}

    def record_comment(self, row: dict[str, Any]) -> dict[str, Any]:
        written = {"at": _now(), **row}
        with self._lock, self._connect() as connection:
            connection.execute(
                f"""
                INSERT INTO {COMMENT_TABLE} (id, thread_id, at, author, role, kind, body)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    written["id"],
                    written["thread_id"],
                    written["at"],
                    written["author"],
                    written["role"],
                    written["kind"],
                    written["body"],
                ),
            )
        return written

    def read_comments(self, thread_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        query = f"SELECT id, thread_id, at, author, role, kind, body FROM {COMMENT_TABLE}"
        params: list[Any] = []
        if thread_id:
            query += " WHERE thread_id = %s"
            params.append(thread_id)
        query += " ORDER BY at DESC, id DESC LIMIT %s"
        params.append(max(1, min(int(limit), 1000)))
        with self._reused() as connection:
            rows = connection.execute(query, params).fetchall()
        return [_comment_row(row) for row in rows]

    def upsert_account(self, email: str, fields: dict[str, Any], by: str) -> dict[str, Any]:
        at = _now()
        with self._lock, self._connect() as connection:
            connection.execute(
                f"""
                INSERT INTO {ACCOUNT_TABLE}
                    (email, name, role, password_hash, disabled, updated_at, updated_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (email) DO UPDATE SET
                    name = EXCLUDED.name,
                    role = EXCLUDED.role,
                    password_hash = EXCLUDED.password_hash,
                    disabled = EXCLUDED.disabled,
                    updated_at = EXCLUDED.updated_at,
                    updated_by = EXCLUDED.updated_by
                """,
                (
                    email,
                    fields.get("name") or email,
                    fields.get("role") or "viewer",
                    fields.get("password_hash") or "",
                    bool(fields.get("disabled")),
                    at,
                    by,
                ),
            )
        return self.list_accounts().get(email, {})

    def list_accounts(self) -> dict[str, dict[str, Any]]:
        with self._reused() as connection:
            rows = connection.execute(
                f"SELECT email, name, role, password_hash, disabled, updated_at, updated_by "
                f"FROM {ACCOUNT_TABLE}"
            ).fetchall()
        return {row["email"]: _account_row(row) for row in rows}

    def delete_account(self, email: str) -> bool:
        with self._lock, self._connect() as connection:
            result = connection.execute(f"DELETE FROM {ACCOUNT_TABLE} WHERE email = %s", (email,))
            return bool(result.rowcount)


def _escalation_row(row: dict[str, Any]) -> dict[str, Any]:
    at = row["at"]
    return {
        "thread_id": row["thread_id"],
        "reason": row["reason"],
        "by": row["handled_by"],
        "at": at.isoformat(timespec="seconds") if hasattr(at, "isoformat") else str(at),
    }


def _account_row(row: dict[str, Any]) -> dict[str, Any]:
    at = row["updated_at"]
    return {
        "email": row["email"],
        "name": row["name"],
        "role": row["role"],
        "password_hash": row["password_hash"],
        "disabled": bool(row["disabled"]),
        "updated_at": at.isoformat(timespec="seconds") if hasattr(at, "isoformat") else str(at),
        "updated_by": row["updated_by"],
    }


def _case_row(row: dict[str, Any]) -> dict[str, Any]:
    at = row["updated_at"]
    return {
        "thread_id": row["thread_id"],
        "assignee": row["assignee"],
        "priority": row["priority"],
        "updated_at": at.isoformat(timespec="seconds") if hasattr(at, "isoformat") else str(at),
        "updated_by": row["updated_by"],
    }


def _comment_row(row: dict[str, Any]) -> dict[str, Any]:
    at = row["at"]
    return {
        "id": row["id"],
        "thread_id": row["thread_id"],
        "at": at.isoformat(timespec="seconds") if hasattr(at, "isoformat") else str(at),
        "author": row["author"],
        "role": row["role"],
        "kind": row["kind"],
        "body": row["body"],
    }


_STORE: DecisionStore | None = None
_STORE_LOCK = threading.Lock()


def reset_store() -> None:
    """Drop the cached store (tests and config changes)."""
    global _STORE
    with _STORE_LOCK:
        _STORE = None


def decision_store() -> DecisionStore:
    """The store this process uses, chosen once and cached."""
    global _STORE
    with _STORE_LOCK:
        if _STORE is not None:
            return _STORE
        choice = (os.environ.get("SUPPORT_AGENT_DECISION_STORE") or "").strip().lower()
        wants_postgres = choice in {"postgres", "pg"} or (
            not choice and bool(os.environ.get("SUPPORT_AGENT_DATABASE_URL", "").strip())
        )
        if wants_postgres:
            try:
                _STORE = PostgresDecisionStore()
                return _STORE
            except Exception as exc:  # noqa: BLE001 - a database outage must not stop decisions
                print(f"[support-agent] postgres decision store unavailable ({exc}); using files.")
        _STORE = FileDecisionStore()
        return _STORE


def store_info() -> dict[str, Any]:
    """What ``/health`` reports about where decisions are kept."""
    store = decision_store()
    return {
        "decision_store": store.kind,
        "decisions_durable": store.kind == "postgres",
    }
