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
