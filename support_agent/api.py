"""FastAPI service.

    uvicorn support_agent.api:app --port 8000

Endpoints
    GET  /health                       provider, model, tools, checkpointer
    GET  /config                       the demo token the console sends on writes
    GET  /admin/accounts               who can sign in (admin only)
    POST /admin/accounts               create an account (admin only)
    PATCH /admin/accounts/{email}      change a name, a role or disabled (admin only)
    POST /admin/accounts/{email}/password  set a password (admin only)
    DELETE /admin/accounts/{email}     remove an account (admin only)
    GET  /tools                        the tool registry with JSON schemas
    GET  /graph                        the compiled graph: nodes, edges, gate
    GET  /tickets                      the inbox: threads with filters, search and facets
    POST /tickets                      send a customer message, get the turn result
    POST /tickets/{thread_id}/approval approve or reject the staged action
    GET  /tickets/{thread_id}          state, pending action, case owner and comments
    PATCH /tickets/{thread_id}/case    assign a case or set its priority
    GET  /tickets/{thread_id}/comments the human comments on a case
    POST /tickets/{thread_id}/comments add one
    GET  /tickets/{thread_id}/history  the checkpointer's state history for a thread
    GET  /queue/approvals              what is waiting on a human, oldest first
    GET  /metrics                      operational numbers, each counted from a record
    GET  /audit                        every approval decision, newest first
    POST /tickets/{thread_id}/escalate hand a waiting approval to a person

The read routes are open. The routes that change state require the demo token
in ``X-Demo-Token``: a gate against drive-by and cross-site writes, not
authentication. Assigning, commenting, escalating and deciding additionally
require an operator role in ``X-Operator-Token`` or a signed-in session, so a
viewer can read a case and cannot change it. The approval route is serialised per thread and accepts an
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
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import __version__, accounts, audit, cases, escalations, ratelimit
from .config import (
    approval_sla_minutes,
    demo_open_approvals,
    demo_token,
    now,
    operators,
    rate_limit_enabled,
    rate_limit_reads_per_minute,
    rate_limit_writes_per_minute,
    refund_provider_configured,
    settings_summary,
    tool_mode,
)
from .graph import graph_spec
from .logging import REQUEST_ID_HEADER, get_logger, get_request_id, set_request_id
from .memory import checkpointer_info, close_checkpointer
from .persistence import decision_store, store_info
from .service import (
    NoPendingApproval,
    SupportAgent,
    _age_seconds,
    get_agent,
    queue_source,
)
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


# Paths that are never counted: a liveness probe that gets throttled makes the
# service look dead, which is the opposite of what a limiter is for.
RATE_LIMIT_EXEMPT = frozenset({"/health"})


def _client_identity(request: Request) -> str | None:
    """A signed-in operator, if this request carries one."""
    bearer = (request.headers.get("Authorization") or "").strip()
    if bearer.lower().startswith("bearer "):
        session = accounts.read_session(bearer[7:].strip())
        if session:
            return str(session["sub"])
    return None


@app.middleware("http")
async def rate_limit(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Refuse a client that has spent its budget, and say how long to wait.

    Two budgets: reading is cheap and gets a generous window, changing state is
    the expensive one. An exempt path is a probe, not a client.
    """
    if not rate_limit_enabled() or request.url.path in RATE_LIMIT_EXEMPT:
        return await call_next(request)

    forwarded = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    ip = forwarded or (request.client.host if request.client else None)
    key = ratelimit.client_key(ip, _client_identity(request))
    kind = ratelimit.kind_for(request.method)
    limit = (
        rate_limit_writes_per_minute() if kind == "write" else rate_limit_reads_per_minute()
    )
    try:
        ratelimit.check(key, kind=kind, limit=limit)
    except ratelimit.RateLimited as exc:
        retry_after = int(exc.retry_after) + 1
        log.warning(
            "http.rate_limited",
            extra={
                "event": "http.rate_limited",
                "method": request.method,
                "path": request.url.path,
                "kind": kind,
                "limit": exc.limit,
                "retry_after_seconds": retry_after,
            },
        )
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(retry_after)},
            content={
                "detail": {
                    "code": "rate_limited",
                    "message": (
                        f"Too many {kind} requests: this deployment allows {exc.limit} per "
                        f"minute per client. Wait {retry_after} seconds and retry."
                    ),
                    "limit": exc.limit,
                    "kind": kind,
                    "retry_after_seconds": retry_after,
                }
            },
        )
    return await call_next(request)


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


class CaseIn(BaseModel):
    assignee: str | None = Field(
        default=None,
        max_length=120,
        description="Who owns the case. An empty string puts it back in the unassigned pool.",
    )
    priority: str | None = Field(
        default=None, description="low | normal | high | urgent. Empty leaves it unset."
    )


class CommentIn(BaseModel):
    body: str = Field(..., min_length=1, max_length=cases.MAX_COMMENT_CHARS)
    kind: Literal["comment", "decision_reason"] = Field(
        default="comment",
        description="A plain comment, or the reason recorded with a decision.",
    )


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

# The role ladder, lowest first. A reviewer triages and talks, an approver
# decides, an admin does both and can change the deployment's accounts. Keeping
# this in one place means the API, the accounts module and /config cannot
# disagree about what a role means.
ROLE_LADDER = {"viewer": 0, "reviewer": 1, "approver": 2, "admin": 3}


def require_operator(request: Request, minimum: str = "reviewer") -> dict[str, str]:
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
    allowed = ROLE_LADDER
    if allowed.get(entry.get("role", "viewer"), 0) < allowed.get(minimum, 1):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "insufficient_role",
                "message": f"This token is a {entry.get('role')}; {minimum} or higher is needed here.",
            },
        )
    return {"name": entry.get("name", "operator"), "role": entry.get("role", "viewer")}


class AccountIn(BaseModel):
    email: str = Field(..., max_length=200)
    name: str = Field(default="", max_length=120)
    role: Literal["viewer", "reviewer", "approver", "admin"] = "viewer"
    password: str = Field(..., min_length=accounts.MIN_PASSWORD_CHARS, max_length=400)


class AccountPatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    role: Literal["viewer", "reviewer", "approver", "admin"] | None = None
    disabled: bool | None = None


class PasswordIn(BaseModel):
    password: str = Field(..., min_length=accounts.MIN_PASSWORD_CHARS, max_length=400)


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


def _account_error(exc: accounts.AccountError) -> HTTPException:
    return HTTPException(
        status_code=exc.status, detail={"code": exc.code, "message": str(exc)}
    )


@app.get("/admin/accounts")
def list_accounts_route(request: Request) -> dict[str, Any]:
    """Who can sign in here. Admin only, and never a hash or a password."""
    operator = require_operator(request, "admin")
    rows = accounts.list_public_accounts()
    return {
        "count": len(rows),
        "accounts": rows,
        "operator": operator["name"],
        "note": (
            "Accounts declared in SUPPORT_AGENT_ACCOUNTS are managed in the environment; "
            "accounts created here are stored with the decisions and survive a redeploy."
        ),
    }


@app.post("/admin/accounts", dependencies=[Depends(require_demo_token)])
def create_account_route(payload: AccountIn, request: Request) -> dict[str, Any]:
    operator = require_operator(request, "admin")
    try:
        row = accounts.create_account(
            payload.email, payload.name, payload.role, payload.password, operator["name"]
        )
    except accounts.AccountError as exc:
        raise _account_error(exc) from exc
    return {
        "account": {
            "email": row.get("email"),
            "name": row.get("name"),
            "role": row.get("role"),
            "disabled": bool(row.get("disabled")),
        },
        "operator": operator["name"],
    }


@app.patch("/admin/accounts/{email}", dependencies=[Depends(require_demo_token)])
def update_account_route(email: str, payload: AccountPatch, request: Request) -> dict[str, Any]:
    operator = require_operator(request, "admin")
    try:
        row = accounts.update_account(
            email,
            name=payload.name,
            role=payload.role,
            disabled=payload.disabled,
            by=operator["name"],
        )
    except accounts.AccountError as exc:
        raise _account_error(exc) from exc
    return {
        "account": {
            "email": row.get("email"),
            "name": row.get("name"),
            "role": row.get("role"),
            "disabled": bool(row.get("disabled")),
        },
        "operator": operator["name"],
    }


@app.post("/admin/accounts/{email}/password", dependencies=[Depends(require_demo_token)])
def set_password_route(email: str, payload: PasswordIn, request: Request) -> dict[str, Any]:
    operator = require_operator(request, "admin")
    try:
        accounts.set_password(email, payload.password, operator["name"])
    except accounts.AccountError as exc:
        raise _account_error(exc) from exc
    return {"email": email.lower(), "password_set": True, "operator": operator["name"]}


@app.delete("/admin/accounts/{email}", dependencies=[Depends(require_demo_token)])
def delete_account_route(email: str, request: Request) -> dict[str, Any]:
    operator = require_operator(request, "admin")
    try:
        accounts.delete_account(email, operator["name"])
    except accounts.AccountError as exc:
        raise _account_error(exc) from exc
    return {"email": email.lower(), "deleted": True, "operator": operator["name"]}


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
        **queue_source(),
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
        "rate_limit": {
            "enabled": rate_limit_enabled(),
            "reads_per_minute": rate_limit_reads_per_minute(),
            "writes_per_minute": rate_limit_writes_per_minute(),
            "scope": (
                "in process, per client address or signed-in operator; resets on restart, "
                "and a second worker would keep its own counters"
            ),
        },
        "mutating_routes": [
            "POST /tickets",
            "POST /tickets/{thread_id}/approval",
            "POST /tickets/{thread_id}/escalate",
            "PATCH /tickets/{thread_id}/case",
            "POST /tickets/{thread_id}/comments",
            "POST /admin/accounts",
            "PATCH /admin/accounts/{email}",
            "POST /admin/accounts/{email}/password",
            "DELETE /admin/accounts/{email}",
        ],
        "note": (
            "Demo gate, not authentication: it refuses a request that does not carry "
            "the token, which stops drive-by and cross-site writes. It does not stop "
            "someone who reads this page."
        ),
    }


def _split(value: str | None) -> set[str]:
    return {part.strip().lower() for part in str(value or "").split(",") if part.strip()}


def _counts(values: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return out


def _facets(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts over the whole queue, not the filtered page.

    The console shows a filter bar with real numbers beside each option. Those
    numbers have to come from the unfiltered set, or choosing a filter would
    zero the others and make the bar lie about what exists.
    """
    return {
        "total": len(rows),
        "by_status": _counts([str(row.get("status") or "unknown") for row in rows]),
        "by_priority": _counts([str(row.get("priority") or "normal") for row in rows]),
        "by_assignee": _counts([str(row.get("assignee") or "unassigned") for row in rows]),
        "by_intent": _counts([str(row.get("intent") or "unknown") for row in rows]),
        "awaiting": sum(1 for row in rows if row.get("status") == "awaiting_approval"),
        "overdue": sum(1 for row in rows if row.get("overdue")),
        "unassigned": sum(1 for row in rows if not row.get("assignee")),
        "tool_failures": sum(int(row.get("tool_failures") or 0) for row in rows),
    }


def _filter_rows(
    rows: list[dict[str, Any]],
    *,
    priority: str | None,
    assignee: str | None,
    q: str | None,
    sort: str,
) -> list[dict[str, Any]]:
    wanted_priority = _split(priority)
    wanted_assignee = _split(assignee)
    needle = (q or "").strip().lower()
    out: list[dict[str, Any]] = []
    for row in rows:
        if wanted_priority and str(row.get("priority") or "").lower() not in wanted_priority:
            continue
        if wanted_assignee:
            owner = str(row.get("assignee") or "unassigned").lower()
            if owner not in wanted_assignee:
                continue
        if needle:
            haystack = " ".join(
                str(row.get(key) or "")
                for key in (
                    "thread_id",
                    "order_id",
                    "customer_id",
                    "customer_message",
                    "last_message",
                    "assignee",
                    "intent",
                    "status",
                )
            ).lower()
            if needle not in haystack:
                continue
        out.append(row)

    if sort == "priority":
        # Stable two-pass: newest first, then highest priority on top.
        out.sort(key=lambda row: str(row.get("updated_at") or ""), reverse=True)
        out.sort(
            key=lambda row: cases.PRIORITY_RANK.get(str(row.get("priority") or "normal"), 1),
            reverse=True,
        )
    elif sort == "age":
        out.sort(
            key=lambda row: (
                row.get("pending_age_seconds") is None,
                -(row.get("pending_age_seconds") or 0),
            )
        )
    else:
        out.sort(key=lambda row: str(row.get("updated_at") or ""), reverse=True)
    return out


@app.get("/tickets")
def list_tickets(
    limit: int = Query(default=50, ge=1, le=200, description="Maximum threads to return"),
    status: str | None = Query(
        default=None,
        description="Comma-separated status filter, e.g. awaiting_approval,resolved",
    ),
    priority: str | None = Query(
        default=None, description="Comma-separated priority filter, e.g. high,urgent"
    ),
    assignee: str | None = Query(
        default=None,
        description="Comma-separated assignee filter. 'unassigned' matches a case with no owner.",
    ),
    q: str | None = Query(
        default=None, max_length=200, description="Substring search over the case fields"
    ),
    sort: Literal["updated", "priority", "age"] = Query(
        default="updated", description="updated (newest first), priority (highest first), age"
    ),
) -> dict[str, Any]:
    """The inbox: one row per thread, with filters, search and facet counts.

    Filtering happens here rather than in the checkpointer so the facets can be
    counted over every thread while the page itself is narrowed.
    """
    rows = _agent().list_threads(limit=200, status=status)
    facets = _facets(rows)
    filtered = _filter_rows(rows, priority=priority, assignee=assignee, q=q, sort=sort)
    page = filtered[:limit]
    return {
        "count": len(page),
        "matched": len(filtered),
        "tickets": page,
        "limit": limit,
        "status": status,
        "priority": priority,
        "assignee": assignee,
        "q": q,
        "sort": sort,
        "facets": facets,
    }


@app.get("/queue/approvals")
def approval_queue(
    limit: int = Query(default=50, ge=1, le=200),
    overdue_only: bool = Query(default=False, description="Only approvals past the SLA"),
) -> dict[str, Any]:
    """Everything waiting on a human, oldest first.

    A separate route from the inbox because it answers a different question:
    the inbox is what exists, this is what is blocking. Sorted by how long it
    has waited, so the queue cannot hide a decision behind newer tickets.
    """
    rows = [
        row for row in _agent().list_threads(limit=200) if row.get("status") == "awaiting_approval"
    ]
    rows.sort(key=lambda row: -(row.get("pending_age_seconds") or 0))
    overdue = sum(1 for row in rows if row.get("overdue"))
    if overdue_only:
        rows = [row for row in rows if row.get("overdue")]
    return {
        "count": len(rows[:limit]),
        "waiting": len(rows),
        "overdue": overdue,
        "sla_minutes": approval_sla_minutes(),
        "approvals": rows[:limit],
    }


@app.get("/metrics")
def metrics(limit: int = Query(default=200, ge=1, le=200)) -> dict[str, Any]:
    """Operational numbers, each one counted from a record this service wrote.

    Nothing here is estimated: thread counts come from the checkpointer, decision
    counts from the audit log, tool outcomes from the calls the graph recorded.
    The window is stated in the payload so a number is never read as "all time".
    """
    rows = _agent().list_threads(limit=limit)
    decisions = audit.read(limit=1000)
    decided = [row for row in decisions if row.get("event") == "approval_decision"]
    refused = [row for row in decisions if row.get("event") == "approval_refused"]
    escalated = [row for row in decisions if row.get("event") == "approval_escalated"]
    waits = sorted(
        int(row["waited_seconds"])
        for row in decided
        if isinstance(row.get("waited_seconds"), (int, float))
    )

    by_operator: dict[str, dict[str, Any]] = {}
    for row in decided:
        name = str(row.get("operator") or row.get("approver") or "unknown")
        entry = by_operator.setdefault(
            name, {"operator": name, "decisions": 0, "approved": 0, "rejected": 0}
        )
        entry["decisions"] += 1
        if row.get("outcome") == "resolved" and row.get("decision") == "approved":
            entry["approved"] += 1
        elif row.get("decision") == "rejected":
            entry["rejected"] += 1

    tools: dict[str, dict[str, Any]] = {}
    for row in rows:
        for outcome in row.get("tool_outcomes") or []:
            name = str(outcome.get("name") or "unknown")
            entry = tools.setdefault(name, {"name": name, "calls": 0, "failures": 0, "retried": 0})
            entry["calls"] += 1
            if outcome.get("ok") is False:
                entry["failures"] += 1
            if outcome.get("retried"):
                entry["retried"] += 1

    # Team-level view: the same records cut by who owns the case. Read-only over
    # records that already exist, which is why it cannot disturb the gate.
    by_assignee: dict[str, dict[str, Any]] = {}
    for row in rows:
        owner = str(row.get("assignee") or "unassigned")
        entry = by_assignee.setdefault(
            owner,
            {
                "assignee": owner,
                "cases": 0,
                "awaiting_approval": 0,
                "resolved": 0,
                "overdue": 0,
                "tool_failures": 0,
            },
        )
        entry["cases"] += 1
        if row.get("status") == "awaiting_approval":
            entry["awaiting_approval"] += 1
        if row.get("status") == "resolved":
            entry["resolved"] += 1
        if row.get("overdue"):
            entry["overdue"] += 1
        entry["tool_failures"] += int(row.get("tool_failures") or 0)

    waiting = [row for row in rows if row.get("status") == "awaiting_approval"]
    return {
        "generated_at": now().isoformat(timespec="seconds"),
        "threads": {
            "total": len(rows),
            "by_status": _counts([str(row.get("status") or "unknown") for row in rows]),
            "by_priority": _counts([str(row.get("priority") or "normal") for row in rows]),
            "unassigned": sum(1 for row in rows if not row.get("assignee")),
            "overdue": sum(1 for row in rows if row.get("overdue")),
            "with_tool_failures": sum(1 for row in rows if row.get("tool_failures")),
        },
        "approvals": {
            "waiting": len(waiting),
            "overdue": sum(1 for row in waiting if row.get("overdue")),
            "sla_minutes": approval_sla_minutes(),
            "decided": len(decided),
            "refused": len(refused),
            "escalated": len(escalated),
            "median_wait_seconds": waits[len(waits) // 2] if waits else None,
            "slowest_wait_seconds": waits[-1] if waits else None,
        },
        "by_assignee": sorted(
            by_assignee.values(),
            key=lambda entry: (entry["cases"], entry["assignee"]),
            reverse=True,
        ),
        "decisions_by_operator": sorted(
            by_operator.values(), key=lambda entry: entry["decisions"], reverse=True
        ),
        "tools": {
            "calls": sum(entry["calls"] for entry in tools.values()),
            "failures": sum(entry["failures"] for entry in tools.values()),
            "retried": sum(entry["retried"] for entry in tools.values()),
            "by_tool": sorted(tools.values(), key=lambda entry: entry["calls"], reverse=True),
        },
        "comments": len(decision_store().read_comments(limit=1000)),
        "window": (
            f"threads: newest {limit} in the checkpointer; decisions: newest 1000 audit rows"
        ),
    }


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
    pending_payload = agent.pending(thread_id) or {}
    pending = pending_payload.get("action") or {}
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
        "waited_seconds": _age_seconds(pending_payload.get("requested_at")),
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
    if (payload.note or "").strip():
        # The reason a human gave belongs on the case, next to the decision that
        # it justified, not only inside the audit row.
        cases.add_comment(
            thread_id,
            payload.note or "",
            author=operator["name"],
            role=operator["role"],
            kind="decision_reason",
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


@app.patch("/tickets/{thread_id}/case", dependencies=[Depends(require_demo_token)])
def update_case(thread_id: str, payload: CaseIn, request: Request) -> dict[str, Any]:
    """Assign a case or set its priority. Reviewers and above only."""
    operator = require_operator(request, "reviewer")
    summary = _agent().state_summary(thread_id)
    if not summary.get("found"):
        raise HTTPException(status_code=404, detail=f"thread {thread_id!r} not found")
    try:
        row = cases.assign(
            thread_id,
            assignee=payload.assignee,
            priority=payload.priority,
            by=operator["name"],
            role=operator["role"],
        )
    except cases.BadCaseField as exc:
        raise HTTPException(
            status_code=422, detail={"code": "bad_case_field", "message": str(exc)}
        ) from exc
    priority, source = cases.effective_priority(row, summary.get("urgency"))
    return {
        "case": {**row, "priority": priority, "priority_source": source},
        "operator": operator["name"],
        "operator_role": operator["role"],
    }


@app.get("/tickets/{thread_id}/comments")
def list_comments(
    thread_id: str, limit: int = Query(default=100, ge=1, le=500)
) -> dict[str, Any]:
    """The human side of a case, newest first."""
    rows = cases.comments(thread_id, limit=limit)
    return {"count": len(rows), "comments": rows, "thread_id": thread_id}


@app.post("/tickets/{thread_id}/comments", dependencies=[Depends(require_demo_token)])
def add_comment(thread_id: str, payload: CommentIn, request: Request) -> dict[str, Any]:
    operator = require_operator(request, "reviewer")
    if not _agent().state_summary(thread_id).get("found"):
        raise HTTPException(status_code=404, detail=f"thread {thread_id!r} not found")
    try:
        row = cases.add_comment(
            thread_id,
            payload.body,
            author=operator["name"],
            role=operator["role"],
            kind=payload.kind,
        )
    except cases.BadCaseField as exc:
        raise HTTPException(
            status_code=422, detail={"code": "bad_case_field", "message": str(exc)}
        ) from exc
    return {"comment": row, "operator": operator["name"], "operator_role": operator["role"]}


@app.get("/tickets/{thread_id}/history")
def ticket_history(
    thread_id: str, limit: int = Query(default=100, ge=1, le=500)
) -> dict[str, Any]:
    """The workflow history: every checkpoint the graph wrote, newest first.

    Read straight from the checkpointer, so it is the same record the resume
    depends on rather than a parallel story. Read-only, which is why it is open
    on a thread that is parked at the gate.
    """
    agent = _agent()
    if not agent.state_summary(thread_id).get("found"):
        raise HTTPException(status_code=404, detail=f"thread {thread_id!r} not found")
    steps = agent.workflow_history(thread_id, limit=limit)
    return {
        "thread_id": thread_id,
        "count": len(steps),
        "steps": steps,
        "source": "the checkpointer's state history for this thread",
    }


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
    """One thread: the graph state, who owns it, what people said and what it did.

    Everything the ticket page needs, in one request, and the four reads inside it
    run concurrently. Sequential, they were 150 to 250 milliseconds each on a free
    instance, which is most of the time a person waited for the page.
    """
    from concurrent.futures import ThreadPoolExecutor

    agent = _agent()
    with ThreadPoolExecutor(max_workers=4) as pool:
        state = pool.submit(agent.state_summary, thread_id)
        history = pool.submit(agent.workflow_history, thread_id, 100)
        decisions = pool.submit(audit.read, 20, thread_id)
        comments = pool.submit(cases.comments, thread_id, 200)
        case = pool.submit(cases.for_thread, thread_id)
        summary = state.result()
        if not summary.get("found"):
            raise HTTPException(status_code=404, detail=f"thread {thread_id!r} not found")
        case_row = case.result()
        priority, source = cases.effective_priority(case_row, summary.get("urgency"))
        summary["case"] = {**case_row, "priority": priority, "priority_source": source}
        summary["comments"] = comments.result()
        summary["workflow_history"] = history.result()
        summary["audit"] = decisions.result()
    return summary
