# Architecture

```
browser -> Vercel (static console) -> /api/* rewrite -> Render (FastAPI)
                                                          |
                                          LangGraph StateGraph (10 nodes)
                                                          |
                            Postgres checkpoints <-------+----> JSON fixtures
                            (Supabase, own schema)            (orders, kb, policy)
```

| Piece | Where it runs | What it owns |
| --- | --- | --- |
| Console | Vercel, static Vite build | rendering only; it holds no state beyond the browser tab |
| API | Render, Docker, one instance | the graph, the tools, the gate, the checkpointer |
| Checkpoints | Supabase Postgres, schema `langgraph_support` | every thread's state, pending action and history |
| Fixtures | the repository, `data/*.json` | orders, customers, knowledge base, refund policy |
| Customer memory | container disk, `var/customer_memory.json` | advisory profile per customer |
| Audit log | container disk, `var/audit.jsonl` | append-only rows: approvals, refusals, escalations |
| Escalation store | container disk, `var/escalations.json` | which stuck approvals were handed to a person, by whom, and why |

## Shared dependencies, and what they cost

**The Supabase project is shared with ProdIntel.** This service writes its
checkpoints to a dedicated schema (`langgraph_support`) in the same database the
ProdIntel service uses. The isolation is a schema, not a server, so the
consequences are real:

- The free-tier connection limit is shared between two Render services. A burst
  on one can exhaust connections for the other.
- A migration or a `DROP` run against the wrong schema is a risk to the other
  project. Nothing here runs migrations other than `PostgresSaver.setup()`,
  which creates its own tables if they are missing.
- A pause or an outage of that Supabase project takes both services down, not
  one.

If either project moves to its own database, only `SUPPORT_AGENT_DATABASE_URL`
changes on Render; no code changes.

**Durability boundary.** Checkpoints are durable (Postgres). The customer-memory
JSON, the audit log, the escalation store and the SQLite fallback are not: they
live on the container disk and a redeploy resets them. `/health` reports which
checkpointer is live and `durable: true|false`, so this is checkable from outside
rather than assumed. This is not theoretical: on 13 Dec an `approval_escalated`
row was written, then a redeploy of the service cleared `var/`, and
`GET /audit?thread_id=` returned `count: 0` for that thread. Moving the audit log
and the escalation store into the same Postgres schema is the next change, and
until it lands neither should be described as durable.

**SLA boundary.** An approval that sits longer than
`SUPPORT_AGENT_APPROVAL_SLA_MINUTES` (default 30) is reported as overdue with its
real age, computed from `config.now()` so the injectable clock stays in charge.
Being overdue changes nothing about the decision: a late approval is still a
valid one, and the escalation route records a hand-off without deciding the
action.

**Concurrency boundary.** Approval decisions are serialised per thread with an
in-process lock. That is correct for the single instance that runs today; a
second instance would need a Postgres advisory lock, because two processes would
each hold their own lock for the same thread id.
