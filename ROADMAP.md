# Roadmap

Ordered by what the product needs next, not by what is interesting to build.

## Now (P0, in progress)

- Console deploy of the operator permission check and the tool-mode disclosure. Code is
  written and tested; the Vercel deployment quota has been full, so the live console is one
  build behind the API.
- Per-project readiness row in the master `PRODUCT_READINESS.md` maintained by the parent.

## Next (P1)

1. **Accounts and roles.** Real operator identities with sessions, so the approver token
   stops being a shared secret and the audit row names a person who signed in.
2. **Multi-case inbox.** Assignment, priority, filters, and an approval queue rather than
   one thread at a time.
3. **Operational metrics.** Time-to-decision, overdue rate, escalation rate, tool failure
   rate, all computed from the audit table that now persists.
4. **Execution replay.** Re-run a stored thread against a new graph version in a sandbox,
   never against the live ledger.

## Later (P2)

- Configurable workflow definitions instead of one hardcoded graph.
- A real refund provider adapter behind `SUPPORT_AGENT_TOOL_MODE=live`, with the provider's
  confirmation as the only definition of success.
- Ticketing-platform integration (Zendesk, Intercom) as an inbound channel.
- Webhooks on decision and escalation, and SLA policies per queue.

## Deliberately not planned

- Storing customer message text in the audit log.
- Retrying an irreversible tool.
- Presenting a simulated refund as money that moved.

## P2, with the reasoning rather than the gap

| Item | Status | Why |
| --- | --- | --- |
| SLA monitoring | done | approval age, overdue flag and the SLA target on every queue row |
| Escalation policies | done | a hand-off route, a record, an audit row, and the thread stays parked |
| Configurable workflow definitions | deferred, on purpose | a rewrite of a fixed ten-node graph into a loaded definition. It touches the approval gate, the checkpoint state shape and every test, and produces nothing a visitor can see. Highest regression risk in the project; it should not land on top of unverified commits |
| Integration with ticketing platforms | BLOCKED | needs credentials for a real platform. Built against a sandbox it would be a demo dressed as an integration, which the directive's own warning forbids |
| Integration with refund or payment providers | BLOCKED | same, and the money claim is the one this project must never fake: a refund is represented as successful only when a real provider confirms it |
| Webhook support | BLOCKED | needs a public receiver with a stable URL and a signing secret. There is nowhere for a provider to call, and a webhook nobody can reach is untestable |
| Team-level analytics | started | cases by owner, per-owner waiting/resolved/overdue, decisions by operator, tool outcomes. There is no teams object, so it is labelled "cases by owner" rather than inventing one to make a label true |
