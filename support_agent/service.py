"""Turn handling on top of the compiled graph.

``SupportAgent`` is what the API and the CLI both call: it owns the checkpointer,
maps a thread id to a LangGraph config, starts turns, resumes an approval, and
returns a flat ``TurnResult`` instead of raw graph state.
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from .graph import build_graph
from .logging import ensure_request_id, get_logger
from .memory import build_checkpointer

CITATION_RE = re.compile(r"\bKB-[A-Z]+-\d+\b")

log = get_logger()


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

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class SupportAgent:
    def __init__(
        self, checkpointer: BaseCheckpointSaver[Any] | None = None, graph: Any | None = None
    ) -> None:
        self.checkpointer = checkpointer if checkpointer is not None else build_checkpointer()
        self.graph = graph if graph is not None else build_graph(self.checkpointer)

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
    ) -> TurnResult:
        """Send a human decision to a thread parked at the approval gate."""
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
            },
        )
        values = self.graph.invoke(
            Command(resume={"decision": decision, "approver": approver, "note": note}),
            self._config(thread_id),
        )
        result = self._to_result(dict(values), thread_id)
        self._log_turn("turn.resolved", result, started)
        return result

    def pending(self, thread_id: str) -> dict[str, Any] | None:
        snapshot = self.graph.get_state(self._config(thread_id))
        interrupts = list((snapshot.values or {}).get("__interrupt__") or [])
        if not interrupts:
            # the interrupt lives on the snapshot itself in some versions
            interrupts = list(getattr(snapshot, "interrupts", ()) or ())
        if not interrupts:
            return None
        payload = getattr(interrupts[0], "value", interrupts[0])
        return payload if isinstance(payload, dict) else {"value": payload}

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
        values = self._snapshot(thread_id)
        if not values:
            return {"thread_id": thread_id, "found": False}
        return {
            "thread_id": thread_id,
            "found": True,
            "turn": values.get("turn"),
            "status": values.get("status")
            or ("awaiting_approval" if self.pending(thread_id) else ""),
            "intent": values.get("intent"),
            "order_id": values.get("order_id"),
            "customer_id": values.get("customer_id"),
            "pending_action": (self.pending(thread_id) or {}).get("action"),
            "approval": values.get("approval"),
            "escalation": values.get("escalation"),
            "history": self.history(thread_id),
        }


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
