"""Turn handling on top of the compiled graph.

``SupportAgent`` is what the API and the CLI both call: it owns the checkpointer,
maps a thread id to a LangGraph config, starts turns, resumes an approval, and
returns a flat ``TurnResult`` instead of raw graph state.
"""

from __future__ import annotations

import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from .config import IST, approval_sla_minutes, now
from .graph import build_graph
from .logging import ensure_request_id, get_logger
from .memory import build_checkpointer
from .persistence import decision_store

CITATION_RE = re.compile(r"\bKB-[A-Z]+-\d+\b")

log = get_logger()

# One lock per thread. Two decisions arriving together on the same parked thread
# are serialised here, so the second one sees that nothing is pending and gets a
# 409 instead of resuming the graph a second time. The registry itself is guarded
# so two threads cannot create the same lock twice.
# Why the queue's fast path declined, if it did. /health reports it, because a
# silent fallback is a slow queue nobody can explain.
_FAST_PATH: dict[str, str] = {}

_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


def _age_seconds(requested_at: str | None) -> int | None:
    """Seconds since an approval was requested, or None if it was never asked.

    Measured against the injectable clock, the same one that stamps the request,
    so a frozen clock cannot make a fresh approval look overdue.
    """
    if not requested_at:
        return None
    try:
        asked = datetime.fromisoformat(requested_at)
    except ValueError:
        return None
    if asked.tzinfo is None:
        asked = asked.replace(tzinfo=asked.tzinfo or IST)
    return max(0, int((now() - asked).total_seconds()))


def thread_lock(thread_id: str) -> threading.Lock:
    """The lock for one thread id, created on first use."""
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(thread_id)
        if lock is None:
            lock = threading.Lock()
            _THREAD_LOCKS[thread_id] = lock
        return lock


class NoPendingApproval(RuntimeError):
    """Raised when a resume is sent to a thread that is not parked at the gate."""


@dataclass
class TurnResult:
    thread_id: str
    turn: int
    status: str
    intent: str
    confidence: float
    triage_source: str
    urgency: str
    response: str
    tools_called: list[str] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    order_id: str | None = None
    customer_id: str | None = None
    requires_approval: bool = False
    pending_action: dict[str, Any] | None = None
    approval: dict[str, Any] | None = None
    action_result: dict[str, Any] | None = None
    escalation: dict[str, Any] | None = None
    kb_citations: list[str] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)
    node_events: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class SupportAgent:
    def __init__(
        self, checkpointer: BaseCheckpointSaver[Any] | None = None, graph: Any | None = None
    ) -> None:
        self.checkpointer = checkpointer if checkpointer is not None else build_checkpointer()
        self.graph = graph if graph is not None else build_graph(self.checkpointer)
        # idempotency keys already answered, so a retried decision replays the
        # same result instead of resuming the graph again
        self._decisions: dict[str, dict[str, Any]] = {}
        self._decisions_guard = threading.Lock()

    # ------------------------------------------------------------------ helpers
    def _config(self, thread_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": thread_id}}

    @staticmethod
    def new_thread_id() -> str:
        return f"t-{uuid.uuid4().hex[:12]}"

    def _snapshot(self, thread_id: str) -> dict[str, Any]:
        snapshot = self.graph.get_state(self._config(thread_id))
        return dict(snapshot.values or {})

    def _to_result(self, values: dict[str, Any], thread_id: str) -> TurnResult:
        interrupts = list(values.get("__interrupt__") or [])
        pending_action = None
        if interrupts:
            payload = getattr(interrupts[0], "value", interrupts[0])
            if isinstance(payload, dict):
                pending_action = payload.get("action")
        response = values.get("response") or ""
        status = "awaiting_approval" if interrupts else (values.get("status") or "resolved")
        citations = sorted(set(CITATION_RE.findall(response)))
        return TurnResult(
            thread_id=thread_id,
            turn=int(values.get("turn") or 1),
            status=status,
            intent=values.get("intent") or "unknown",
            confidence=float(values.get("confidence") or 0.0),
            triage_source=values.get("triage_source") or "",
            urgency=values.get("urgency") or "normal",
            response=response,
            tools_called=[call["name"] for call in values.get("tool_calls", [])],
            tool_calls=list(values.get("tool_calls", [])),
            order_id=values.get("order_id"),
            customer_id=values.get("customer_id"),
            requires_approval=bool(values.get("requires_approval")),
            pending_action=pending_action if interrupts else values.get("pending_action"),
            approval=values.get("approval"),
            action_result=values.get("action_result"),
            escalation=values.get("escalation"),
            kb_citations=citations,
            trace=list(values.get("trace", [])),
            node_events=list(values.get("node_events", [])),
        )

    @staticmethod
    def _log_turn(event: str, result: TurnResult, started: float) -> None:
        log.info(
            event,
            extra={
                "event": event,
                "thread_id": result.thread_id,
                "turn": result.turn,
                "intent": result.intent,
                "status": result.status,
                "tools": ",".join(result.tools_called),
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            },
        )

    # --------------------------------------------------------------------- turns
    def handle_message(
        self, thread_id: str, message: str, customer_email: str | None = None
    ) -> TurnResult:
        """Run one customer message through the graph."""
        if not thread_id:
            thread_id = self.new_thread_id()
        with thread_lock(thread_id):
            return self._run_turn(thread_id, message, customer_email)

    def _run_turn(
        self, thread_id: str, message: str, customer_email: str | None = None
    ) -> TurnResult:
        """The body of a turn. Callers hold the thread's lock."""
        ensure_request_id()
        started = time.perf_counter()
        previous = self._snapshot(thread_id)
        turn = int(previous.get("turn") or 0) + 1
        log.info(
            "turn.start",
            extra={
                "event": "turn.start",
                "thread_id": thread_id,
                "turn": turn,
                "ticket_chars": len(message or ""),
            },
        )
        inputs = {
            "thread_id": thread_id,
            "turn": turn,
            "ticket": message,
            "messages": [HumanMessage(content=message)],
            "customer_email": customer_email or previous.get("customer_email"),
        }
        try:
            values = self.graph.invoke(inputs, self._config(thread_id))
        except Exception:
            log.exception(
                "turn.failed",
                extra={
                    "event": "turn.failed",
                    "thread_id": thread_id,
                    "turn": turn,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            raise
        result = self._to_result(dict(values), thread_id)
        self._log_turn("turn.complete", result, started)
        return result

    def resume(
        self,
        thread_id: str,
        decision: str,
        approver: str | None = None,
        note: str | None = None,
        idempotency_key: str | None = None,
    ) -> TurnResult:
        """Send a human decision to a thread parked at the approval gate.

        Serialised per thread: the second of two simultaneous decisions finds
        nothing pending and raises ``NoPendingApproval``, which the API turns
        into a 409. A repeated ``idempotency_key`` replays the first answer
        instead of resuming the graph again, so a client retry after a timeout
        cannot issue a second refund.
        """
        with thread_lock(thread_id):
            if idempotency_key:
                with self._decisions_guard:
                    cached = self._decisions.get(idempotency_key)
                if cached is not None and cached.get("thread_id") == thread_id:
                    log.info(
                        "turn.replay",
                        extra={
                            "event": "turn.replay",
                            "thread_id": thread_id,
                            "idempotency_key": idempotency_key,
                        },
                    )
                    replay: TurnResult = cached["result"]
                    return replay
            if self.pending(thread_id) is None:
                raise NoPendingApproval(f"thread {thread_id!r} has no action waiting for approval")
            ensure_request_id()
            started = time.perf_counter()
            log.info(
                "turn.resume",
                extra={
                    "event": "turn.resume",
                    "thread_id": thread_id,
                    "decision": decision,
                    "approver": approver or "unspecified",
                    "idempotency_key": idempotency_key or "",
                },
            )
            values = self.graph.invoke(
                Command(resume={"decision": decision, "approver": approver, "note": note}),
                self._config(thread_id),
            )
            result = self._to_result(dict(values), thread_id)
            if idempotency_key:
                with self._decisions_guard:
                    self._decisions[idempotency_key] = {
                        "thread_id": thread_id,
                        "result": result,
                    }
            self._log_turn("turn.resolved", result, started)
            return result

    @staticmethod
    def _pending_from(snapshot: Any) -> dict[str, Any] | None:
        """The pending payload inside a state snapshot, or None.

        Split out from :meth:`pending` so a caller that already holds a snapshot
        does not pay for a second read of the same state: on a hosted checkpointer
        every read is a round trip, and the queue was making two per thread.
        """
        interrupts = list((getattr(snapshot, "values", None) or {}).get("__interrupt__") or [])
        if not interrupts:
            # the interrupt lives on the snapshot itself in some versions
            interrupts = list(getattr(snapshot, "interrupts", ()) or ())
        if not interrupts:
            return None
        payload = getattr(interrupts[0], "value", interrupts[0])
        return payload if isinstance(payload, dict) else {"value": payload}

    def pending(self, thread_id: str) -> dict[str, Any] | None:
        return self._pending_from(self.graph.get_state(self._config(thread_id)))

    def history(self, thread_id: str) -> list[dict[str, Any]]:
        values = self._snapshot(thread_id)
        turns: list[dict[str, Any]] = []
        for message in values.get("messages", []):
            if isinstance(message, HumanMessage):
                turns.append({"role": "customer", "content": message.content})
            elif isinstance(message, AIMessage):
                turns.append({"role": "agent", "content": message.content})
        return turns

    def state_summary(self, thread_id: str) -> dict[str, Any]:
        snapshot = self.graph.get_state(self._config(thread_id))
        values = dict(getattr(snapshot, "values", None) or {})
        if not values:
            return {"thread_id": thread_id, "found": False}
        pending = self._pending_from(snapshot) or {}
        requested_at = values.get("approval_requested_at") or pending.get("requested_at")
        age = _age_seconds(requested_at)
        escalation = values.get("escalation")
        if not escalation:
            from . import escalations

            escalation = escalations.get(thread_id)
        return {
            "thread_id": thread_id,
            "found": True,
            "turn": values.get("turn"),
            "status": values.get("status") or ("awaiting_approval" if pending else ""),
            "intent": values.get("intent"),
            "confidence": values.get("confidence"),
            "urgency": values.get("urgency"),
            "triage_source": values.get("triage_source"),
            "order_id": values.get("order_id"),
            "customer_id": values.get("customer_id"),
            "customer_email": values.get("customer_email"),
            "pending_action": pending.get("action"),
            "pending_requested_at": requested_at,
            "pending_age_seconds": age,
            "pending_overdue": bool(age is not None and age > approval_sla_minutes() * 60),
            "approval_sla_minutes": approval_sla_minutes(),
            "approval": values.get("approval"),
            "action_result": values.get("action_result"),
            "escalation": escalation,
            "response": values.get("response") or "",
            "tools_called": [call["name"] for call in values.get("tool_calls", [])],
            "tool_calls": list(values.get("tool_calls", [])),
            "kb_citations": sorted(set(CITATION_RE.findall(values.get("response") or ""))),
            "trace": list(values.get("trace", [])),
            "node_events": list(values.get("node_events", [])),
            "history": self.history(thread_id),
        }

    def workflow_history(self, thread_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """Every checkpoint the graph wrote for a thread, newest first.

        This is the checkpointer's own record, not a log this service keeps
        beside it: each row is a real state snapshot with the step number, what
        wrote it and which node the graph was about to run. Reading it cannot
        change the thread, so it is safe to offer on a parked approval.
        """
        rows: list[dict[str, Any]] = []
        try:
            history = self.graph.get_state_history(self._config(thread_id))
        except Exception:  # noqa: BLE001 - a saver without history is not a 500
            return rows
        for snapshot in history:
            values = getattr(snapshot, "values", None) or {}
            meta = getattr(snapshot, "metadata", None) or {}
            config = getattr(snapshot, "config", None) or {}
            rows.append(
                {
                    "step": meta.get("step"),
                    "source": meta.get("source"),
                    # This version of the checkpointer does not record writes in
                    # the metadata, so the node that produced a snapshot is read
                    # from the older snapshot's `next`: that is the node that
                    # was about to run when it was taken.
                    "ran": None,
                    "next": list(getattr(snapshot, "next", ()) or ()),
                    "created_at": str(getattr(snapshot, "created_at", "") or ""),
                    "checkpoint_id": (config.get("configurable") or {}).get("checkpoint_id"),
                    "turn": values.get("turn"),
                    "status": values.get("status"),
                    "intent": values.get("intent"),
                }
            )
            if len(rows) >= max(1, limit):
                break
        # Newest first, so the older row at i+1 is the one whose `next` is the
        # node that produced row i.
        for index in range(len(rows) - 1):
            following = rows[index + 1]["next"]
            rows[index]["ran"] = following[0] if following else None
        return rows

    def _newest_per_thread_from_postgres(
        self, limit: int
    ) -> dict[str, tuple[str, dict[str, Any]]] | None:
        """Newest channel values per thread, in one query, or None.

        The generic checkpointer API lists every checkpoint row, and against a
        hosted database that is the whole table: a queue read paid for it whether
        it wanted one thread or two hundred. One DISTINCT ON query returns a row
        per thread instead.

        Deliberately best-effort. The table and column shape belong to the
        checkpointer's own library, so anything unexpected - a different saver, a
        bytea column, a renamed table - falls back to the generic listing rather
        than failing the queue.
        """
        from .memory import database_url, pg_schema

        url = database_url()
        if not url:
            _FAST_PATH["error"] = "no database configured"
            return None
        try:
            import psycopg

            with psycopg.connect(
                url,
                connect_timeout=15,
                options=f"-c search_path={pg_schema()}",
            ) as connection:
                rows = connection.execute(
                    """
                    SELECT DISTINCT ON (thread_id)
                        thread_id,
                        checkpoint -> 'channel_values' AS values,
                        checkpoint ->> 'ts' AS ts
                    FROM checkpoints
                    ORDER BY thread_id, checkpoint_id DESC
                    """
                ).fetchall()
        except Exception as exc:  # noqa: BLE001 - the generic listing is the fallback
            _FAST_PATH["error"] = f"{type(exc).__name__}: {exc}"[:300]
            log.warning(
                "queue.fast_path_unavailable",
                extra={"event": "queue.fast_path_unavailable", "error": str(exc)[:200]},
            )
            return None
        _FAST_PATH.pop("error", None)
        newest: dict[str, tuple[str, dict[str, Any]]] = {}
        for thread_id, values, ts in rows:
            if not thread_id:
                continue
            newest[str(thread_id)] = (str(ts or ""), dict(values or {}))
        return newest

    def list_threads(self, limit: int = 50, status: str | None = None) -> list[dict[str, Any]]:
        """Threads the checkpointer knows about, newest first.

        Built from the checkpoint rows themselves rather than from a state read per
        thread. The checkpointer already returns each thread's channel values with
        the row, and against a hosted checkpointer a state read is a network round
        trip: twenty-nine of them in sequence took thirty-five seconds, which is
        not a queue a person can use. One listing, no per-thread reads.

        ``pending_since`` is the time the last checkpoint was written, which for a
        parked thread is the moment the interrupt was recorded.
        """
        limit = max(1, min(int(limit or 50), 200))
        # One query when the checkpointer is Postgres; the generic listing when it
        # is not, or when the fast path cannot read this saver's table.
        newest = self._newest_per_thread_from_postgres(limit) or {}
        if not newest:
            for checkpoint_tuple in self.checkpointer.list(None):
                config = getattr(checkpoint_tuple, "config", None) or {}
                thread_id = (config.get("configurable") or {}).get("thread_id")
                if not thread_id or thread_id in newest:
                    continue
                checkpoint = getattr(checkpoint_tuple, "checkpoint", None) or {}
                values = dict(checkpoint.get("channel_values") or {})
                newest[thread_id] = (str(checkpoint.get("ts") or ""), values)
                if len(newest) >= limit:
                    break

        from . import cases as case_store
        from . import escalations as escalation_store

        case_map = case_store.all_cases()
        escalation_map = escalation_store.all_rows()
        comment_counts: dict[str, int] = {}
        for comment in decision_store().read_comments(limit=1000):
            key = comment.get("thread_id") or ""
            comment_counts[key] = comment_counts.get(key, 0) + 1

        # A thread parked before the gate started writing pending_action into state
        # has it only in the interrupt payload. Those rows would otherwise show an
        # unknown action and a zero amount, so the interrupt is read for just those,
        # pooled, and only for the threads in this page.
        missing_action = [
            thread_id
            for thread_id, (_, values) in newest.items()
            if values.get("status") == "awaiting_approval" and not values.get("pending_action")
        ]
        recovered: dict[str, dict[str, Any]] = {}
        if missing_action:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=8) as pool:
                payloads = list(pool.map(self.pending, missing_action))
            for thread_id, payload in zip(missing_action, payloads, strict=True):
                action = (payload or {}).get("action")
                if isinstance(action, dict):
                    recovered[thread_id] = action

        rows: list[dict[str, Any]] = []
        for thread_id, (updated_at, values) in newest.items():
            if not values:
                continue
            pending = values.get("pending_action") or recovered.get(thread_id) or {}
            approval = values.get("approval") or {}
            tool_calls = list(values.get("tool_calls") or [])
            messages = list(values.get("messages") or [])
            history = []
            for message in messages:
                # Two shapes: LangChain message objects from an in-process
                # checkpointer, and plain dicts from a database that stores the
                # state as JSON. Reading only the first made every row on the live
                # queue say "no message recorded".
                role: str | None = None
                content: Any = ""
                if isinstance(message, HumanMessage):
                    role, content = "customer", message.content
                elif isinstance(message, AIMessage):
                    role, content = "agent", message.content
                elif isinstance(message, dict):
                    # A JSON-stored message comes in two shapes: a plain dict with a
                    # type, or LangChain's serialised form, which keeps the class in
                    # `id` and the fields in `kwargs`.
                    kwargs = message.get("kwargs")
                    inner: dict[str, Any] = kwargs if isinstance(kwargs, dict) else message
                    kind = str(
                        inner.get("type") or message.get("type") or message.get("role") or ""
                    ).lower()
                    if not kind:
                        ident = message.get("id")
                        if isinstance(ident, list) and ident:
                            kind = str(ident[-1]).lower()
                    if kind.startswith("human") or kind in {"user", "customer"}:
                        role = "customer"
                    elif kind.startswith("ai") or kind in {"assistant", "agent"}:
                        role = "agent"
                    raw_content = inner.get("content") or message.get("content") or ""
                    content = raw_content if isinstance(raw_content, str) else str(raw_content)
                if role:
                    history.append({"role": role, "content": content})
            last = history[-1] if history else {"role": "", "content": ""}
            last_customer = next(
                (turn for turn in reversed(history) if turn.get("role") == "customer"), None
            )
            # A database keeps the conversation in a separate blob table, so the
            # message list is not in the row the queue reads. The turn's own ticket
            # and reply are, and they are what a queue row shows anyway.
            ticket_text = str(values.get("ticket") or "")
            reply_text = str(values.get("response") or "")
            if ticket_text and not (last_customer and last_customer.get("content")):
                last_customer = {"role": "customer", "content": ticket_text}
            if reply_text and not (last and last.get("content")):
                last = {"role": "agent", "content": reply_text}
            parked = (values.get("status") == "awaiting_approval") or (
                bool(values.get("pending_action")) and not approval and not values.get("status")
            )
            thread_status = values.get("status") or ("awaiting_approval" if parked else "")
            # The gate stamps this into state, so the queue reads it from the row it
            # already has. A thread parked before that field existed falls back to
            # the checkpoint time, which is when the interrupt was written.
            pending_since = values.get("approval_requested_at") or (updated_at if parked else None)
            age = _age_seconds(pending_since) if parked else None
            case = case_map.get(thread_id) or {}
            priority, priority_source = case_store.effective_priority(case, values.get("urgency"))
            rows.append(
                {
                    "thread_id": thread_id,
                    "status": thread_status,
                    "intent": values.get("intent") or "",
                    "urgency": values.get("urgency"),
                    "turn": values.get("turn"),
                    "order_id": values.get("order_id"),
                    "customer_id": values.get("customer_id"),
                    "updated_at": updated_at,
                    "turns": len(history) // 2 or (1 if history else 0),
                    "last_role": last.get("role") or "",
                    "last_message": str(last.get("content") or "")[:280],
                    "customer_message": str((last_customer or {}).get("content") or "")[:280],
                    "tools_called": [call.get("name") for call in tool_calls],
                    "tool_failures": sum(1 for call in tool_calls if call.get("ok") is False),
                    "tool_retries": sum(1 for call in tool_calls if call.get("retried")),
                    "tool_outcomes": [
                        {
                            "name": call.get("name"),
                            "ok": call.get("ok"),
                            "attempts": call.get("attempts"),
                            "retried": bool(call.get("retried")),
                            "error": call.get("error"),
                        }
                        for call in tool_calls
                    ],
                    "assignee": case.get("assignee"),
                    "priority": priority,
                    "priority_source": priority_source,
                    "comments": comment_counts.get(thread_id, 0),
                    "pending_type": pending.get("type"),
                    "pending_amount": pending.get("amount"),
                    "pending_currency": pending.get("currency"),
                    "pending_order_id": pending.get("order_id"),
                    "pending_since": pending_since if parked else None,
                    "pending_age_seconds": age,
                    "overdue": bool(age is not None and age > approval_sla_minutes() * 60),
                    "approval_decision": approval.get("decision"),
                    "escalated": thread_id in escalation_map,
                }
            )
        if status:
            wanted = {value.strip() for value in str(status).split(",") if value.strip()}
            rows = [row for row in rows if row["status"] in wanted]
        rows.sort(key=lambda row: row["updated_at"], reverse=True)
        return rows[:limit]


_default_agent: SupportAgent | None = None


def get_agent() -> SupportAgent:
    global _default_agent
    if _default_agent is None:
        _default_agent = SupportAgent()
    return _default_agent


def reset_agent(agent: SupportAgent | None = None) -> SupportAgent:
    global _default_agent
    _default_agent = agent or SupportAgent()
    return _default_agent


def queue_source() -> dict[str, Any]:
    """Which path the queue listing uses, and why if it is the slow one."""
    return {
        "queue_source": "postgres-distinct"
        if not _FAST_PATH.get("error")
        else "checkpointer-listing",
        "queue_fast_path_error": _FAST_PATH.get("error"),
    }
