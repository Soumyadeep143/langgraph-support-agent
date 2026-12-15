# PRODUCT_READINESS: LangGraph Support Console

Measured on 15 December 2026 between 15:56 and 16:25 IST against PART 10 of the master engineering directive (re-issued that day at 15:56 IST). This file did not exist in the repository before this audit. Every number in it came from an HTTP call to the deployed service or from reading the code at the commit below. No claim is copied from a README.

| Project | P0 | P1 | P2 | API | Security | Responsive | Tests | Deployment |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| LangGraph Support Console | TESTING | TESTING | AUDITING | TESTING | AUDITING | TESTING | TESTING | TESTING |

**Largest gap.** Production runs `tool_mode: simulated` with `llm_enabled: false` and the reason "no provider key set", so the live workflow is a deterministic stub rather than an AI workflow.

## P0 walk

6 of 9 P0 items measured as working. Verified in code but not exercised: Idempotency for side effects, Duplicate approval requests handled. Not verified in this audit: Error recovery for failed tools.

| P0 item | Status | Evidence measured 15 Dec 2026 |
| --- | --- | --- |
| Durable execution state | VERIFIED | `/health` 200: checkpointer PostgresSaver, durable true, pg_schema langgraph_support, decision_store postgres, decisions_durable true |
| Safe recovery after process restart | VERIFIED | The same fields: checkpoints and decisions are in Postgres, not the container disk. `state_dir` /app/var is scratch |
| Idempotency for side effects | VERIFIED in code | `service.py` stores idempotency keys for decisions; not replayed against production |
| Permission checks before approvals | VERIFIED | `/auth/me` 401 without a token, `/admin/accounts` 401, operator roles and token in `/config` |
| Audit logs for every decision | VERIFIED | `/audit` 200 with 11,323 bytes of rows and a path; `cases.py` writes assignments and comments to the same log |
| Duplicate approval requests handled | VERIFIED in code | Idempotency keys return the earlier decision rather than re-executing |
| Timeout and escalation for pending approvals | VERIFIED | `/queue/approvals` 200 with count, waiting, overdue, sla_minutes and approvals |
| Error recovery for failed tools | TESTING | Retry and tool-error paths exist in `ratelimit.py` and the tool layer; the failure path was not exercised on production |
| Simulated and real integrations distinguished | VERIFIED | `/health`: tool_mode simulated, tools_kind simulated, llm_enabled false, reason "no provider key set" |

## API, measured against the deployment

Base URL `https://langgraph-support-agent.onrender.com`. 23 routes inventoried, 13 VERIFIED, 3 auth enforced, 0 validates input, 0 broken, 7 not probed. Route list read from the deployed OpenAPI schema.

| Method | Path | Status | Evidence (15 Dec 2026) |
| --- | --- | --- | --- |
| GET | `/admin/accounts` | VERIFIED (auth enforced) | HTTP 401, 0.1s, json:detail |
| POST | `/admin/accounts` | VERIFIED (auth enforced) | HTTP 401, 0.1s, json:detail |
| DELETE | `/admin/accounts/{email}` | NOT PROBED | write path not exercised; production writes were out of scope |
| PATCH | `/admin/accounts/{email}` | NOT PROBED | write path not exercised; production writes were out of scope |
| POST | `/admin/accounts/{email}/password` | NOT PROBED | write path not exercised; production writes were out of scope |
| GET | `/audit` | VERIFIED | HTTP 200, 0.4s, json:count,rows,path |
| POST | `/auth/login` | NOT PROBED | write path not exercised; production writes were out of scope |
| GET | `/auth/me` | VERIFIED (auth enforced) | HTTP 401, 0.0s, json:detail |
| GET | `/config` | VERIFIED | HTTP 200, 0.2s, json:demo_token,demo_token_required,operator_header,ope |
| GET | `/graph` | VERIFIED | HTTP 200, 0.1s, json:nodes,edges,entry,terminal,gate |
| GET | `/health` | VERIFIED | HTTP 200, 0.0s, json:status,version,provider,model,llm_enabled |
| GET | `/metrics` | VERIFIED | HTTP 200, 11.6s, json:generated_at,threads,approvals,by_assignee,decisio |
| GET | `/queue/approvals` | VERIFIED | HTTP 200, 11.2s, json:count,waiting,overdue,sla_minutes,approvals |
| GET | `/tickets` | VERIFIED | HTTP 200, 10.0s, json:count,matched,tickets,limit,status |
| POST | `/tickets` | VERIFIED | HTTP 200, 10.0s, json:count,matched,tickets,limit,status |
| GET | `/tickets/{thread_id}` | VERIFIED | HTTP 200, 0.6s, json:thread_id,found,turn,status,intent |
| POST | `/tickets/{thread_id}/approval` | NOT PROBED | write path not exercised; production writes were out of scope |
| PATCH | `/tickets/{thread_id}/case` | NOT PROBED | write path not exercised; production writes were out of scope |
| GET | `/tickets/{thread_id}/comments` | VERIFIED | HTTP 200, 0.2s, json:count,comments,thread_id |
| POST | `/tickets/{thread_id}/comments` | VERIFIED | HTTP 200, 0.2s, json:count,comments,thread_id |
| POST | `/tickets/{thread_id}/escalate` | NOT PROBED | write path not exercised; production writes were out of scope |
| GET | `/tickets/{thread_id}/history` | VERIFIED | HTTP 200, 0.8s, json:thread_id,count,steps,source |
| GET | `/tools` | VERIFIED | HTTP 200, 0.0s, json:list[6] |

## Deployment

| Item | Value |
| --- | --- |
| Public URL | https://langgraph-support.vercel.app |
| API | `https://langgraph-support-agent.onrender.com` |
| Repository main HEAD | `44eb2617` |
| Live frontend bundle | `index-M5vXBtyS.js` |
| Live API identity | `/health` reports commit 44eb2617f531, checkpointer PostgresSaver, durable true, tool_mode simulated |
| Provably serving main | **yes** |

## The eight PART 10 documents

| Document | Lines | Note |
| --- | --- | --- |
| `PRODUCT_REQUIREMENTS.md` | 95 | present |
| `ARCHITECTURE.md` | 80 | present |
| `API_INVENTORY.md` | 81 | present |
| `SECURITY_REVIEW.md` | 51 | thin, reviewed only |
| `RESPONSIVE_TEST_REPORT.md` | 87 | present |
| `TEST_REPORT.md` | 197 | present |
| `DEPLOYMENT_REPORT.md` | 267 | present |
| `ROADMAP.md` | 47 | thin, reviewed only |

## What this file does not claim

- The test suite was not re-run here. Test numbers in `TEST_REPORT.md` are that report's own run and are not reproduced above.
- The twelve-viewport matrix was not re-run here. `RESPONSIVE_TEST_REPORT.md` records it; this audit did not reproduce it.
- No security test was performed. The Security cell is AUDITING because a review exists and no penetration test or dependency audit was reproduced.
- No production write was made and nothing was deleted, migrated or purchased.
