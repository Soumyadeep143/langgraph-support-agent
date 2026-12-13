# Product requirements

A human-in-the-loop support workflow console: an agent reads a support ticket,
calls the tools the answer needs, and stops at a real gate before money moves.
Built as a reusable pattern for any workflow where an automated step needs a
person's decision before it becomes irreversible.

## Target users

| User | What they need |
| --- | --- |
| Support operator | See what the agent wants to do, with the evidence, and decide quickly and safely |
| Support lead | Know who decided what and when, and what happened when nobody decided |
| Engineer integrating this | A graph, a gate and an audit trail they can reuse for a different workflow |

## Problems being solved

1. An automated refund is irreversible, so it must not happen without a person.
2. The person needs the evidence the agent used, not a summary they have to trust.
3. A decision made at 02:00 must still be explainable at 09:00, after a redeploy.
4. Two people clicking approve at once must not refund twice.

## Primary workflows

1. **Triage and stage.** A ticket arrives, the graph classifies it, resolves the
   order, checks policy and either answers or stages an action at the gate.
2. **Decide.** An operator reads the staged action with its evidence and
   approves or rejects. Approving resumes the graph and runs the irreversible
   tool once; rejecting ends the turn with nothing executed.
3. **Wait and escalate.** A pending approval ages, is reported as overdue past
   its SLA, and can be handed to a person without deciding it.
4. **Review.** The decision log for a thread shows every decision, refusal and
   hand-off with who did it and what the outcome was.

## Existing capabilities

Ten-node LangGraph with a real interrupt and resume; six tools with arguments
and results shown; deterministic triage with a disclosure everywhere a
classification appears; Postgres checkpoints that survive restarts and
redeploys; per-thread serialisation with a 409 for the losing decision;
idempotency keys; SLA reporting and escalation; audit rows for every decision.

## Missing capabilities, by priority

**P0 (correctness, security, production operation)**

| Item | State |
| --- | --- |
| Durable execution state | Done: Postgres checkpoints, proven across a restart and a redeploy |
| Safe recovery after a restart | Done: same proof, plus the pending action survives |
| Idempotency for financial side effects | Done: one refund per order, `Idempotency-Key` replays the first answer |
| Permission checks before approvals | Done: operator token to role, identity from the token |
| Audit log for every decision | Done: Postgres, `decision_audit`, readable from a separate process |
| Duplicate approval requests | Done: 409 with a structured body, nothing executed |
| Timeout and escalation | Done: SLA from the injectable clock, hand-off recorded |
| Error recovery for failed tools | Done: read tools retry once, irreversible tools never retry, failure escalates |
| Simulated versus real integrations | Done: explicit tool mode, provider confirmation required in live mode |

**P1 (a useful real product)**

Multi-case inbox with assignment; reviewer and approver roles with real accounts;
approval queue; comments and decision reasons; execution replay; tool success and
failure history; operational metrics.

**P2 (differentiation)**

Configurable workflow definitions; integrations with ticketing platforms and a
real refund provider; webhooks; SLA policies; team analytics.

## API and database requirements

See `API_INVENTORY.md`. Persistence is Postgres: checkpoints (`checkpoints`,
`checkpoint_writes`, ...), `decision_audit`, `decision_escalations`, all in the
`langgraph_support` schema. Files remain the fallback when no database is set.

## Security and privacy

See `SECURITY.md`. Read routes are open by design on the public demo; every
mutating route needs the demo token, and approvals additionally need an operator
token that resolves to a role. The demo serves its approver token so visitors can
try the gate, and says so; `SUPPORT_AGENT_DEMO_OPEN_APPROVALS=false` stops that.

## Deployment and operating requirements

Vercel for the console, Render for the API, GitHub push-triggered deploys. The
API reports its own commit, checkpointer, decision store and tool mode from
`/health`, so a deployment can be verified without dashboard access.

## Acceptance criteria

A change counts as done when: the backend suite passes with the coverage floor,
mypy and ruff are clean, the Playwright suite passes against a real API, the
production build is deployed, and the deployed build is verified against its own
asset hashes and behaviour. For a refund: it is never described as money that
moved unless a provider confirmed it.
