# API inventory

Base URL: https://langgraph-support-agent.onrender.com (the console calls it through
`/api` on its own origin, rewritten by `frontend/vercel.json`). All responses are
JSON. Every endpoint below was exercised against the production deployment.

| Feature | Endpoint | Backend implementation | Frontend integration | Validation | Loading / empty / error | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Liveness and provider | `GET /health` | `support_agent/api.py::health` | `api.health()`, polled every 45s, shown in the topbar and System page | n/a | Skeleton while first load; error banner if the API is unreachable | PASS |
| Graph shape | `GET /graph` | `support_agent/graph.py::graph_spec`, read from the compiled graph | `api.graph()`, Workflow page and the ticket inspector | n/a | Empty state if the description fails to load | PASS |
| Tool registry | `GET /tools` | `support_agent/api.py::tools` | `api.tools()`, System page | n/a | Skeleton, error state with retry | PASS |
| Ticket queue | `GET /tickets?limit&status` | `support_agent/service.py::list_threads` | `api.listTickets()`, polled every 25s while the tab is visible | `limit` 1..200 (422 outside), `status` comma list | Skeleton, empty state ("No tickets on this deployment"), error state with retry, "no matches" for a filter | PASS |
| Send a message | `POST /tickets` | `support_agent/api.py::create_ticket` -> `SupportAgent.handle_message` | Composer sheet, and "Continue this thread" on the ticket page | Pydantic: message 1..4000 chars, optional thread id and email; 422 on violation | Button shows a running state, error banner with the API's message, 60s client timeout | PASS |
| Read a thread | `GET /tickets/{thread_id}` | `support_agent/service.py::state_summary` | `api.ticket()`, ticket page | 404 when the thread is unknown, rendered as a dedicated empty state | Skeleton, 404 state, error state with retry | PASS |
| Decide | `POST /tickets/{thread_id}/approval` | `support_agent/api.py::decide` -> `SupportAgent.resume` | Approve / Reject in the gate panel | `decision` must be `approved` or `rejected` (422); 409 when nothing is pending | Buttons disable while in flight, error banner, toast on success, panel disappears on resolution | PASS |
| Hand a stuck approval to a person | `POST /tickets/{thread_id}/escalate` | `support_agent/api.py::escalate` -> `escalations.record` + `audit.record` | "Hand this to a person" in the gate panel, shown once an approval passes its SLA | `X-Demo-Token` required; 404 when the thread is unknown, 409 when no approval is waiting | Toast on success, escalation banner on the ticket, overdue badge clears nothing because the decision is still owed | PASS |
| Sign in | `POST /auth/login` | `support_agent/accounts.py::login` | Not yet in the console UI; callable from the API | 503 when no accounts are configured, 401 for a wrong email or password (same message for both) | Session token returned with name, role and lifetime | PASS |
| Who am I | `GET /auth/me` | `support_agent/accounts.py::read_session` | n/a | 401 without a valid bearer token | Email, name, role, expiry | PASS |
| OpenAPI docs | `GET /docs` | FastAPI built-in | Linked from the System page | n/a | n/a | PASS |

## Client behaviour

- Base URL: `VITE_API_BASE_URL` or `/api` (same origin). Timeouts: 30s for reads,
  45s default, 60s for a turn. A timeout is reported as `timeout`, a dead network
  as `network_error`, and an HTTP failure carries the API's `detail` string.
- Polling pauses while the tab is hidden (`usePolling` in `src/lib/hooks.js`).
- Nothing is cached or invented: every number on the overview is computed from
  the rows `GET /tickets` returned, and every node in the trace comes from the
  turn's `trace` array.


## Case layer (P1)

The operational layer around a thread: who owns it, how urgent it is, what people
said, what is waiting, and what the numbers are. Every one of these reads or
writes a record the service owns; none of them is computed in the browser.

| Route | Method | Who | What it returns |
| --- | --- | --- | --- |
| `/tickets` | GET | anyone | the inbox: `status`, `priority`, `assignee`, `q`, `sort=updated\|priority\|age`, plus `facets` counted over the unfiltered queue |
| `/tickets/{id}/case` | PATCH | reviewer or above | assign a case, set its priority (`low\|normal\|high\|urgent`), or unassign it with an empty string |
| `/tickets/{id}/comments` | GET | anyone | the human comments on a case, newest first |
| `/tickets/{id}/comments` | POST | reviewer or above | add a comment, or a `decision_reason` |
| `/queue/approvals` | GET | anyone | threads parked at the gate, longest wait first, with the staged amount and the SLA flag |
| `/metrics` | GET | anyone | thread counts, decision counts by operator, tool calls and failures, comment count, each with the window it was counted over |
| `/tickets/{id}/history` | GET | anyone | the checkpointer's own state history for the thread: step, the node that produced it, what runs next, when, and the checkpoint id |

Roles are a ladder: `viewer` reads, `reviewer` assigns and comments, `approver`
also decides, `admin` also manages. A role can do everything below it. A viewer
is refused by the API with `403 insufficient_role`, and the console disables the
same controls with the reason on the control rather than letting the press fail.

Case records, comments and priorities live in the same decision store as the
audit log (`case_records`, `case_comments` in Postgres; `cases.json` and
`comments.jsonl` with the file store), so they survive a redeploy the same way
decisions do. A decision's reason is kept as a `decision_reason` comment, and an
assignment writes a `case_assigned` row to the audit log.

## Admin accounts

Accounts used to come only from `SUPPORT_AGENT_ACCOUNTS`, so a role change meant a
redeploy. These routes let an admin manage them at runtime. Every one requires the
`admin` role, and every change is written to the audit log.

| Route | Method | What it does |
| --- | --- | --- |
| `/admin/accounts` | GET | who can sign in: email, name, role, disabled, and whether the account came from the environment or was created here. Never a hash, never a password |
| `/admin/accounts` | POST | create an account with a name, a role and a password of at least 12 characters |
| `/admin/accounts/{email}` | PATCH | change the name, the role, or `disabled` |
| `/admin/accounts/{email}/password` | POST | set a new password |
| `/admin/accounts/{email}` | DELETE | remove the account, which invalidates every session it issued |

Two refusals matter. The last admin cannot be removed or demoted: an account system
that can lock everyone out of itself is a defect, not a permission. And an account
declared in `SUPPORT_AGENT_ACCOUNTS` is changed in the environment, not here, so the
declaration stays the baseline instead of being silently shadowed.

A session is a pointer to the account, not a copy of its permissions: the role is
re-read on every request, so a demotion or a disable takes effect immediately and an
old token cannot outlive it. Stored accounts live in the same decision store as the
audit log (`operator_accounts` in Postgres, `accounts.json` with the file store).
