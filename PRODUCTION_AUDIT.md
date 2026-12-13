# Production audit - LangGraph support console

Audited 2026-12-13 against the repository at `main`, the live frontend at
https://langgraph-support-agent.vercel.app and the live API at
https://langgraph-support-agent.onrender.com. Every row below was checked against a
running system, not inferred from a file.

Status key: PASS implemented and verified - FAIL implemented but broken or below
target - MISSING absent - BLOCKED needs credentials or a decision - N/A not needed here.

## Stack

| Area | Finding | Status |
| --- | --- | --- |
| Frontend framework | React 19 + Vite 8, hash routing in `frontend/src/App.jsx` (five routes: overview, queue, ticket, workflow, system). No router dependency. | PASS |
| Styling | Hand-written CSS in `frontend/src/design/` (tokens, base, components, layout, views). No CSS framework, no utility purge step. | PASS |
| Backend framework | FastAPI in `support_agent/api.py`, uvicorn in Docker on Render. | PASS |
| Graph | LangGraph `StateGraph` with 10 nodes and 6 conditional sources (`support_agent/graph.py`), served to the console from `GET /graph`. | PASS |
| Persistence | `SqliteSaver` checkpointer under `SUPPORT_AGENT_STATE_DIR`; conversation memory per `thread_id`. | PASS with caveat (see limits) |
| Data files | `data/orders.json`, `data/customers.json`, `data/kb.json`, `data/refund_policy.json`, read-only fixtures. | PASS |
| External integrations | One optional LLM provider (Groq/Gemini/OpenAI) selected by env key. This deployment has none, so triage is the deterministic stub and says so on every page that shows a classification. | PASS (stub, disclosed) |
| Authentication | None on the API or the console. | MISSING |
| Rate limiting | None. | MISSING |
| Background jobs | None required: a turn is synchronous. | N/A |
| Env vars | `SUPPORT_AGENT_STATE_DIR`, `SUPPORT_AGENT_PROVIDER`, provider keys, `VITE_API_BASE_URL`; documented in `.env.example`. | PASS |
| Deployment config | Vercel (`frontend/vercel.json`, framework vite, `/api/*` rewrite to Render) and Render (`Dockerfile`, `render.yaml`-free, auto-deploy on push). | PASS |
| Tests | 122 backend tests, 92.79% coverage (gate is 90%), plus a 7-test Playwright suite. | PASS |
| CI | `.pre-commit-config.yaml` (ruff, ruff-format, mypy) and a `Makefile`; no hosted CI workflow. | MISSING |

## Features traced from the UI to the backend

| Feature | UI entry | Request | Verified response |
| --- | --- | --- | --- |
| Queue list | Queue page, overview counters | `GET /tickets?limit=60` | Real rows from the checkpointer; status filter and search work over them. |
| Ticket detail | Row click / `#/tickets/<id>` | `GET /tickets/{id}` | State, pending action, history, last turn's trace, tool calls and node timings. |
| New ticket | Composer sheet | `POST /tickets` | Returns the turn result; the console opens the new thread. |
| Approval | Approve button in the gate panel | `POST /tickets/{id}/approval` | Graph resumes in the same turn; `action_result` carries the refund id. Verified end to end on production (RF-00003). |
| Rejection | Reject button | same endpoint, `decision: rejected` | `approval.decision = rejected`, no `action_result`, no action node in the trace. Verified on production. |
| Workflow | Workflow page | `GET /graph` | Nodes, edges, groups and the gate come from the compiled graph. |
| Node timings | Trace panel, run ribbon | `node_events` on the turn and the thread | Real per-node durations measured by a wrapper in `graph.py`. |
| Tool calls | Tool calls card | `tool_calls` on the turn | Name, arguments, ok flag for each call. |
| System | System page | `GET /health`, `GET /tools` | Provider, model, checkpointer, tool registry. |

## Responsive and visual

| Check | Result | Status |
| --- | --- | --- |
| 12 viewports, 4 pages | 0 horizontal overflow (measured with Playwright, see RESPONSIVE_TEST_REPORT.md) | PASS |
| Mobile navigation | Bottom bar under 861px, slide-over sections sheet, 44px targets | PASS |
| Tables | Real table at >=900px, card list below it (not a shrunk table) | PASS |
| Workflow canvas | Full canvas >=641px, ordered step list below it and in the narrow inspector column | PASS |
| Reduced motion | `prefers-reduced-motion` disables transitions, the gate pulse and the skeleton shimmer | PASS |

## Performance and accessibility (measured, not estimated)

| Check | Result | Target | Status |
| --- | --- | --- | --- |
| Lighthouse performance (mobile) | 90 | 90 | PASS |
| Lighthouse accessibility (mobile) | 93 | 95 | FAIL - two causes found: a definition list rendered as a div, and h1 -> h4 heading jumps from the empty/error states. Both fixed and pushed after this measurement; not re-measured in this pass. |
| Lighthouse best practices | 100 | 95 | PASS |
| Lighthouse SEO | 100 | 90 | PASS |
| LCP | 2.1 s | - | PASS |
| CLS | 0.163 | <0.1 | FAIL - font swap on first paint plus the skeleton-to-content swap in the KPI row. Not fixed in this pass. |
| TBT | 120 ms | - | PASS |
| JS bundle | 383.8 kB / 123.6 kB gzip; Workflow and System are separate chunks (6.8 / 6.2 kB) | - | PASS |

## Correctness under concurrency

Two simultaneous decisions were sent to one parked thread on the production API:

```
POST /tickets/t-conc-prod-1/approval {decision: approved}  -> 200
POST /tickets/t-conc-prod-1/approval {decision: rejected}  -> 200
```

Both requests were accepted. The thread ended resolved with exactly one refund
(RF-00003) and `decision: approved`, so no money moved twice, but the losing
decision received a 200 instead of a 409, and nothing serialises two resumes on
the same thread. The existing 409 path only fires when the thread is already
unparked at the time of the check.

Status: FAIL. Fix is a per-thread lock (or an idempotency key on the approval
call) before this is used by more than one operator.

## Remaining limits

- No authentication or rate limiting on the API.
- Threads live in a SQLite file on the service disk: a deploy that replaces the
  disk starts from an empty queue (the current queue is empty for exactly that
  reason, and the empty state says so rather than showing a fixture).
- Turns are synchronous; there is no streaming of nodes as they run.
- No CORS headers: the console reaches the API through the same-origin rewrite.
- CLS 0.163 and accessibility 93 were measured before the two accessibility
  fixes shipped.
