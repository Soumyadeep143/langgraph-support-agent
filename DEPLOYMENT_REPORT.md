# Deployment report

## Live

| Piece | URL | Platform | Deploy trigger |
| --- | --- | --- | --- |
| Console | https://langgraph-support-agent.vercel.app | Vercel, framework `vite`, root `frontend` | push to `main` |
| API | https://langgraph-support-agent.onrender.com | Render, Docker (`Dockerfile`) | push to `main` |

Both deploy automatically from GitHub. No deploy was triggered by hand in this
pass.

## What was verified after the push

- `GET /health` on Render returns `status: ok`, version 1.0.0, provider `stub`,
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
| `SUPPORT_AGENT_STATE_DIR` | Render | directory holding the SQLite checkpointer |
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

## Known deployment limits

- The Render service is on a free instance: it sleeps when idle, so the first
  request after a quiet period takes several seconds and the console shows a
  timeout error with a retry rather than a spinner forever.
- State is a SQLite file on the instance disk. A deploy that replaces the disk
  starts from an empty queue; threads created before the redeploy are gone.
- One instance, so no horizontal scaling and no per-thread locking.
