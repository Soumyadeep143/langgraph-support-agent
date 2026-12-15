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

## Provider chain

`support_agent/config.py` builds the chain (`llm_chain()`): Gemini, then Groq,
then any OpenAI-compatible endpoint, including only providers whose key is set.
`SUPPORT_AGENT_PROVIDER` still pins one provider for a test or a demo.

`support_agent/llm.py` walks the chain per request and records every attempt.
Provider-owned failures fall through; a 4xx of ours stops the chain. A failed
provider is skipped for a 120-second cooldown. `describe()` returns the active
provider, the model and the full chain with health and last error, which
`/health` publishes, so a ticket answered by the rule path says so.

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

**Case store boundary.** Cases, comments, priorities, escalations and the audit
log are stored in the decision store: Postgres tables when
`SUPPORT_AGENT_DATABASE_URL` is set, JSON files in the container when it is not.
On one instance with no database that is a durable-enough local record. On more
than one instance with no database it is two records: a case assigned on one is
unassigned on the other, a comment written on one is invisible on the other, and
the audit log splits in two. Multi-instance means a database, not a shared disk.

**Idempotency boundary.** The replay cache for a repeated `Idempotency-Key` is a
dict in the process. A retry that lands on a different instance does not replay
the first answer; it gets `409 no_pending_approval`, because the thread has
already been resumed. That is safe, since the checkpointer is what actually
prevents a second refund, but it is a different response than the same key gets
on the instance that answered first.

**Rate limit boundary.** The limiter counts in the process. Two instances mean
two budgets, so the effective limit is the configured one times the number of
instances. Edge protection in front of the service is where a shared limit
belongs; see `SECURITY.md`.
