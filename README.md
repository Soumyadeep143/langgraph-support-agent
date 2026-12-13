# LangGraph support-triage agent

A support agent that reads an incoming ticket, decides what it is, calls the right
tools, keeps the conversation in memory, and **stops at a human approval gate before
it refunds, credits or cancels anything**. Runs as a FastAPI service or a CLI, needs
no API key to work, and ships a 30-case eval suite plus 100 tests.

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
  before anything moves, so nothing has been refunded or cancelled yet. I will
  confirm as soon as it is approved.

Nothing has been executed. Approve or reject with:
  python -m support_agent.cli approve --thread t-04aa1bde154c --decision approved --approver <your name>
```

## The problem

Support queues carry a mix of five very different jobs: answer a question, look
something up, apply a policy, move money, or hand the customer to a person. A single
LLM call with a pile of tools in front of it does all five badly. It guesses when a
lookup comes back empty, it refunds the wrong order when the customer says "the last
one", and there is no way to point at the moment before it spent money.

This project splits that work into a graph with explicit state:

* **Triage is its own decision.** Nine intents, with the classification recorded on
  the state so routing is inspectable and testable, not buried in a prompt.
* **Tools do the facts.** Order data, refund policy and the knowledge base are
  deterministic functions with JSON schemas. The model never invents an amount.
* **Irreversible actions sit behind a gate.** `issue_refund` and `cancel_order` are
  only reachable through a LangGraph `interrupt()`, so the run genuinely stops, the
  state is checkpointed, and a human has to resume it.
* **It degrades instead of failing.** No API key, a rate limit, or a broken provider
  falls back to a rule-based classifier and templated replies, so the demo, the tests
  and the eval suite always run.

## Architecture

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

Every box is a LangGraph node and every arrow is an edge or a conditional edge, so
the picture is the code. `python -c "from support_agent.graph import graph_mermaid;
print(graph_mermaid())"` prints the same graph as Mermaid.

### Nodes

| Node | Does | Tools |
| --- | --- | --- |
| `ingest` | Parses the ticket, resolves customer and order, resets per-turn state | - |
| `triage` | Intent, urgency, sentiment. LLM when a key is set, rules otherwise | - |
| `order_lookup` | Finds the order: by id, then by product named, then latest on the account | `order_lookup` |
| `kb_search` | Help-centre search for how-tos, compatibility, troubleshooting, account help | `kb_search` |
| `policy_check` | Refund / credit / cancellation eligibility and amount; stages an action if allowed | `refund_eligibility`, `kb_search` |
| `pending_notice` | Tells the customer what is staged, before the gate holds it | - |
| `approval_gate` | `interrupt()` and waits for a human decision | - |
| `execute_action` | Runs the approved irreversible tool | `issue_refund` / `cancel_order` |
| `escalate` | Hands the ticket to a human queue with a reference and SLA | `create_escalation` |
| `draft_response` | Writes the reply, cites articles, updates customer memory | - |

### Routing

| Intent | Path | Typical tools |
| --- | --- | --- |
| `order_status` | lookup, answer | `order_lookup` |
| `refund_request` | lookup, policy, gate | `order_lookup`, `refund_eligibility`, `issue_refund` |
| `cancel_order` | lookup, policy, gate | `order_lookup`, `refund_eligibility`, `cancel_order` |
| `billing_dispute` | lookup, policy article, policy, gate (or escalate) | `order_lookup`, `kb_search`, `refund_eligibility`, `issue_refund` |
| `product_question` | knowledge base | `kb_search` |
| `technical_issue` | knowledge base, escalate when nothing matches | `kb_search`, `create_escalation` |
| `account_access` | knowledge base, escalate when nothing matches | `kb_search`, `create_escalation` |
| `complaint` | escalate | `create_escalation` |
| `unknown` | escalate | `create_escalation` |

## The approval gate

`approval_gate` calls `langgraph.types.interrupt(payload)`. That does three things at
once, and all three matter:

1. **The run stops.** `graph.invoke` returns with the payload instead of a finished
   turn. The caller gets `status: "awaiting_approval"` plus the exact staged action:
   type, order, amount, currency, reason code and the policy articles behind it.
2. **The state is checkpointed.** Messages, resolved customer and order, tool results
   and the pending action are written to the checkpointer under the thread id. A
   different process can pick the thread up, which is how the CLI resumes a ticket a
   colleague staged in another shell.
3. **Nothing has moved.** `issue_refund` and `cancel_order` live only in
   `execute_action`, and the only edge into `execute_action` comes from
   `approval_gate`. A test asserts exactly that (`test_execute_action_is_only_reachable_through_the_gate`),
   and `execute_action` refuses to run if the decision is not `approved`.

Resuming is one call with the decision:

```python
agent.resume(thread_id, "approved", approver="ops-lead", note="verified with the customer")
# or
POST /tickets/{thread_id}/approval  {"decision": "approved", "approver": "ops-lead"}
```

Three things the gate deliberately does **not** do:

* It does not stage an action it cannot justify. An ineligible refund, an expired
  cancellation window and a gift card stop at `draft_response` with the policy
  explanation, so the queue only sees decisions a human can actually make.
* It does not guess which order to act on. If the customer says "the last one" and the
  account has three orders, the agent asks which one and stages nothing.
* It does not treat a rejection as an error. The customer gets a plain explanation,
  the order is untouched, and the thread stays open for more context.

## Tools

Six LangChain tools (`langchain_core.tools.StructuredTool`, JSON schema attached, so
they can also be bound to a model with `llm.bind_tools(ALL_TOOLS)`):

| Tool | Kind | Returns |
| --- | --- | --- |
| `order_lookup` | read | Order, customer, `matched_by` (id / item match / latest), orders on the account |
| `refund_eligibility` | read | Eligible, amount, reason code, explanation, policy refs, `requires_approval` |
| `kb_search` | read | Ranked articles with id, title, score, snippet |
| `create_escalation` | write (safe) | Escalation id, queue, SLA hours |
| `issue_refund` | **irreversible** | Refund record |
| `cancel_order` | **irreversible** | Cancellation record |

The policy engine is data, not prose: `data/refund_policy.json` holds the 30-day
refund window, the 15-day opened-item window with a 10% restocking fee, the 12-hour
cancellation window, the non-refundable categories and `approval_threshold_usd: 0`
(no action is ever auto-approved).

## Memory

* **Within a thread:** a checkpointer keyed by `thread_id` keeps messages, the
  resolved order and the pending action. Turn two of `"Where is my order ORD-1004?"`
  then `"Can I get a refund for it?"` resolves "it" to ORD-1004 without asking again.
* **Across threads:** `CustomerMemory` keeps a small per-customer profile (contact
  count, last intent, last thread) in `var/customer_memory.json`. It is advisory
  context for the reply and never an input to eligibility or routing.
* **Across processes:** SQLite is the default checkpointer, so a staged ticket survives
  a restart. `SUPPORT_AGENT_CHECKPOINTER=memory` keeps everything in process (what the
  tests and the eval suite use).

## Models: free tier, or none at all

| `SUPPORT_AGENT_PROVIDER` | Needs | Notes |
| --- | --- | --- |
| `auto` (default) | nothing | Picks the first provider whose key is set, else stub |
| `stub` | nothing | Deterministic rules and templates, no network |
| `groq` | `GROQ_API_KEY` | Free tier, OpenAI-compatible chat completions |
| `gemini` | `GEMINI_API_KEY` or `GOOGLE_API_KEY` | Google AI Studio free tier |
| `openai` | `OPENAI_API_KEY`, optional `OPENAI_BASE_URL` | Also covers Together, vLLM, Ollama at `http://localhost:11434/v1` |

No key is ever written into the repo: `.env` is gitignored and `.env.example` lists
the variables. One failed call disables the provider for the process and the graph
continues in stub mode, so a rate limit degrades the demo instead of breaking a
ticket.

## How to run

```bash
pip install -r requirements.txt        # or: make install

# CLI: one ticket, then approve the staged action
python -m support_agent.cli ticket --message "I want a refund for ORD-1007, the lamp arrived damaged."
python -m support_agent.cli approve --thread <thread-id> --decision approved --approver ops-lead

# CLI: interactive multi-turn session (prompts you to approve staged actions)
python -m support_agent.cli chat --thread local

# API
uvicorn support_agent.api:app --port 8000
curl -s localhost:8000/tickets -H 'content-type: application/json' \
  -d '{"message":"I was charged twice for ORD-1001","thread_id":"demo"}'
curl -s localhost:8000/tickets/demo/approval -H 'content-type: application/json' \
  -d '{"decision":"approved","approver":"ops-lead"}'

# Eval suite and tests
python evals/run_evals.py
python -m pytest tests -q
```

`make test`, `make eval`, `make chat`, `make api` wrap the same commands.

Useful flags: `ticket --json` prints the whole turn result (intent, tool calls, tool
results, pending action, reply). `run_evals.py --markdown` regenerates the table
below, `--json` emits machine-readable results, `--strict` exits non-zero if any case
fails.

## Eval results

30 cases, each with the intent, the exact ordered tool calls, the expected status and
(where relevant) the resolved order. The runner also checks the gate directly: that
the run really parked at `awaiting_approval`, that no irreversible tool ran before the
decision, and that an approved case actually executed it.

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

Reproduce with `python evals/run_evals.py`; the table is the output of
`python evals/run_evals.py --markdown`. The clock is frozen at
`2026-12-13T10:00:00+05:30` and each run uses a throwaway state directory, so refund
windows, cancellation windows and checkpoints are identical on every machine and
refunds issued during a run never leak into the fixtures.

### What this number does and does not mean

It is 100% in **stub mode**, which measures the deterministic rule classifier and the
policy engine against the cases in `evals/cases.jsonl`. Those rules and those cases
were written in the same session, so this is a regression suite, not a
generalisation benchmark: it will catch a broken route, a reordered tool call or a
gate that stops holding, and it says nothing about how a model would label a ticket it
has never seen. With a provider key set, the same script scores the model's triage
and reply instead, and that number is the one worth quoting for model quality.

Two cases are worth reading closely because they encode judgement, not keyword
matching: `c27` (a refund request that also says "escalate this" goes to a human,
because the customer asked for one) and `c13` (an ambiguous order on a three-order
account must ask rather than refund the latest order).

## Tests

100 tests, no network, no key:

| File | Covers |
| --- | --- |
| `tests/test_routing.py` | 27 triage cases, entity extraction, condition inference, and every conditional edge function |
| `tests/test_tools.py` | Order resolution paths, the full refund/credit/cancellation policy matrix, KB ranking, escalation |
| `tests/test_approval_gate.py` | Staging does not execute, approval executes once, rejection leaves the order alone, the gate is the only way in |
| `tests/test_memory.py` | Cross-turn order resolution, thread isolation, history, customer memory |
| `tests/test_api.py` | Health, tools, the ticket/approval round trip, 409 and 404 paths |
| `tests/test_llm.py` | Both LLM wire formats against a local stub server, and the degrade-to-stub path |

```bash
$ python -m pytest tests -q
100 passed
```

## Layout

```
langgraph-support-agent/
├── support_agent/
│   ├── graph.py        state graph, conditional edges, mermaid export
│   ├── nodes.py        ingest, triage, tools, gate, execute, escalate, reply
│   ├── state.py        SupportState, intent sets
│   ├── triage.py       rule classifier, entity and condition extraction, LLM triage
│   ├── llm.py          provider adapter (groq / gemini / openai-compatible)
│   ├── memory.py       checkpointer factory, customer memory
│   ├── service.py      SupportAgent: turns, resume, history
│   ├── api.py          FastAPI service
│   ├── cli.py          argparse CLI
│   └── tools/          the six tools plus the fixture-backed store
├── data/               orders, customers, refund policy, knowledge base
├── evals/              cases.jsonl (30 cases) and run_evals.py
├── tests/              100 tests
├── var/                runtime state (gitignored): checkpoints, customer memory
├── requirements.txt
└── Makefile
```

## Design notes and limits

* **The backend is fixtures.** `tools/store.py` loads JSON and keeps refunds in an
  in-process overlay so a demo never rewrites its own data. Swap `SupportStore` for
  your OMS and payment ledger; nothing else changes.
* **The duplicate-charge check is a stand-in.** `refund_eligibility(kind="credit")`
  credits the order total. A real implementation would read two settled entries from
  the payment ledger, which is why an out-of-window dispute escalates to billing
  instead of resolving.
* **SQLite is fine for one process.** The checkpointer is safe for the CLI and a single
  uvicorn worker. Several workers need a shared saver (Postgres) before you trust
  concurrent writes to the same thread.
* **Triage thresholds are tuned to this catalogue.** The rule scorer is a fallback, not
  a classifier to scale; adding intents means adding cases to `evals/cases.jsonl`
  first.
* **The reply text is templated in stub mode.** It is grounded in tool results and
  cites articles, but it is not a model. Set a key to see model-written replies over
  the same grounded facts.
