# Security

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use GitHub's private reporting:
**Security** tab, then **Report a vulnerability**
(<https://github.com/Soumyadeep143/langgraph-support-agent/security/advisories/new>).
That opens a private advisory only the maintainer can see. Expect a first reply within a
week.

## What matters here

This agent can move money, so the interesting failure modes are:

- **Bypassing the approval gate.** Any path that reaches `issue_refund` or `cancel_order`
  without a human decision is a vulnerability, not a feature request. `execute_action` is
  the only caller, it is only reachable from `approval_gate`, and it refuses an unapproved
  decision.
- **Prompt injection through a ticket.** Customer text is data. If a ticket can make the
  agent call a tool, change a policy amount or approve itself, that is a vulnerability.
  Today the ticket text reaches triage and the reply prompt, and tool arguments come from
  parsed entities plus the policy files, never from the model's free text.
- **Credential leakage.** No key is committed, `.env` is ignored, and the logs deliberately
  omit the customer's message text.
- **Cross-customer data.** A thread resolves orders by the customer on the record. If you
  can read another customer's order through your own thread, that is a vulnerability.

## Known limits, so you do not report them as surprises

- The backend is fixture data in `data/` with an in-process refund overlay. It is a demo,
  not a store of record.
- The duplicate-charge check is a stand-in: it credits the order total instead of reading a
  payment ledger.
- SQLite is a single-writer checkpointer, so the service is designed for one process.
- Stub mode is deterministic and rule-based; it is not a security control.
