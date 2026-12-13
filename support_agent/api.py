"""FastAPI service.

    uvicorn support_agent.api:app --port 8000

Endpoints
    GET  /health                       provider, model, tools, checkpointer
    GET  /config                       the demo token the console sends on writes
    GET  /tools                        the tool registry with JSON schemas
    GET  /graph                        the compiled graph: nodes, edges, gate
    GET  /tickets                      threads the checkpointer holds, newest first
    POST /tickets                      send a customer message, get the turn result
    POST /tickets/{thread_id}/approval approve or reject the staged action
    GET  /tickets/{thread_id}          state, pending action and conversation history
    GET  /audit                        every approval decision, newest first
    POST /tickets/{thread_id}/escalate hand a waiting approval to a person

The read routes are open. The two routes that change state require the demo
token in ``X-Demo-Token``: a gate against drive-by and cross-site writes, not
authentication. The approval route is serialised per thread and accepts an
``Idempotency-Key`` so a retry cannot decide the same ticket twice.

A ticket that needs a money-moving action comes back with
``status: "awaiting_approval"`` and the staged ``pending_action``. Nothing is
executed until ``POST /tickets/{thread_id}/approval`` returns
``decision: "approved"``.

Operational behaviour
    * every log line is one JSON object, tagged with a request id that is also
      returned in the ``X-Request-ID`` response header (or reused from the request)
    * the checkpointer is closed on shutdown, so SIGTERM exits cleanly
    * ``/health`` is a dependency-free liveness and readiness probe
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from . import __version__, accounts, audit, escalations
from .config import (
    demo_open_approvals,
    demo_token,
    operators,
    refund_provider_configured,
    settings_summary,
    tool_mode,
)
from .graph import graph_spec
from .logging import REQUEST_ID_HEADER, get_logger, get_request_id, set_request_id
from .memory import checkpointer_info, close_checkpointer
from .persistence import store_info
from .service import NoPendingApproval, SupportAgent, get_agent
from .tools import ALL_TOOLS, TOOL_KIND, TOOL_SOURCE

log = get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    agent = get_agent()
    settings = settings_summary()
    log.info(
        "startup",
        extra={
            "event": "startup",
            "provider": settings["provider"],
            "checkpointer": type(agent.checkpointer).__name__,
        },
    )
    try:
        yield
    finally:
        close_checkpointer(agent.checkpointer)
        log.info("shutdown", extra={"event": "shutdown"})


app = FastAPI(
    title="LangGraph support-triage agent",
    version=__version__,
    lifespan=lifespan,
    description=(
        "A LangGraph agent that triages a support ticket, calls order / refund / "
        "knowledge-base tools, keeps conversation memory per thread, and stops at a "
        "human approval gate before any irreversible action."
    ),
)


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
}


@app.middleware("http")
async def security_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Set the response headers a JSON API should always carry.

    The API returns JSON only, so there is no document to frame, sniff or leak
    a referrer to. Headers are set with setdefault so a route can override.
    """
    response = await call_next(request)
    for key, value in SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)
    return response


@app.middleware("http")
async def request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request_id = set_request_id(request.headers.get(REQUEST_ID_HEADER))
    started = time.perf_counter()
    log.info(
        "http.request",
        extra={"event": "http.request", "method": request.method, "path": request.url.path},
    )
    try:
        response = await call_next(request)
    except Exception:
        log.exception(
            "http.error",
            extra={
                "event": "http.error",
                "method": request.method,
                "path": request.url.path,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            },
        )
        raise
    response.headers[REQUEST_ID_HEADER] = request_id
    log.info(
        "http.response",
        extra={
            "event": "http.response",
            "method": request.method,
            "path": request.url.path,
            "http_status": response.status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        },
    )
    return response


class TicketIn(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000, description="The customer's message")
    thread_id: str | None = Field(
        default=None, description="Conversation id. Reuse it to keep memory across turns."
    )
    customer_email: str | None = Field(default=None, description="Optional customer email")


class EscalateIn(BaseModel):
    reason: str | None = Field(
        default=None, max_length=400, description="Why it is being handed off"
    )
    by: str | None = Field(default=None, max_length=120, description="Who is handing it off")


class ApprovalIn(BaseModel):
    decision: Literal["approved", "rejected"]
    approver: str | None = Field(
        default=None, description="Who approved it (recorded on the action)"
    )
    note: str | None = Field(default=None, description="Reason, shown to the customer if rejected")
    idempotency_key: str | None = Field(
        default=None,
        max_length=200,
        description=(
            "Optional. Repeating a decision with the same key replays the first answer "
            "instead of resuming the graph again."
        ),
    )


def require_demo_token(
    x_demo_token: str | None = Header(default=None, alias="X-Demo-Token"),
) -> None:
    """Gate the routes that change state behind the demo token.

        Deliberately not authentication: the console reads the token from
        ``GET /config`` and the System page prints it, so a visitor can still try the
    demo. It stops a drive-by request and a cross-site one (which cannot read the
        token), and nothing more.
    """
    expected = demo_token()
    if not expected:
        return
    if (x_demo_token or "").strip() != expected:
        raise HTTPException(
            status_code=401,
            detail={
                "code": "demo_token_required",
                "message": (
                    "This route changes state and needs the demo token. Read it from "
                    "GET /config and send it in the X-Demo-Token header."
                ),
            },
        )


def _agent() -> SupportAgent:
    return get_agent()


def _demo_operator_token() -> str | None:
    """The token /config may hand to a visitor, or None on a private deployment."""
    if not demo_open_approvals():
        return None
    for token, entry in operators().items():
        if entry.get("role") in {"approver", "admin"}:
            return token
    return None


def _demo_operator_name() -> str | None:
    """Who the served token belongs to, so the console can show it."""
    token = _demo_operator_token()
    if not token:
        return None
    return operators().get(token, {}).get("name")


OPERATOR_HEADER = "X-Operator-Token"


def require_operator(request: Request, minimum: str = "approver") -> dict[str, str]:
    """Authorise an operator action from the token, and return who it is.

    This is the permission check that sits in front of an approval: the token
    decides the role, and the name in the audit row comes from the token rather
    than from the request body. On the public demo the approver token is served
    by /config so a visitor can try the gate; with
    SUPPORT_AGENT_DEMO_OPEN_APPROVALS=false it is not served and this becomes a
    real private check.
    """
    # A signed-in account wins over a shared token: it names a person.
    bearer = (request.headers.get("Authorization") or "").strip()
    if bearer.lower().startswith("bearer "):
        session = accounts.read_session(bearer[7:].strip())
        if session:
            if not accounts.role_allows(session["role"], minimum):
                raise HTTPException(
                    status_code=403,
                    detail={
                        "code": "insufficient_role",
                        "message": (
                            f"{session['name']} is a {session['role']}; {minimum} or higher is needed here."
                        ),
                    },
                )
            return {"name": session["name"], "role": session["role"], "account": session["sub"]}

    token = (request.headers.get(OPERATOR_HEADER) or "").strip()
    registry = operators()
    if not token and demo_open_approvals():
        # A public demo that hands out its approver token must keep working for
        # a console build that has not learned to send it yet. The demo token is
        # the identity here, and the System page says this deployment is open.
        demo = (request.headers.get("X-Demo-Token") or "").strip()
        if demo and demo == demo_token():
            served = _demo_operator_token()
            if served:
                token = served
    if not token or token not in registry:
        raise HTTPException(
            status_code=401,
            detail={
                "code": "operator_required",
                "message": (
                    "Approving needs an operator token in the X-Operator-Token header. "
                    "This deployment is a public demo, so GET /config serves one; a private "
                    "deployment sets SUPPORT_AGENT_OPERATORS and keeps it out of /config."
                ),
            },
        )
    entry = registry[token]
    allowed = {"viewer": 0, "approver": 1, "admin": 2}
    if allowed.get(entry.get("role", "viewer"), 0) < allowed.get(minimum, 1):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "insufficient_role",
                "message": f"This token is a {entry.get('role')}; {minimum} or higher is needed here.",
            },
        )
    return {"name": entry.get("name", "operator"), "role": entry.get("role", "viewer")}


class SessionIn(BaseModel):
    email: str
    password: str


@app.post("/auth/login")
def auth_login(payload: SessionIn) -> dict[str, Any]:
    """Exchange an account's password for a signed session token.

    Sessions are HMAC-signed and stateless, so they survive a restart and need
    no session table. Removing the account invalidates every session it issued,
    because the account is re-checked on each read.
    """
    if not accounts.accounts_enabled():
        raise HTTPException(
            status_code=503,
            detail={
                "code": "accounts_disabled",
                "message": (
                    "No accounts are configured on this deployment. Set SUPPORT_AGENT_ACCOUNTS "
                    "to enable sign-in; approvals fall back to the shared operator token."
                ),
            },
        )
    token = accounts.login(payload.email, payload.password)
    if not token:
        # One message for both wrong email and wrong password.
        raise HTTPException(
            status_code=401,
            detail={"code": "invalid_credentials", "message": "Email or password is not correct."},
        )
    session = accounts.read_session(token) or {}
    return {
        "token": token,
        "name": session.get("name"),
        "role": session.get("role"),
        "expires_in": accounts.SESSION_TTL_SECONDS,
    }


@app.get("/auth/me")
def auth_me(request: Request) -> dict[str, Any]:
    bearer = (request.headers.get("Authorization") or "").strip()
    if not bearer.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail={"code": "session_required"})
    session = accounts.read_session(bearer[7:].strip())
    if not session:
        raise HTTPException(status_code=401, detail={"code": "session_invalid"})
    return {
        "email": session["sub"],
        "name": session["name"],
        "role": session["role"],
        "exp": session["exp"],
    }


@app.get("/health")
def health() -> dict[str, Any]:
    agent = _agent()
    return {
        "status": "ok",
        "version": __version__,
        **settings_summary(),
        **checkpointer_info(agent.checkpointer),
        **store_info(),
        "tools": [tool.name for tool in ALL_TOOLS],
        "tools_kind": tool_mode(),
        "tool_mode": tool_mode(),
        "refund_provider_configured": refund_provider_configured(),
    }


@app.get("/tools")
def tools() -> list[dict[str, Any]]:
    return [
        {
            "name": tool.name,
            "description": (tool.description or "").strip(),
            "args": tool.args,
            "kind": TOOL_KIND.get(tool.name, "simulated"),
            "source": TOOL_SOURCE.get(tool.name, "local fixture"),
        }
        for tool in ALL_TOOLS
    ]


@app.get("/config")
def config() -> dict[str, Any]:
    """What the console needs to talk to this deployment.

    The demo token is public on purpose: the console sends it on the mutating
    routes and the System page prints it so a visitor can try the demo.
    """
    token = demo_token()
    return {
        "demo_token": token,
        "demo_token_required": bool(token),
        "operator_header": OPERATOR_HEADER,
        "operator_token": _demo_operator_token(),
        "operator_name": _demo_operator_name(),
        "operator_roles": sorted({entry.get("role", "viewer") for entry in operators().values()}),
        "demo_open_approvals": demo_open_approvals(),
        "accounts_enabled": accounts.accounts_enabled(),
        "mutating_routes": [
            "POST /tickets",
            "POST /tickets/{thread_id}/approval",
            "POST /tickets/{thread_id}/escalate",
        ],
        "note": (
            "Demo gate, not authentication: it refuses a request that does not carry "
            "the token, which stops drive-by and cross-site writes. It does not stop "
            "someone who reads this page."
        ),
    }


@app.get("/tickets")
def list_tickets(
    limit: int = Query(default=50, ge=1, le=200, description="Maximum threads to return"),
    status: str | None = Query(
        default=None,
        description="Comma-separated status filter, e.g. awaiting_approval,resolved",
    ),
) -> dict[str, Any]:
    """The ticket queue: one row per thread the checkpointer holds."""
    rows = _agent().list_threads(limit=limit, status=status)
    return {"count": len(rows), "tickets": rows, "limit": limit, "status": status}


@app.get("/graph")
def graph() -> dict[str, Any]:
    """The compiled graph's nodes and edges, with the labels the console shows."""
    return graph_spec()


@app.post("/tickets", dependencies=[Depends(require_demo_token)])
def create_ticket(payload: TicketIn) -> dict[str, Any]:
    agent = _agent()
    thread_id = payload.thread_id or agent.new_thread_id()
    result = agent.handle_message(thread_id, payload.message, payload.customer_email)
    return result.as_dict()


@app.post("/tickets/{thread_id}/approval", dependencies=[Depends(require_demo_token)])
def decide(
    thread_id: str,
    payload: ApprovalIn,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    operator = require_operator(request, "approver")
    agent = _agent()
    key = (payload.idempotency_key or idempotency_key or "").strip() or None
    pending = (agent.pending(thread_id) or {}).get("action") or {}
    base = {
        "thread_id": thread_id,
        "decision": payload.decision,
        "approver": payload.approver or operator["name"],
        "operator": operator["name"],
        "operator_role": operator["role"],
        "note": payload.note or "",
        "amount": pending.get("amount"),
        "currency": pending.get("currency"),
        "order_id": pending.get("order_id"),
        "action": pending.get("type"),
        "simulated": pending.get("simulated"),
        "idempotency_key": key or "",
        "request_id": get_request_id(),
    }
    try:
        result = agent.resume(
            thread_id, payload.decision, payload.approver, payload.note, idempotency_key=key
        )
    except NoPendingApproval as exc:
        audit.record({**base, "event": "approval_refused", "outcome": "refused", "refund_id": None})
        raise HTTPException(
            status_code=409,
            detail={
                "code": "no_pending_approval",
                "message": str(exc),
                "thread_id": thread_id,
                "hint": (
                    "Another decision already resolved this thread. Read GET "
                    "/tickets/{thread_id} to see how it ended."
                ),
            },
        ) from exc
    action_result = result.action_result or {}
    refund = action_result.get("refund") or action_result.get("cancellation") or {}
    audit.record(
        {
            **base,
            "event": "approval_decision",
            "outcome": result.status,
            "refund_id": refund.get("refund_id"),
            "executed": bool(action_result),
        }
    )
    return result.as_dict()


@app.post("/tickets/{thread_id}/escalate", dependencies=[Depends(require_demo_token)])
def escalate(
    thread_id: str,
    payload: EscalateIn,
    request: Request,
) -> dict[str, Any]:
    """Hand a waiting approval to a person, without touching the parked graph."""
    operator = require_operator(request, "approver")
    agent = _agent()
    summary = agent.state_summary(thread_id)
    if not summary.get("found"):
        raise HTTPException(status_code=404, detail=f"thread {thread_id!r} not found")
    pending = summary.get("pending_action")
    if not pending:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "no_pending_approval",
                "message": f"thread {thread_id!r} has no approval waiting to escalate",
                "thread_id": thread_id,
            },
        )
    row = escalations.record(
        thread_id, payload.reason or "approval_sla_exceeded", payload.by or operator["name"]
    )
    audit.record(
        {
            "event": "approval_escalated",
            "thread_id": thread_id,
            "approver": row["by"],
            "note": row["reason"],
            "amount": pending.get("amount"),
            "currency": pending.get("currency"),
            "order_id": pending.get("order_id"),
            "action": pending.get("type"),
            "simulated": pending.get("simulated"),
            "request_id": get_request_id(),
            "outcome": "escalated",
            "waited_seconds": summary.get("pending_age_seconds"),
        }
    )
    return {"escalation": row, "pending_age_seconds": summary.get("pending_age_seconds")}


@app.get("/audit")
def read_audit(
    limit: int = Query(default=100, ge=1, le=500),
    thread_id: str | None = Query(default=None, description="Only rows for this thread"),
) -> dict[str, Any]:
    """Every decision this service has accepted, newest first."""
    rows = audit.read(limit=limit, thread_id=thread_id)
    return {"count": len(rows), "rows": rows, "path": "audit.jsonl on the service disk"}


@app.get("/tickets/{thread_id}")
def get_ticket(thread_id: str) -> dict[str, Any]:
    summary = _agent().state_summary(thread_id)
    if not summary.get("found"):
        raise HTTPException(status_code=404, detail=f"thread {thread_id!r} not found")
    return summary
