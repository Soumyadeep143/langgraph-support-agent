# Contributing

Short version: run the checks, add an eval case before you change triage, and keep the
approval gate honest.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pre-commit install          # optional, but it is the fastest feedback loop
```

## Checks

These are the same commands a pipeline would run. All of them pass on `main`.

```bash
make lint        # ruff check + ruff format --check
make typecheck   # mypy, strict, no module exclusions
make test        # pytest with coverage, floor 90%
make eval        # 30-case eval suite, prints per-check pass rates
make smoke       # starts the real API, runs a ticket and an approval, exits non-zero on failure
```

## Where things live

| You want to change | Edit |
| --- | --- |
| what an intent is, or how it is detected | `support_agent/triage.py` |
| the order of graph steps, or a branch | `support_agent/graph.py` |
| what a node does | `support_agent/nodes.py` |
| a tool's behaviour or schema | `support_agent/tools/` |
| refund windows, fees, what is refundable | `data/refund_policy.json` |
| help-centre answers | `data/kb.json` |
| what "correct" means for a ticket | `evals/cases.jsonl` |

## Changing triage

Add the case to `evals/cases.jsonl` first, with the intent, the exact tool calls and the
expected status, then change the rules or the prompt until it passes. A triage change
without a case is a change nobody can check later.

## Changing money movement

Anything that refunds, credits or cancels goes through `policy_check` and then
`approval_gate`. Two things guard that:

- `test_execute_action_is_only_reachable_through_the_gate` asserts the graph has no other
  edge into `execute_action`.
- `execute_action` itself refuses to run without an approved decision.

If a change needs to weaken either of those, say so in the pull request instead of quietly
removing the test.

## Pull requests

- One topic per pull request.
- `make lint typecheck test` green before you ask for review.
- If you change the eval suite, include the new numbers from `python evals/run_evals.py`.
- Update `CHANGELOG.md` under an `Unreleased` heading.

## Commits

Conventional-ish subjects, imperative mood, under 72 characters. Explain the why in the
body when it is not obvious.
