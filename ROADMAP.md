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
