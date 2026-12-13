"""FastAPI service.

    uvicorn support_agent.api:app --reload --port 8000

Endpoints
    GET  /health                       provider, model, tools, checkpointer
    GET  /tools                        the tool registry with JSON schemas
    POST /tickets                      send a customer message, get the turn result
    POST /tickets/{thread_id}/approval approve or reject the staged action
    GET  /tickets/{thread_id}          state, pending action and conversation history

A ticket that needs a money-moving action comes back with
``status: "awaiting_approval"`` and the staged ``pending_action``. Nothing is
executed until ``POST /tickets/{thread_id}/approval`` returns
``decision: "approved"``.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import __version__
from .config import settings_summary
from .service import NoPendingApproval, SupportAgent, get_agent
from .tools import ALL_TOOLS

app = FastAPI(
    title="LangGraph support-triage agent",
    version=__version__,
    description=(
        "A LangGraph agent that triages a support ticket, calls order / refund / "
        "knowledge-base tools, keeps conversation memory per thread, and stops at a "
        "human approval gate before any irreversible action."
    ),
)


class TicketIn(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000, description="The customer's message")
    thread_id: str | None = Field(
        default=None, description="Conversation id. Reuse it to keep memory across turns."
    )
    customer_email: str | None = Field(default=None, description="Optional customer email")


class ApprovalIn(BaseModel):
    decision: Literal["approved", "rejected"]
    approver: str | None = Field(default=None, description="Who approved it (recorded on the action)")
    note: str | None = Field(default=None, description="Reason, shown to the customer if rejected")


def _agent() -> SupportAgent:
    return get_agent()


@app.get("/health")
def health() -> dict[str, Any]:
    agent = _agent()
    return {
        "status": "ok",
        "version": __version__,
        **settings_summary(),
        "tools": [tool.name for tool in ALL_TOOLS],
        "checkpointer": type(agent.checkpointer).__name__,
    }


@app.get("/tools")
def tools() -> list[dict[str, Any]]:
    return [
        {"name": tool.name, "description": (tool.description or "").strip(), "args": tool.args}
        for tool in ALL_TOOLS
    ]


@app.post("/tickets")
def create_ticket(payload: TicketIn) -> dict[str, Any]:
    agent = _agent()
    thread_id = payload.thread_id or agent.new_thread_id()
    result = agent.handle_message(thread_id, payload.message, payload.customer_email)
    return result.as_dict()


@app.post("/tickets/{thread_id}/approval")
def decide(thread_id: str, payload: ApprovalIn) -> dict[str, Any]:
    agent = _agent()
    try:
        result = agent.resume(thread_id, payload.decision, payload.approver, payload.note)
    except NoPendingApproval as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return result.as_dict()


@app.get("/tickets/{thread_id}")
def get_ticket(thread_id: str) -> dict[str, Any]:
    summary = _agent().state_summary(thread_id)
    if not summary.get("found"):
        raise HTTPException(status_code=404, detail=f"thread {thread_id!r} not found")
    return summary
