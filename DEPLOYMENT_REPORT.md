# Deployment report

## Live

| Piece | URL | Platform | Deploy trigger |
| --- | --- | --- | --- |
| Console | https://langgraph-support-agent.vercel.app | Vercel, framework `vite`, root `frontend` | push to `main` |
| API | https://langgraph-support-agent.onrender.com | Render, Docker (`Dockerfile`) | push to `main` |

Both deploy automatically from GitHub. No deploy was triggered by hand in this
pass.

## What was verified against the live service (13 Dec, 8pm)

- `GET /health` returns `status: ok`, version 1.0.0, `checkpointer: PostgresSaver`,
  `durable: true`, six tools, and the commit it was built from
  (`commit: 0c5dfd4ed475`), so a live response names its own code.
- `POST /tickets/{thread_id}/escalate` on the live API: 404 for an unknown
  thread, 409 with `no_pending_approval` when nothing is waiting, 200 on a real
  pending approval, and the thread is still `awaiting_approval` with the same
  pending order afterwards. `GET /audit?thread_id=` then shows one
  `approval_escalated` row and no `approval_decision` row.
- Security headers on every live response: `x-content-type-options: nosniff`,
  `x-frame-options: DENY`, `referrer-policy: no-referrer`,
  `strict-transport-security: max-age=63072000; includeSubDomains`.

## What was verified after the first push

- `GET /health` on Render returned `status: ok`, version 1.0.0, provider `stub`,
  checkpointer `SqliteSaver`, six tools.
- `GET /graph` on Render returns the 10 nodes and 16 edges the console draws.
- `GET /tickets` on Render returns the queue (empty after the redeploy, which is
  the honest state of a disk-backed checkpointer).
- The Vercel document references the new bundle and that asset returns 200.
- The Playwright suite ran against the production URLs: 13 passed, 1 skipped.
- The approve path issued a real refund on production (RF-00003 on ORD-1011) and
  the reject path resolved a thread with nothing executed.

## Configuration

| Variable | Where | Purpose |
| --- | --- | --- |
| `SUPPORT_AGENT_STATE_DIR` | Render | directory for customer memory and the SQLite fallback |
| `SUPPORT_AGENT_DATABASE_URL` | Render | Postgres connection string for durable checkpoints |
| `SUPPORT_AGENT_PG_SCHEMA` | Render | schema for the checkpoint tables (`langgraph_support`) |
| `SUPPORT_AGENT_CHECKPOINTER` | Render | `postgres`, or `sqlite`/`memory` to force a mode |
| `SUPPORT_AGENT_DEMO_TOKEN` | Render (optional) | the token required on write routes; defaults to `demo-approve` |
| `SUPPORT_AGENT_PROVIDER` | Render | `stub`, or a provider name to use a model |
| `GROQ_API_KEY` / `GEMINI_API_KEY` / `OPENAI_API_KEY` | Render (unset) | switch triage onto a model |
| `VITE_API_BASE_URL` | Vercel (unset) | overrides the default `/api` base |

## Rewrites and caching

`frontend/vercel.json` rewrites `/api/:path*` to the Render service, so the browser
never makes a cross-origin request and no CORS headers are needed. Hashed assets
under `/assets/*` are cached for a year as immutable.

## Rollback

`git revert` the offending commit and push; both platforms redeploy from `main`.
The previous frontend build stays available as a Vercel deployment until it is
promoted over.

## Durability, proven on the deployed service

Checkpoints now live in Postgres (the Supabase project the account already runs,
in its own `langgraph_support` schema), not on the container disk.

```
GET /health  ->  "checkpointer": "PostgresSaver", "durable": true
POST /tickets {thread_id: t-durable-1797167634}  ->  awaiting_approval
POST /v1/services/<id>/restart                    ->  200
GET  /tickets/t-durable-1797167634 after restart  ->  found: true,
     status: awaiting_approval, pending ORD-1007, 2 messages
GET  /tickets after restart                       ->  the thread is in the queue
```

Also proved out of process, which is the same thing a redeploy does: one process
with a fresh state directory wrote the thread, a second process with a different
state directory read it back with the pending action and history intact.

`/health` reports `checkpointer_error` when Postgres is configured but cannot be
reached, so a silent fallback is visible rather than guessed at.

## Known deployment limits

- The Render service is on a free instance: it sleeps when idle, so the first
  request after a quiet period takes several seconds and the console shows a
  timeout error with a retry rather than a spinner forever.
- Checkpoint durability depends on the Postgres instance staying up; if the
  database is unreachable at boot the service falls back to SQLite on the
  container disk and `/health` says so.
- One instance, so no horizontal scaling. Per-thread serialisation is an
  in-process lock, which is correct for one instance and would need a Postgres
  advisory lock the moment a second one runs.
- The customer-memory JSON, the audit log and the escalation store live on the
  container disk, so a redeploy clears them. This is observed, not inferred: on
  13 Dec a thread that had just written an `approval_escalated` row returned
  `count: 0` from `GET /audit?thread_id=` after the next deploy. Moving both to
  Postgres is the next piece of work, not a claim that they are durable.
- The console's security headers (CSP, nosniff, referrer policy, DENY framing,
  permissions policy) are in `frontend/vercel.json` and verified against the
  built app locally, but they are only live once a Vercel deployment lands.
- **What actually worked, with times.** Two git-sourced console deployments
  exist: `2d0d144` at 15:50:35Z and `efd52d7` at 18:34:39Z (both READY, the
  second aliased to `langgraph-support-agent.vercel.app`). Every commit pushed
  after `efd52d7` produced no deployment record at all. The last check, at
  20:38Z on 13 December, found the newest deployment still `efd52d7` while
  `4017803` had been on main since 19:37:59Z.
- **Console deploys are refused by an account build rate limit.** Pushes to
  `main` produce no Vercel deployment record of any kind, while the project still
  reports itself linked to the right repo and branch. GitHub's commit status on
  each pushed SHA says why: context `Vercel`, state `failure`, description
  "Deployment rate limited - retry in 24 hours.", target
  `https://vercel.com/soumyadeep143s-projects?upgradeToPro=build-rate-limit`. The
  last build that ran was `efd52d7` at 18:34:46Z on 13 December; `bc4e242` at
  19:32:57Z was the first refusal, and every push since has been received and
  refused. **Operational lesson: the deployment list is not a health check - the
  commit status on the pushed SHA is.** A refused build creates no deployment
  record, so "no deployment of any kind" looks identical to a broken link. Commits `bc4e242`, `52722a9`, `b00dc40`,
  `f27175d`, `efd52d7` and later sit on main and none of them deployed. This is a
  Vercel-side integration failure for this repo, cause unverified: the repo's
  GitHub App deliveries do not appear in `/repos/.../hooks` on a healthy repo
  either, so a zero hook count proves nothing. Deployment by Vercel API was used
  earlier in the night and is now stopped, because that path is quota-gated
  separately from git.

## Release log, 14 December 2026

The console build landed at `b963743` (bundle `index-Bpor05RT.js`, stylesheet
`style-BXh--CYX.css`) after the account build rate limit cleared a slot. The API
deploys on every push and is current.

Verification of that live build found the console's queue reads taking 35 seconds.
Four fixes followed, each measured against the live API rather than locally, and
each recorded in TEST_REPORT.md with before and after numbers. Nothing was claimed
as working that was not loaded in a browser: the inbox was verified live, the
approvals view and ticket page were not, because they were still loading.

**Verification trap, recorded because it nearly produced a wrong answer.** A
CSS-only change leaves the JS bundle hash identical, so checking the JS filename
looks exactly like a deploy that did not land. When the change is styling, verify
from the stylesheet hash and the rule inside the served CSS.

## What the deploy actually packages, measured

The console is a static build. `vercel pull --yes --environment=production` followed
by `vercel build --prod` from `frontend/` produced, on 14 December 2026:

- `.vercel/output/static`: **22 files**, all of them `index.html`, `favicon.svg` and
  hashed assets under `assets/` (JavaScript, CSS, fonts). Zero `.env` files, zero
  Python, zero test files.
- `.vercel/output/config.json`: `overrides: 0`, `routes: 6`, no `filePathMap` entry
  of any kind. `.vercel/output/diagnostics/deploy-manifest.json`: **0** occurrences
  of `filePathMap`.
- No `.vercel/output/functions` directory: the build produces no serverless
  function.

So this project is **not** affected by the function-packaging finding that bit
another project, where a function's `filePathMap` listed 1,636 repository files
including env templates. There is no function to package, and the artifact is the
`dist/` output alone.

A `.vercelignore` is therefore not needed for secret exclusion here, and adding one
would imply a packaging step that does not exist. The one place a secret could still
reach a visitor is the frontend bundle itself, which is why the API base URL is the
only value the console reads at build time and why the CSP forbids inline script.

### The artifact check, with its real numbers

`scripts/check_deployment_artifact.py` reads the built artifact and fails on a
credential-shaped value rather than on a filename convention. Run against the
`frontend/dist` build of 14 December 2026:

```
artifact: frontend/dist
files: 22 (22 scanned as text, 851787 bytes)
env-shaped files in the artifact: 0
serverless functions: no
filePathMap in any config.json: no
credential-shaped values: 0
PASS: no credential-shaped value in the artifact
```

The patterns are Google, OpenAI, GitHub, Slack and AWS key shapes, JWTs, private-key
headers and a Postgres URL carrying a password. `demo-approve` is allowlisted by name
because this deployment publishes it on purpose and says so on the System page.

**Tracked env files in this repository: one, `.env.example`**, and it contains only
commented-out placeholders and defaults, no values. `.gitignore` excludes `.env` and
`.env.*` and re-includes `.env.example`; `frontend/.gitignore` excludes `.vercel/` and
`.env*`. `vercel link` writes a root `.env.local` holding a `VERCEL_OIDC_TOKEN`; it was
deleted after the build and `find` confirms no `.env*.local` remains in the tree.

**A correction to the earlier note in this document.** `vercel build --prod` does not
apply `.vercelignore`; the CLI applies it at upload. So a shrinking local file count
would prove nothing. That is why the evidence here is a pattern scan of the artifact
rather than a count of mapped files, and why this project - which has no function and
no `filePathMap` at all - needed no `.vercelignore` in the first place.

### The scan, after the bundler finding

`vercel build` packages files; the bundler inlines variables. On this project every
`VITE_`-prefixed variable is compiled into the JavaScript a browser downloads, so a
credential there would never appear in a filename list. Two checks were added for it:

1. every build-time-public variable (`VITE_`, `REACT_APP_`, `NEXT_PUBLIC_`) in the
   repository's env files is checked for a secret-shaped name or value;
2. the shipped bundle itself is scanned for value shapes: Google, OpenAI, Anthropic,
   GitHub, Slack, AWS, JWTs, private-key blocks, Supabase service_role strings,
   Postgres URIs and Vercel OIDC tokens.

Current result:

```
files: 22 (22 scanned as text, 851787 bytes)
env-shaped files in the artifact: 0
serverless functions: no
filePathMap in any config.json: no
build-time-public variables holding a secret shape: 0
credential-shaped values: 0
PASS
```

The console reads exactly one build-time value, `import.meta.env.VITE_API_BASE_URL`,
which is a URL; every secret it needs at runtime comes from `GET /config`.

**And the control was proved by failing it.** `--prove` copies the artifact, plants a
fake Google key in a bundled JavaScript file and requires the scan to fail:

```
planted a fake Google key in assets/rolldown-runtime-Dl_DZoUm.js
credential-shaped values: 1
  google_api_key in assets/rolldown-runtime-Dl_DZoUm.js
FAIL: a credential-shaped value would reach a browser
PROVE PASSED: the scanner failed on the planted credential
```

### The scanner's own test, after a project found its filter swallowing real hits

A 70-character placeholder window hid two planted keys on another project, because
both happened to sit near the word "fake". The window here is 20 characters, and the
negative control plants realistic shapes with no giveaway words: one key of each
provider the scanner claims to detect, plus two window cases.

```
planted 11 realistic keys in assets/rolldown-runtime-Dl_DZoUm.js
credential-shaped values: 14
FAIL: a credential-shaped value would reach a browser
  placeholder window: marker-adjacent key skipped, far key caught
  google_api_key: reported
  openai_key: reported
  anthropic_key: reported
  github_token: reported
  slack_token: reported
  aws_access_key: reported
  jwt: reported
  private_key: reported
  postgres_url_with_password: reported
  supabase_service_role: reported
  vercel_oidc: reported
PROVE PASSED: every planted key was reported by pattern name
```

Every pattern must match its own planted key or the proof fails, which is the check
for a pattern too narrow to see a real key: the OpenAI shape here is `sk-proj-...`,
with hyphens, because a pattern that refused them would miss every current key.

## Provider chain, 15 December 2026

The LLM path runs through the chain in `support_agent/config.py` and
`support_agent/llm.py`: Gemini, then Groq, built from whichever keys are set.
`/health` reports `provider`, `model`, `provider_chain` and `llm_providers`, and
carries each provider's last error once one has failed.

A fallback drill on this deployment points `GEMINI_BASE_URL` at an unreachable
host, which is a provider-owned failure the chain must survive: a ticket then has
to be handled with Groq answering, and `/health` has to name Groq with Gemini's
error recorded. The variable is put back to Google's endpoint afterwards.
