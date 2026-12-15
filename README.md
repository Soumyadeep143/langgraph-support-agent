![langgraph-support-agent](docs/banner.svg)

<p align="center">
  <img alt="python" src="https://img.shields.io/badge/python-3.10%2B-blue">
  <img alt="tests" src="https://img.shields.io/badge/tests-243%20passing-brightgreen">
  <img alt="coverage" src="https://img.shields.io/badge/coverage-90.3%25-brightgreen">
  <img alt="eval" src="https://img.shields.io/badge/eval-30%2F30%20cases-brightgreen">
  <img alt="license: MIT" src="https://img.shields.io/badge/license-MIT-green">
  <img alt="last commit" src="https://img.shields.io/github/last-commit/Soumyadeep143/langgraph-support-agent">
</p>

**A support agent that reads a ticket, calls the right tools, and stops at a human before it refunds, credits or cancels anything.** One LangGraph state graph, six LangChain tools, memory per conversation, a FastAPI service and a CLI, a 30-case eval suite and 243 tests at 90.3% coverage. It runs with no API key at all.

> **One instance, or change two things first.** This service is correct on one
> instance. On more than one, the approval gate needs a Postgres advisory lock
> (two processes would each hold their own per-thread lock, and two simultaneous
> decisions could both resume the graph) and the case layer needs a database
> (cases, comments, priorities, escalations and the audit log are JSON files in
> the container when no database is configured, so each instance would keep its
> own). `ARCHITECTURE.md` has the details.


```
$ python -m support_agent.cli ticket --message "I want a refund for ORD-1007, the lamp arrived damaged."

[thread t-04aa1bde154c] turn 1
  intent      : refund_request (0.96, rules)
  status      : awaiting_approval
  tools       : order_lookup, refund_eligibility
  order       : ORD-1007
  pending     : refund 89.0 USD on ORD-1007 (defective_item) - NOT executed

agent>
  Here is what the policy says: Damaged or defective items are refundable in full
  regardless of the return window, so the full 89.00 USD can be refunded.

  I have staged a refund of 89.00 USD on ORD-1007. A colleague has to approve it
  before anything moves, so nothing has been refunded or cancelled yet.

Nothing has been executed. Approve or reject with:
  python -m support_agent.cli approve --thread t-04aa1bde154c --decision approved --approver <your name>
```

## Why this exists


Support queues mix five different jobs: answer a question, look something up, apply a policy, move money, hand the customer to a person. One LLM call with a pile of tools in front of it does all five badly. It guesses when a lookup comes back empty, refunds the wrong order when the customer says "the last one", and there is no point in the trace where you can say "stop, a human decides this".

This repo splits that work into a graph with explicit state. Triage is its own decision, with the label on the state so routing is inspectable. Tools own the facts, so the model never invents an amount. Irreversible actions sit behind a real graph suspension. When the model or the network is not there, a deterministic path takes over and the demo still runs.

## The graph

```mermaid
flowchart TD
    START([ticket]) --> ingest["ingest<br/>resolve customer and order<br/>reset turn state"]
    ingest --> triage{"triage<br/>intent · urgency · sentiment"}

    triage -->|order intents| order_lookup["order_lookup"]
    triage -->|kb intents| kb_search["kb_search"]
    triage -->|complaint / unknown| escalate["escalate"]

    order_lookup -->|refund, cancel, billing| policy_check["policy_check<br/>refund_eligibility"]
    order_lookup -->|status question| draft_response["draft_response"]
    order_lookup -->|ambiguous order| draft_response

    policy_check -->|eligible| pending_notice["pending_notice<br/>'staged, not executed'"]
    policy_check -->|not eligible| draft_response
    policy_check -->|billing, no credit| escalate

    pending_notice --> approval_gate{{"approval_gate<br/>interrupt() · human decision"}}
    approval_gate -->|approved| execute_action["execute_action<br/>issue_refund / cancel_order"]
    approval_gate -->|rejected| draft_response

    kb_search -->|no hits| escalate
    kb_search -->|hits| draft_response

    escalate --> draft_response
    execute_action --> draft_response
    draft_response --> END([reply])
```

Ten nodes, six conditional edges. The dotted-line edges into `draft_response` are the short paths: an ineligible refund or a rejected approval ends in an explanation, not an action.

<details>
<summary>The same graph as plain text</summary>

```
                     customer message (CLI / HTTP)
                                 |
                                 v
                    +----------------------------+
                    | 1. ingest                  |  extract order id, email, product,
                    |                            |  damage/opened flags; reset turn state;
                    +-------------+--------------+  reuse the order named in an earlier turn
                                  v
                    +----------------------------+
                    | 2. triage                  |  intent (9 labels), urgency, sentiment
                    |    LLM  --or--  rule scorer|
                    +-------------+--------------+
                                  |
        +-------------------------+-------------------------+
        | order intents           | kb intents              | complaint / unknown
        v                         v                         v
+-------------------+     +-------------------+     +-------------------+
| 3a. order_lookup  |     | 3b. kb_search     |     | 3c. escalate      |
+---------+---------+     +---------+---------+     +---------+---------+
          |                         | no hits               |
          | action intent?          +-----> escalate        |
          v                                               |
+-------------------+                                     |
| 4. policy_check   |  refund_eligibility                 |
+---------+---------+  (+ kb_search for billing)          |
          |                                               |
   eligible? -- no -----------------------------------+   |
          | yes                                      |   |
          v                                          |   |
+-------------------+                                |   |
| 5. pending_notice |  "staged, waiting for approval" |   |
+---------+---------+                                |   |
          v                                          |   |
#===================#                                |   |
# 6. approval_gate  #  interrupt(): the run stops,   |   |
#   HUMAN DECISION  #  state is checkpointed, and    |   |
#===================#  nothing has moved yet         |   |
      approved | rejected                            |   |
          |    +--------------------------------------+   |
          v                                           |   |
+-------------------+                                 |   |
| 7. execute_action |  issue_refund / cancel_order    |   |
+---------+---------+  (only reachable from the gate) |   |
          +-------------------+-----------------------+---+
                              v
              +--------------------------------------+
              | 8. draft_response                    |
              |    reply . citations . memory write  |
              +--------------------------------------+
```

</details>

`python -c "from support_agent.graph import graph_mermaid; print(graph_mermaid())"` prints the generated Mermaid source, so the diagram cannot drift from the code.

## What it does

- **Nine intents, routed by a graph, not a prompt.** `order_status`, `refund_request`, `cancel_order`, `billing_dispute`, `product_question`, `technical_issue`, `account_access`, `complaint`, `unknown`.
- **Six LangChain tools with JSON schemas.** `order_lookup`, `refund_eligibility`, `kb_search`, `create_escalation` are read or safe; `issue_refund` and `cancel_order` are irreversible and reachable only through the approval gate.
- **A real approval gate.** `langgraph.types.interrupt()` suspends the run, checkpoints the state and hands the staged action to a human. The decision comes back through `Command(resume=...)`, from the CLI or from HTTP. A test asserts the gate is the only path into `execute_action`.
- **Policy as data.** `data/refund_policy.json` holds the 30-day refund window, the 15-day opened-item window with a 10% restocking fee, the 12-hour cancellation window, the non-refundable categories, and `approval_threshold_usd: 0`, so nothing is ever auto-approved.
- **Memory that survives a restart.** A SQLite checkpointer keyed by `thread_id` keeps messages, the resolved order and the pending action. Turn two of `"Where is my order ORD-1004?"` then `"Can I get a refund for it?"` resolves "it" to ORD-1004.
- **It refuses to guess.** An ambiguous order on a multi-order account gets a question, not a refund of the latest order. A damaged item with no knowledge-base answer escalates instead of inventing steps.
- **Two interfaces, one graph.** FastAPI (`POST /tickets`, `POST /tickets/{id}/approval`) and a CLI (`ticket`, `approve`, `chat`, `history`, `tools`, `serve`).
- **No key required.** With no provider key it runs a deterministic rule classifier and templated replies that cite articles.
- **Providers are a chain, not a constant.** With keys set, the client tries Gemini, then Groq, then any OpenAI-compatible endpoint. A provider-owned failure (401, 403, 429, 5xx, timeout, transport error) falls through to the next one and is recorded; a malformed request of ours is not retried elsewhere. A provider that failed sits at the back of the chain for a 120-second cooldown.
- **The chain is visible.** `GET /health` reports `provider`, `model`, `provider_chain` and `llm_providers`; when every provider fails it reports the rule path as the reason and carries each provider's error, so a degraded ticket is never silently presented as an LLM answer.
- **Structured logs with request ids.** One JSON object per line, `X-Request-ID` in and out, so an HTTP request and the graph turn it triggered share one id. The customer's message text is never logged.

## Quickstart

```bash
git clone https://github.com/Soumyadeep143/langgraph-support-agent.git
cd langgraph-support-agent
pip install -r requirements-dev.txt      # runtime plus pytest and ruff
```

```bash
# one ticket, then approve the staged action from a second process
python -m support_agent.cli ticket --message "I want a refund for ORD-1007, the lamp arrived damaged."
python -m support_agent.cli approve --thread <thread-id> --decision approved --approver ops-lead

# interactive session, multi-turn, prompts you to approve staged actions
python -m support_agent.cli chat --thread local

# the API
uvicorn support_agent.api:app --port 8000
curl -s localhost:8000/tickets -H 'content-type: application/json' \
  -d '{"message":"I was charged twice for ORD-1001","thread_id":"demo"}'
curl -s localhost:8000/tickets/demo/approval -H 'content-type: application/json' \
  -d '{"decision":"approved","approver":"ops-lead"}'

# eval suite, tests, types, lint
python evals/run_evals.py
python -m pytest tests -q
python -m mypy
python -m ruff check . && python -m ruff format --check .
```

Docker, if you prefer a container:

```bash
docker compose up --build          # http://localhost:8000/health
docker build -t support-agent .    # multi-stage, slim base, non-root user
```

Optional: copy `.env.example` to `.env` to set a provider key. `make test`, `make eval`, `make lint`, `make chat`, `make api` wrap the common commands, and `make ready` runs every gate the project declares on the artifact it builds.

Useful flags: `ticket --json` prints the whole turn (intent, tool calls, tool results, pending action, reply). `run_evals.py --markdown` regenerates the table below, `--json` emits machine-readable results, `--strict` exits non-zero if a case fails.

## Console

A React console for the API lives in `frontend/` and is deployed at
<https://langgraph-support-agent.vercel.app>. It shows the whole turn: the
ticket form, the conversation, triage (intent, urgency, confidence and whether
that came from a model or the rule-based path), the node-by-node execution
trace, the tool calls with their arguments and results, and the approval gate
with approve and reject. A paused thread can be reopened from the history list,
and the system view states the service's real model mode.

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173, proxies /api to localhost:8000
```

`SUPPORT_API=https://langgraph-support-agent.onrender.com npm run dev` points the
dev server at the deployed API instead. In production the browser only calls
`/api/*`, which `frontend/vercel.json` rewrites to the Render service, so no
cross-origin request is made and the API needs no CORS middleware.

The console keeps three situations apart on purpose, because they used to look
identical and "0 threads" reads as an empty product rather than an unreachable
service: an unreachable API (a red panel naming the error, with a retry), a
sleeping free instance (an amber panel saying it is waiting, with the seconds
elapsed), and a genuinely empty queue (one panel saying the service answered and
holds nothing, with the first-ticket action). `frontend/e2e/states.spec.js`
forces all three in the browser instead of describing them.

When the deployment has operator accounts (`SUPPORT_AGENT_ACCOUNTS`), the approval
panel asks the operator to sign in and the decision buttons stay inert until they do.
The session is a signed token from `POST /auth/login`; the role it carries decides
what it may do, and a viewer can read but not decide. With no accounts configured the
panel falls back to the shared operator token and says so.

An approval that sits past its SLA says so, with the real age: `GET /tickets`
returns `pending_age_seconds` and `overdue` against `SUPPORT_AGENT_APPROVAL_SLA_MINUTES`
(default 30). "Hand this to a person" records a hand-off through
`POST /tickets/{thread_id}/escalate`, which writes an `approval_escalated` audit row and
leaves the decision where it was: the thread is still `awaiting_approval` afterwards, so
escalating hands work to a person without approving anything.

When the service reports `llm_enabled: false`, the console says so in a banner
and in the triage panel: the intent, urgency and confidence are real outputs of
the deterministic rules in `triage.py`, not a language model's, and the UI never
presents them as one.

## Deploy

The image is self-contained: the package, the fixtures and a writable state directory,
running as an unprivileged user with a healthcheck on `/health`.

```bash
docker build -t support-agent .
docker run --rm -p 8000:8000 \
  -e SUPPORT_AGENT_PROVIDER=auto \
  -e GROQ_API_KEY="<your key>" \
  -v support-state:/app/var \
  support-agent
```

```bash
docker compose up --build        # same thing with the volume and env wired up
```

On a free host this works as a single web service: point it at the Dockerfile, expose port
8000, and set the provider key as a secret. Honest notes about free tiers:

- **One replica, not two.** The SQLite checkpointer is single-writer, so a second replica
  would not see the first one's threads. Scale out only after moving the checkpointer to a
  shared store, which `build_checkpointer` already allows.
- **Free tiers sleep.** An idle service gets suspended, and the first request after that
  pays a cold start of several seconds. Fine for a demo link, not for a queue.
- **Disk is usually ephemeral.** Without a mounted volume every deploy starts empty, so
  staged approvals and customer memory vanish. Mount one if the host offers it.
- **No secrets in the image.** Pass keys as environment variables or platform secrets;
  nothing in the image or the repository contains one.

## Eval results

30 cases, each declaring the intent, the exact ordered tool calls, the expected status and, where relevant, the resolved order. The runner also checks the gate directly: that the run really parked at `awaiting_approval`, that no irreversible tool ran before the decision, and that an approved case actually executed it.

<!-- EVAL_TABLE_START -->
| # | Case | Ticket (trimmed) | Expected route | Expected tools | Gate | Result |
|---|------|------------------|----------------|----------------|------|--------|
| c01 | plain order status, order id given | Hi, where is my order ORD-1003? It was supposed to arrive this week. | `order_status` | `order_lookup` | no | PASS |
| c02 | late delivery, tracking stale | My order ORD-1002 still hasn't arrived and tracking hasn't updated in four ... | `order_status` | `order_lookup` | no | PASS |
| c03 | wants the tracking number | Can you tell me the tracking number for order ORD-1005? | `order_status` | `order_lookup` | no | PASS |
| c04 | has it shipped yet | Hey, any update on ORD-1012? Has it shipped yet? | `order_status` | `order_lookup` | no | PASS |
| c05 | no order id, customer email only: resolves to latest order | Where is my order? I ordered last week and heard nothing since. | `order_status` | `order_lookup` | no | PASS |
| c06 | order reference that does not exist | Where is my order ORD-9999? I can't find the confirmation email. | `order_status` | `order_lookup` | no | PASS |
| c07 | damaged item: full refund, needs approval | I want a refund for ORD-1007, the lamp arrived damaged. | `refund_request` | `order_lookup`, `refund_eligibility`, `issue_refund` | approved | PASS |
| c08 | opened item inside 15-day window: restocking fee | ORD-1009 doesn't fit my wrist. I opened it but barely used it, can I return... | `refund_request` | `order_lookup`, `refund_eligibility`, `issue_refund` | approved | PASS |
| c09 | past the 30-day window: refused, no action staged | I'd like my money back for ORD-1004, I've had them a while and they're not ... | `refund_request` | `order_lookup`, `refund_eligibility` | no | PASS |
| c10 | gift cards are not refundable | Please refund ORD-1006, I don't need the gift card anymore. | `refund_request` | `order_lookup`, `refund_eligibility` | no | PASS |
| c11 | digital download is not refundable | Refund the Recipe Pack download please, ORD-1011. | `refund_request` | `order_lookup`, `refund_eligibility` | no | PASS |
| c12 | no order id, order resolved by the product named; defective item | The AeroBrew 300 I bought keeps leaking water all over the counter. I want ... | `refund_request` | `order_lookup`, `refund_eligibility`, `issue_refund` | approved | PASS |
| c13 | ambiguous order on a multi-order account: must ask, must not act | I want a refund for one of my orders, the last one. | `refund_request` | `order_lookup` | no | PASS |
| c14 | human reviewer rejects the refund: nothing is issued | Please refund ORD-1002, I changed my mind about the filters. | `refund_request` | `order_lookup`, `refund_eligibility` | rejected | PASS |
| c15 | cancel inside the 12-hour window, approved | Please cancel order ORD-1012, I ordered it by mistake last night. | `cancel_order` | `order_lookup`, `refund_eligibility`, `cancel_order` | approved | PASS |
| c16 | cancellation window closed | Please cancel order ORD-1008. | `cancel_order` | `order_lookup`, `refund_eligibility` | no | PASS |
| c17 | already shipped, cannot cancel | I need to cancel ORD-1003 before it goes out. | `cancel_order` | `order_lookup`, `refund_eligibility` | no | PASS |
| c18 | duplicate charge: policy lookup then credit behind the gate | I was charged twice for ORD-1001. There are two identical charges on my card. | `billing_dispute` | `order_lookup`, `kb_search`, `refund_eligibility`, `issue_refund` | approved | PASS |
| c19 | dispute outside the window: no credit, human review | I was overcharged on ORD-1004 and nobody has fixed it. | `billing_dispute` | `order_lookup`, `kb_search`, `refund_eligibility`, `create_escalation` | no | PASS |
| c20 | product how-to, answered from the knowledge base | How often should I descale the AeroBrew 300? | `product_question` | `kb_search` | no | PASS |
| c21 | compatibility question | Does the Pulse Watch work with an iPhone 15? | `product_question` | `kb_search` | no | PASS |
| c22 | warranty question | What's the warranty on the LumenDesk Lamp? | `product_question` | `kb_search` | no | PASS |
| c23 | troubleshooting with a knowledge-base answer | The AeroBrew app keeps disconnecting from my machine. Any fix? | `technical_issue` | `kb_search` | no | PASS |
| c24 | fault with no knowledge-base answer: escalate rather than guess | The LumenDesk lamp flickers and buzzes loudly when it's dimmed. | `technical_issue` | `kb_search`, `create_escalation` | no | PASS |
| c25 | account lockout, self-serve answer | I can't log in to my account, it says locked out. | `account_access` | `kb_search` | no | PASS |
| c26 | explicit request for a human | I've asked three times and nobody replies. I want to speak to a manager. | `complaint` | `create_escalation` | no | PASS |
| c27 | refund request plus an explicit escalation: the human handoff wins | I've emailed twice about a refund for ORD-1005 and got nothing. Escalate this. | `complaint` | `create_escalation` | no | PASS |
| c28 | unroutable request: escalate instead of inventing an answer | Do you sell replacement gaskets for the LumenDesk lamp arm? | `unknown` | `create_escalation` | no | PASS |
| c29 | second turn resolves 'it' to the order from turn one | Thanks. Can I get a refund for it? | `refund_request` | `order_lookup`, `refund_eligibility` | no | PASS |
| c30 | second turn cancels the order named in turn one | Actually please cancel it, I ordered the wrong size. | `cancel_order` | `order_lookup`, `refund_eligibility`, `cancel_order` | approved | PASS |

**30/30 cases pass (100.0%).** Per check: intent 30/30, tools 30/30, status 30/30, order 14/14, gate 7/7, cit 5/5.
<!-- EVAL_TABLE_END -->

Reproduce with `python evals/run_evals.py`. The table above is the output of `python evals/run_evals.py --markdown`. The clock is frozen at `2026-12-13T10:00:00+05:30` and every run uses a throwaway state directory, so refund windows, cancellation windows and checkpoints are identical on every machine, and refunds issued during a run never leak into the fixtures.

**What that number does and does not mean.** 100% in stub mode measures the deterministic rule classifier and the policy engine against the cases in `evals/cases.jsonl`. Those rules and those cases were written in the same session, so this is a regression suite, not a generalisation benchmark: it will catch a broken route, a reordered tool call or a gate that stops holding, and it says nothing about how a model would label a ticket it has never seen. With a provider key set, the same script scores the model's triage and replies, and that number is the one worth quoting for model quality.

Two cases encode judgement rather than keyword matching. `c27` is a refund request that also says "escalate this", and it goes to a human, because the customer asked for one. `c13` is an ambiguous order on a three-order account, which must ask which order and stage nothing.

## Tests and quality gates

Everything below runs offline with no key, and all of it passes on `main`.

```bash
python -m pytest tests -q          # 148 tests, 92.1% coverage, floor 90%
python -m mypy                     # strict, 36 files, no module exclusions
python -m ruff check .             # lint
python -m ruff format --check .    # formatting
python evals/run_evals.py          # 30-case eval suite
python scripts/smoke.py            # real uvicorn, real HTTP, exits non-zero on failure
pre-commit run --all-files         # all of the above as one gate
```

| File | Covers |
| --- | --- |
| `tests/test_routing.py` | 27 triage cases, entity extraction, condition inference, every conditional edge |
| `tests/test_tools.py` | Order resolution paths, the full refund/credit/cancellation policy matrix, KB ranking, escalation |
| `tests/test_approval_gate.py` | Staging does not execute, approval executes once, rejection leaves the order alone, the gate is the only way in |
| `tests/test_memory.py` | Cross-turn order resolution, thread isolation, history, customer memory, SQLite persistence across connections |
| `tests/test_api.py` | Health, tools, the ticket/approval round trip, 409 and 404 paths, lifespan shutdown |
| `tests/test_cli.py` | Every CLI subcommand, JSON output, the approval hint, the chat loop, `serve` delegation |
| `tests/test_llm.py` | Both LLM wire formats against a local stub server, and the degrade-to-stub path |
| `tests/test_approval_safety.py` | The demo token on mutating routes, per-thread serialisation, and two decisions arriving at once |
| `tests/test_console_api.py` | The console's read surface: queue, graph spec, node timings |
| `tests/test_durability.py` | Checkpointer selection, Postgres when configured, SQLite as the fallback |
| `tests/test_security_headers.py` | Every response carries nosniff, DENY framing, a referrer policy and HSTS |

**Coverage is 92.1%** of `support_agent`, measured with `pytest-cov` and enforced at 90% in
`pyproject.toml`. The uncovered lines are mostly failure branches that are hard to reach
without a broken provider or a corrupt fixture: the LLM transport error paths, a few
`KeyError` guards in the store, and two logging branches. Nothing is excluded to inflate the
number; `support_agent/__main__.py` is the only omission, and it exists to make
`python -m support_agent` work.

`scripts/smoke.py` catches the wiring problems unit tests cannot: it starts a real
`uvicorn` process on a free port with a throwaway state directory, calls `/health`, confirms
an unauthenticated write is refused (401), posts a refund ticket with the demo token the way
the console does, confirms it is staged and not executed, approves it, confirms the refund
was issued, and confirms a second approval returns 409. Six checks, all passing.

## Design decisions

**The gate is a graph edge, not a flag.** `issue_refund` and `cancel_order` live only in `execute_action`, and the only edge into `execute_action` comes from `approval_gate`. That is checkable, so a test checks it (`test_execute_action_is_only_reachable_through_the_gate`), and `execute_action` independently refuses to run without an approved decision. A boolean would have been easier and would have been wrong the first time someone added a node.

**The customer is told what is staged, before the gate holds it.** `pending_notice` runs before the interrupt, so a ticket that needs approval still gets an answer in the same turn: what the policy says, what is staged, and that nothing has moved. The confirmation comes after the decision.

**Policy lives in a file, not in a prompt.** Windows, fees and non-refundable categories are JSON read by `refund_eligibility`, which returns a machine-readable reason code with the amount. The reply text is generated from that result. Swapping the policy does not mean retraining anything.

**Triage has a deterministic tier.** The rule scorer is not a fallback bolted on for the demo: it is the path the tests and the eval suite exercise, and it is what makes the repo runnable with no key. The LLM tier returns the same `Triage` object, so the graph does not branch on which one ran; `triage_source` records it.

**Memory is scoped to the thread, with a small profile across threads.** The checkpointer holds the conversation. `CustomerMemory` holds a contact count and last intent per customer for the reply only. Neither is an input to eligibility, so memory cannot change whether money moves.

**The agent asks instead of assuming.** When the order match came from "your latest order" on an account with more than one, the graph routes to a clarification instead of staging an action. Refunding the wrong order is the failure mode that costs a real customer real money.

## Limits, and what I would do next

- **The backend is fixtures.** `tools/store.py` loads JSON and keeps refunds in an in-process overlay so a demo never rewrites its own data. Replace `SupportStore` with your OMS and payment ledger; nothing else changes.
- **The duplicate-charge check is a stand-in.** `refund_eligibility(kind="credit")` credits the order total. A real implementation reads two settled entries from the payment ledger, which is why an out-of-window dispute escalates to billing instead of resolving.
- **LLM mode is wired and unit-tested, not proven against a live provider.** Both wire formats are exercised against a local stub server, along with the degrade-to-stub path, but there is no recorded run against a real free-tier model in this repo. That is the first thing I would add: a nightly run of the eval suite against Groq and Gemini, with the scores committed next to the stub numbers.
- **SQLite is single-writer.** Fine for the CLI and one uvicorn worker. Several workers need a shared saver (Postgres) before concurrent writes to one thread are safe, which is why the Dockerfile pins one worker.
- **Triage thresholds are tuned to this catalogue.** Adding intents means adding cases to `evals/cases.jsonl` first. The rule scorer is a fallback, not a classifier to scale.
- **Python 3.12 and the Docker image are untested here.** Everything in this repo was built and run on Python 3.10. The Dockerfile targets 3.12 and was not built in this environment, so treat the image as unverified until the first real `docker build` runs.
- **No CI pipeline yet.** The repo ships every check a pipeline would run behind `make` targets, `make ready` and pre-commit (ruff, mypy strict over the declared scope, pytest with a coverage floor, the artifact scan and its proof, the console suite against the built artifact), but the workflow file is not committed: a personal access token without the `workflow` scope cannot push it.
- **The reply text is templated in stub mode.** Grounded in tool results and citing articles, but not a model. Set a key to see model-written replies over the same facts.
- **Next features, in order of value:** a real ledger integration for credits, moving the audit log and escalation store off the container disk and into Postgres, real role separation behind accounts (today the demo token is public and labelled as such), per-tenant policy files, and a replay tool that reruns a stored thread against a new graph version.

## License

MIT. See [LICENSE](LICENSE). Copyright (c) 2026 Soumyadeep Sarkar.
