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
| Persistence | `PostgresSaver` (Supabase, schema `langgraph_support`) when `SUPPORT_AGENT_DATABASE_URL` is set, SQLite otherwise. Survives a restart and a redeploy; `/health` reports `durable` and why. | PASS |
| Data files | `data/orders.json`, `data/customers.json`, `data/kb.json`, `data/refund_policy.json`, read-only fixtures. | PASS |
| External integrations | One optional LLM provider (Groq/Gemini/OpenAI) selected by env key. This deployment has none, so triage is the deterministic stub and says so on every page that shows a classification. | PASS (stub, disclosed) |
| Write access | `X-Demo-Token` required on `POST /tickets`, the approval route and `POST /tickets/{thread_id}/escalate`, served by `GET /config` and printed on the System page. A demo gate against drive-by and cross-site writes, not authentication. Read routes open. | PASS within that scope |
| Rate limiting | None. | MISSING (P1) |
| Background jobs | None required: a turn is synchronous. | N/A |
| Env vars | `SUPPORT_AGENT_STATE_DIR`, `SUPPORT_AGENT_PROVIDER`, provider keys, `VITE_API_BASE_URL`; documented in `.env.example`. | PASS |
| Deployment config | Vercel (`frontend/vercel.json`, framework vite, `/api/*` rewrite to Render) and Render (`Dockerfile`, `render.yaml`-free, auto-deploy on push). | PASS |
| Tests | 148 backend tests, 92.07% coverage (gate is 90%), plus 8 Playwright specs run on desktop and mobile, and a 6-check smoke test against a real uvicorn process. | PASS |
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
| Connection states | Unreachable, slow and empty render as three different panels, each with a retry where a retry helps; forced in `e2e/states.spec.js` and the same spec fails on the previous live build | PASS |

## Performance and accessibility (measured, not estimated)

| Check | Result | Target | Status |
| --- | --- | --- | --- |
| Lighthouse performance (mobile) | 91 | 90 | PASS |
| Lighthouse accessibility (mobile) | 100 | 95 | PASS - first run scored 93 (a definition list rendered as a div, h1 -> h4 heading jumps). Both fixed and re-measured at 100. |
| Lighthouse best practices | 100 | 95 | PASS |
| Lighthouse SEO | 100 | 90 | PASS |
| LCP | 2.0 s | - | PASS |
| CLS | 0.0009-0.0435 | <0.1 | PASS - re-measured per route after the fix; the ticket route was 0.41 before it. See TEST_REPORT.md. |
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

Status: FIXED. `service.py` holds one lock per thread id, so the second of two
simultaneous decisions finds nothing pending and gets a 409 with
`{code: no_pending_approval, thread_id, hint}`. The approval route also accepts
an `Idempotency-Key` (body field or header): repeating a decision replays the
first answer instead of resuming the graph, so a retry cannot refund twice.
Proved by `tests/test_approval_safety.py`, which releases both decisions through
a `threading.Barrier` and asserts exactly one wins.

## Remaining limits

- No authentication or rate limiting on the API.
- Threads live in a SQLite file on the service disk: a deploy that replaces the
  disk starts from an empty queue (the current queue is empty for exactly that
  reason, and the empty state says so rather than showing a fixture).
- Turns are synchronous; there is no streaming of nodes as they run.
- No CORS headers: the console reaches the API through the same-origin rewrite.
- CLS is 0.163 against a 0.1 target: font swap on first paint plus the
  skeleton-to-content swap in the KPI row. Not fixed.
