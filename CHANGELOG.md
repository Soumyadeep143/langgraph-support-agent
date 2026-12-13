# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-12-13

First release.

### Added

- LangGraph state graph for support triage: ten nodes, nine intents, six conditional edges.
- Human approval gate built on `langgraph.types.interrupt()`. The run suspends, the state
  is checkpointed, and `issue_refund` / `cancel_order` stay unreachable until a decision
  comes back through `Command(resume=...)`.
- Six LangChain tools: `order_lookup`, `refund_eligibility`, `kb_search`,
  `create_escalation`, `issue_refund`, `cancel_order`.
- Policy as data in `data/refund_policy.json`: 30-day refund window, 15-day opened-item
  window with a 10% restocking fee, 12-hour cancellation window, non-refundable categories,
  and a zero auto-approval threshold.
- Conversation memory per thread through a SQLite checkpointer, plus an advisory
  per-customer profile that survives restarts.
- FastAPI service (`/health`, `/tools`, `/tickets`, `/tickets/{id}`, `/tickets/{id}/approval`)
  and a CLI (`ticket`, `approve`, `chat`, `history`, `tools`, `serve`).
- Deterministic stub mode: with no API key the agent runs a rule classifier and templated,
  grounded replies, so the demo, the tests and the eval suite need no credentials.
- Optional LLM mode for Groq, Gemini and any OpenAI-compatible endpoint, with a
  degrade-to-stub path on the first provider failure.
- 30-case eval suite with per-check pass rates (`evals/run_evals.py`), and a test suite
  covering routing, tools, policy, the approval gate, memory, the API, the CLI and LLM
  wiring.
- Structured JSON logs with request ids on stderr, `X-Request-ID` in and out, and a
  lifespan shutdown that closes the checkpointer.
- Multi-stage Dockerfile on a slim base running as a non-root user, with a healthcheck,
  plus a compose file for local runs.
- `scripts/smoke.py`: starts the API, checks `/health`, runs one ticket round trip and one
  approval, and exits non-zero if anything fails.
- Tooling: pinned requirements, ruff (check and format), mypy in strict mode, pytest-cov,
  pre-commit, an editorconfig, and a Makefile.

### Security

- No credentials in the repository. `.env` is ignored and `.env.example` documents the
  variables.
- Customer message text is never written to the logs; only its length and the derived
  intent, status and tool calls are.
- Every money-moving action requires a human decision, and the executor refuses to run
  without one.

[1.0.0]: https://github.com/Soumyadeep143/langgraph-support-agent/releases/tag/v1.0.0
