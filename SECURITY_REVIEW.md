# Security review

Measured against the deployed build, not asserted. Date: 14 December 2026.

## Boundary checks, and what happens at each

| Check | Where it is enforced | Verified by |
| --- | --- | --- |
| Write gate | `X-Demo-Token` on `POST /tickets`, `/approval` and `/escalate` | `tests/test_approval_safety.py`, live 401 without it |
| Permission before an approval | `Authorization: Bearer <session>` from `POST /auth/login`, or `X-Operator-Token` resolved to a role (viewer/approver/admin) | 401 with no token, 403 for a viewer session or token, live row records the operator from the token |
| Named identities | Accounts with scrypt password hashes and HMAC-signed stateless sessions, with a sign-in form in the approval panel | `tests/test_accounts.py`: login, wrong password, tampered and expired tokens, viewer refused, removing the account invalidates its sessions |
| Identity in the audit row | Taken from the token, not the request body | `test_the_audit_row_names_the_token_holder_not_the_typed_name` |
| One decision per thread | Per-thread lock plus an idempotency key | `test_two_simultaneous_decisions_serialise_on_the_thread`, 409 shape test |
| Irreversible tool is unreachable except through the gate | `execute_action` is the only caller and is only reachable from `approval_gate` | `test_execute_action_is_only_reachable_through_the_gate` |
| No retry of an irreversible tool | `RETRYABLE_TOOLS` excludes `issue_refund` and `cancel_order` | `tests/test_tools.py` |
| A refund is never claimed unconfirmed | Live mode requires a provider confirmation reference, or the tool fails | `tests/test_tool_mode.py` |
| Response headers | nosniff, DENY, no-referrer, HSTS on the API; CSP and friends on the console | `test_security_headers_are_set`, live header check |

## What is deliberately open, and why

- **Read routes.** `/health`, `/graph`, `/tools`, `/tickets` and `/tickets/{id}` are
  unauthenticated. This is a public demo whose purpose is to be looked at.
- **The demo token and, on this deployment, the approver token.** Both are served by
  `/config` and printed on the System page, which is what makes the gate tryable. They
  are a gate against drive-by and cross-site writes, not authentication.
  `SUPPORT_AGENT_DEMO_OPEN_APPROVALS=false` stops serving the approver token and turns
  approvals into a private check; a private deployment also sets
  `SUPPORT_AGENT_OPERATORS` to its own tokens.
- **No rate limiting.** Named on the System page as missing. Nothing stops a script from
  sending many tickets; on a free instance one visitor can also keep the service awake.

## Data handling

- Checkpoints, audit rows and escalations are in Postgres (`langgraph_support` schema),
  shared with another project on the same server. Isolation is a schema, not a server.
- Customer memory is a small JSON profile on the container disk and is advisory only: it
  never feeds eligibility or routing.
- Logs record method, path and a request id, not the customer's message text.
- No secret is in the repository or the frontend bundle. The API reads its database URL
  and provider keys from environment variables.

## Prompt injection

Customer text reaches triage and the reply prompt. Tool arguments come from parsed
entities plus the policy files, never from model free text, so a ticket cannot set its own
refund amount. A ticket that asks to be escalated routes to a human.

## Not done

No penetration test, no dependency audit in CI, no rate limiting, no account system. This
document reports checks that ran, not an assurance that nothing else is wrong.
