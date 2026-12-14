# Test report

All numbers below are from runs on 2026-12-13 in this repository.

## Backend: 148 passed, 92.07% coverage

```
$ python -m pytest tests
148 passed in 6.06s
TOTAL                                1588    126    92%
Required test coverage of 90% reached. Total coverage: 92.07%
```

Six of the earlier additions are in `tests/test_console_api.py`, covering the
surface the redesign added:

- `GET /graph` describes the compiled graph: 10 nodes, the gate, both gate exits
  marked as branches
- `graph_spec()` works without a checkpointer
- `GET /tickets` lists threads newest first with the staged amount and the
  customer's message
- `GET /tickets?status=` filters, including a multi-value filter and a status
  with no rows
- `GET /tickets?limit=0` and `=500` are rejected with 422
- a turn's `node_events` line up with its `trace`, carry non-negative durations,
  and survive a reload through `GET /tickets/{id}`

Static checks:

```
$ python -m ruff check .          -> All checks passed!
$ python -m ruff format --check . -> 35 files already formatted
$ python -m mypy                  -> Success: no issues found in 31 source files
```

## Frontend build

```
$ cd frontend && npm run build
dist/assets/index-DZmEDEdM.js   383.79 kB | gzip: 123.62 kB
dist/assets/Workflow-*.js         6.82 kB | gzip:   2.32 kB
dist/assets/System-*.js           6.18 kB | gzip:   2.26 kB
dist/assets/index-*.css          42.20 kB | gzip:  10.90 kB
built in 256ms
```

## Browser suite: 13 passed, 1 skipped against production

```
$ cd frontend
$ BASE_URL=https://langgraph-support-agent.vercel.app npx playwright test
1 skipped
13 passed (16.9s)
```

The skip is the 12-viewport overflow matrix, which runs once on the desktop
project rather than twice.

| Test | What it proves |
| --- | --- |
| overview states the triage mode and renders real queue counts | the stub disclosure is present and the counters come from `GET /tickets` |
| every section is reachable and renders without console errors | four sections render, no page errors, no console errors |
| a staged refund pauses the graph and approving it issues a refund | the gate appears, Approve resumes the graph, `refund RF-...` is shown, and `GET /tickets/{id}` agrees: resolved, approved, `action_result.status = issued` |
| rejecting leaves the order untouched and says so | Reject resolves the thread with `decision: rejected` and no `action_result` |
| the trace shows the nodes the graph visited, with timings | every node in the API's trace is rendered in the ticket's trace |
| no viewport overflows horizontally | 12 viewports x 4 pages, 0 overflow |
| the primary controls have accessible names and one main landmark | no unnamed buttons, one `<main>`, a visible nav |

Run in both a 1440x900 desktop and a Pixel 7 profile.

## Suites added for the P0 items

| File | What it proves |
| --- | --- |
| `tests/test_approval_safety.py` | the demo token gates both write routes (401 without, 200 with), read routes stay open, a second decision gets a structured 409, an idempotency key replays the first answer, and two decisions released through a `threading.Barrier` end with exactly one winner |
| `tests/test_durability.py` | Postgres is chosen when a database URL is configured, an explicit mode still wins, a broken database falls back instead of failing to boot, and `/health` reports where state lives |

## Lighthouse, measured on production after the accessibility fixes

```
mobile profile, simulated throttling, https://langgraph-support-agent.vercel.app
performance 91 | accessibility 100 | best-practices 100 | seo 100

### Layout stability re-measured (after the fix)

Measured in the real page with a `layout-shift` PerformanceObserver
(`frontend/scripts/cls-check.mjs`), 4 s of observation after load, local build
served by `vite preview` against the local API:

| viewport | route | CLS |
| --- | --- | --- |
| 1440x900 | `/#/overview` | 0.0151 |
| 1440x900 | `/#/queue` | 0.0022 |
| 1440x900 | `/#/tickets/{id}` | 0.0009 (was 0.4088) |
| 1440x900 | `/#/system` | 0.0025 |
| 390x844 | `/#/overview` | 0.0435 |
| 390x844 | `/#/queue` | 0.0000 |
| 390x844 | `/#/tickets/{id}` | 0.0000 (was 0.6746) |
| 390x844 | `/#/system` | 0.0000 |

The ticket route was the real offender, and it was worse than the 0.163 the
first audit caught: the waiting-for-a-decision panel was inserted above the
rest of the page when the first fetch resolved, shoving everything down. The
fix is one placeholder card that is removed in the same commit that inserts
the real body, so nothing already on screen moves. Font fallback metrics and
the reserved banner slot from the earlier pass stay in place.

LCP 2.0 s | CLS 0.163 | TBT 120 ms
```

The first run scored accessibility 93: a definition list was rendered as a div
and the empty/error states jumped from h1 to h4. Both were fixed and the score
re-measured at 100. CLS is the one miss against a 0.1 target, from font swap on
first paint and the skeleton-to-content swap in the KPI row.

## Known test gaps

- Concurrency is not covered: two simultaneous approvals on one thread both
  return 200 (see PRODUCTION_AUDIT.md). The suite has no test for it because the
  behaviour is currently wrong.
- No visual-regression baseline is stored; screenshots are produced and inspected
  per run.


## P1: the case layer

Measured on 14 December 2026 against a local API with the stub provider.

- Backend: **212 tests pass**, coverage **90.38%**, `mypy` clean, `ruff` clean.
  New file `tests/test_cases.py` covers assignment, priority (set and derived),
  unassignment, validation, the server-side filters and facets, sorting, comments,
  the decision reason, the role ladder, the approval queue, the metrics and
  durability across a fresh store instance.
- Playwright: **43 passed, 5 skipped** across the desktop and mobile projects.
  The skips are the two account-dependent tests (this run had no accounts
  configured) and, on mobile, one refund-pool exhaustion.
- New `frontend/e2e/inbox.spec.js` asserts each case-layer action twice: once on
  the screen and once through the API, so a green run means the record changed.

## Rate limiting

`tests/test_ratelimit.py` proves both halves: a burst of writes gets `429` with a
`Retry-After` header and no thread is created, and an ordinary operator (10 writes
and 60 reads) never meets the limiter. Also covered: reads and writes have
separate budgets, two clients behind different addresses do not spend each
other's, `/health` is never throttled, the window refills, the limiter can be
turned off, and `/config` and `/health` publish the limits.

220 backend tests pass at 90.50% coverage, mypy and ruff clean.

## Workflow history

`tests/test_history.py` reads the history back from the API and checks it against
what the graph actually ran: the ingest and order_lookup steps are present, a
parked thread ends with `approval_gate` as the next node, an approval adds an
`execute_action` step, reading it twice does not disturb the parked thread, the
limit is honoured and an unknown thread is a 404.

The node that produced a snapshot is derived from the older snapshot's `next`,
because this checkpointer version does not record writes in the metadata. An
always-empty `wrote` field was removed rather than shipped.

225 backend tests pass at 90.51%, mypy and ruff clean. The ticket page shows the
history newest first, and `frontend/e2e/inbox.spec.js` asserts the card renders
the checkpoints the API reports.

## Admin accounts

`tests/test_admin_accounts.py` covers the whole surface: an account created here can
sign in, its record is durable across a store reset, a role change applies to an
existing session on the next request, a password reset lets only the new password in,
disabling or deleting stops the sessions the account issued, the last admin cannot be
removed or demoted, only an admin can manage accounts, a duplicate or weak account is
refused, a bad email is refused, a malformed environment reads as no accounts, a
store outage still leaves the environment's accounts working, the public list carries
no secret, and every change lands in the audit log.

242 backend tests pass at 90.27%, mypy and ruff clean.

## Live performance, measured against the deployed API

These are wall-clock times from the deployed Render API on 14 December 2026, not
local timings. They are recorded because the local suite could not have found any
of them: every test passes against a local API on the same box.

| Endpoint | Before | After | What the time was |
| --- | --- | --- | --- |
| `GET /tickets` | 35.1s | 1.7s | a state read per thread, then every checkpoint row, then four connections per request |
| `GET /metrics` | 37.1s | 6.0s | the same listing, plus the audit read |
| `GET /queue/approvals` | over 35s | 4.4s | the same listing |
| `GET /tickets/{id}` | 2.7s plus two more requests | 1.4s | four sequential reads, now one request with four concurrent reads |
| `GET /health` | 0.10s | 0.10s | no database: this is the floor the instance itself sets |

Four defects, each found by loading the live page rather than by a test:
per-thread state reads, a full checkpoint-table walk, four connections per request,
and three requests where one would do. `/health` now reports `queue_source`, so a
future fallback to the slow path is visible instead of guessed at.
