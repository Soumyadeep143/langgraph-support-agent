#!/usr/bin/env python3
"""Run the 30-case eval set against the graph and print pass rates.

Each case is a ticket (or a short multi-turn conversation) with the routing and
tool calls a support lead would expect. The runner checks:

  intent   final triage label matches
  tools    exact ordered list of tool calls matches
  status   final status matches (resolved / escalated / awaiting_approval)
  gate     the run really parked at the human approval gate, no irreversible
           tool ran before the decision, and an approved case executed it
  order    the resolved order id matches
  cit      the reply cites at least one knowledge-base article

A case passes when every check it declares passes.

    python evals/run_evals.py                # full table + summary
    python evals/run_evals.py --markdown     # markdown table for the README
    python evals/run_evals.py --json         # machine-readable results
    python evals/run_evals.py --limit 5      # first N cases

The clock is frozen (SUPPORT_AGENT_NOW) and each run uses a throwaway state
directory, so refund windows, cancellation windows and checkpoints are identical
on every machine. Refunds issued during a run never leak into the fixtures.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from support_agent.service import SupportAgent, TurnResult

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CASES = Path(__file__).resolve().parent / "cases.jsonl"
FROZEN_NOW = "2026-12-13T10:00:00+05:30"
IRREVERSIBLE = {"issue_refund", "cancel_order"}


def prepare_environment(state_dir: str) -> None:
    """Set everything the package reads at import time."""
    os.environ.setdefault("SUPPORT_AGENT_NOW", FROZEN_NOW)
    os.environ["SUPPORT_AGENT_STATE_DIR"] = state_dir
    os.environ.setdefault("SUPPORT_AGENT_CHECKPOINTER", "memory")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))


def load_cases(path: Path, limit: int | None = None) -> list[dict[str, Any]]:
    cases = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                cases.append(json.loads(line))
    return cases[:limit] if limit else cases


def run_case(agent: SupportAgent, case: dict[str, Any]) -> dict[str, Any]:
    from support_agent.tools.store import reset_store

    reset_store()  # every case starts from the fixture data
    thread_id = f"eval-{case['id']}"
    result: TurnResult | None = None
    for turn in case["turns"]:
        result = agent.handle_message(thread_id, turn, case.get("customer_email"))
    if result is None:
        raise ValueError(f"case {case['id']} has no turns")

    gate_observed = result.status == "awaiting_approval"
    pre_decision_tools = list(result.tools_called)
    approved = case.get("approve")

    if gate_observed and approved:
        result = agent.resume(
            thread_id,
            approved,
            approver="eval-reviewer",
            note=case.get("reject_note", "eval rejection"),
        )

    expect = case["expect"]
    checks: dict[str, bool] = {"intent": result.intent == expect["intent"]}
    if "tools" in expect:
        checks["tools"] = result.tools_called == expect["tools"]
    if "status" in expect:
        checks["status"] = result.status == expect["status"]
    if "order_id" in expect:
        checks["order"] = result.order_id == expect["order_id"]
    if expect.get("kb_citation"):
        checks["cit"] = bool(result.kb_citations)
    if gate_observed or approved:
        gate_ok = gate_observed and not (set(pre_decision_tools) & IRREVERSIBLE)
        if approved == "approved":
            gate_ok = gate_ok and bool(set(result.tools_called) & IRREVERSIBLE)
        elif approved == "rejected":
            gate_ok = gate_ok and not (set(result.tools_called) & IRREVERSIBLE)
        checks["gate"] = gate_ok

    return {
        "id": case["id"],
        "note": case.get("note", ""),
        "turns": case["turns"],
        "expect": expect,
        "approve": approved,
        "checks": checks,
        "passed": all(checks.values()),
        "actual": {
            "intent": result.intent,
            "confidence": result.confidence,
            "tools": result.tools_called,
            "status": result.status,
            "order_id": result.order_id,
            "kb_citations": result.kb_citations,
            "response": result.response,
            "pending_action": result.pending_action,
            "approval": result.approval,
        },
    }


def summarise(results: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(results)
    passed = sum(1 for item in results if item["passed"])
    per_check: dict[str, list[int]] = {}
    for item in results:
        for name, ok in item["checks"].items():
            bucket = per_check.setdefault(name, [0, 0])
            bucket[1] += 1
            bucket[0] += 1 if ok else 0
    return {
        "cases": total,
        "passed": passed,
        "failed": total - passed,
        "overall_pass_rate": round(passed / total, 4) if total else 0.0,
        "per_check": {
            name: {"passed": value[0], "total": value[1], "rate": round(value[0] / value[1], 4)}
            for name, value in per_check.items()
        },
    }


def print_table(
    results: list[dict[str, Any]], summary: dict[str, Any], provider: str, clock: str
) -> None:
    print("LangGraph support-triage agent - eval suite")
    print(f"provider: {provider}   frozen clock: {clock}   cases: {summary['cases']}\n")
    header = f"{'id':<5} {'scenario':<44} {'intent':<6} {'tools':<5} {'status':<6} {'gate':<4} {'order':<5} {'cit':<3} result"
    print(header)
    print("-" * len(header))
    for item in results:
        checks = item["checks"]
        cells = []
        for name in ("intent", "tools", "status", "gate", "order", "cit"):
            cells.append(("ok" if checks[name] else "FAIL") if name in checks else "-")
        note = item["note"][:44]
        print(
            f"{item['id']:<5} {note:<44} {cells[0]:<6} {cells[1]:<5} {cells[2]:<6} "
            f"{cells[3]:<4} {cells[4]:<5} {cells[5]:<3} {'PASS' if item['passed'] else 'FAIL'}"
        )
    print()
    for item in results:
        if item["passed"]:
            continue
        actual = item["actual"]
        print(f"{item['id']} FAILED - {item['note']}")
        for name, ok in item["checks"].items():
            if ok:
                continue
            expected = item["expect"].get(name if name != "order" else "order_id", "n/a")
            got = actual.get("order_id" if name == "order" else name, "n/a")
            print(f"    {name}: expected {expected!r}, got {got!r}")
        print(f"    reply: {actual['response'][:220]}")
    print()
    print(
        f"Per-case pass rate: {summary['passed']}/{summary['cases']} "
        f"({summary['overall_pass_rate'] * 100:.1f}%)"
    )
    for name in ("intent", "tools", "status", "gate", "order", "cit"):
        if name in summary["per_check"]:
            entry = summary["per_check"][name]
            print(f"  {name:<7} {entry['passed']}/{entry['total']} ({entry['rate'] * 100:.1f}%)")
    print(
        f"Overall pass rate: {summary['passed']}/{summary['cases']} cases "
        f"({summary['overall_pass_rate'] * 100:.1f}%)"
    )


def print_markdown(results: list[dict[str, Any]], summary: dict[str, Any]) -> None:
    print("| # | Case | Ticket (trimmed) | Expected route | Expected tools | Gate | Result |")
    print("|---|------|------------------|----------------|----------------|------|--------|")
    for item in results:
        expect = item["expect"]
        ticket = item["turns"][-1].replace("|", "/")
        if len(ticket) > 78:
            ticket = ticket[:75] + "..."
        tools = ", ".join(f"`{tool}`" for tool in expect.get("tools", []))
        gate = item["approve"] or ("staged" if item["checks"].get("gate") else "no")
        verdict = "PASS" if item["passed"] else "**FAIL**"
        print(
            f"| {item['id']} | {item['note']} | {ticket} | `{expect['intent']}` | {tools} "
            f"| {gate} | {verdict} |"
        )
    print()
    print(
        f"**{summary['passed']}/{summary['cases']} cases pass "
        f"({summary['overall_pass_rate'] * 100:.1f}%).** Per check: "
        + ", ".join(
            f"{name} {entry['passed']}/{entry['total']}"
            for name, entry in summary["per_check"].items()
        )
        + "."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the support-agent eval suite")
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--json", action="store_true", help="machine-readable results")
    parser.add_argument("--markdown", action="store_true", help="markdown table for the README")
    parser.add_argument("--strict", action="store_true", help="exit 1 if any case fails")
    parser.add_argument(
        "--log-level",
        default="WARNING",
        help="log level for the agent's JSON logs on stderr (default WARNING keeps the report clean)",
    )
    args = parser.parse_args(argv)

    prepare_environment(tempfile.mkdtemp(prefix="support-eval-"))

    from support_agent.config import llm_settings, now
    from support_agent.logging import configure_logging
    from support_agent.service import SupportAgent

    configure_logging(args.log_level)

    cases = load_cases(Path(args.cases), args.limit)
    agent = SupportAgent()
    results = []
    for case in cases:
        try:
            results.append(run_case(agent, case))
        except Exception as exc:  # noqa: BLE001 - a crash is a failed case, not a crashed suite
            results.append(
                {
                    "id": case["id"],
                    "note": case.get("note", ""),
                    "turns": case["turns"],
                    "expect": case["expect"],
                    "approve": case.get("approve"),
                    "checks": {"intent": False},
                    "passed": False,
                    "actual": {
                        "response": f"ERROR {type(exc).__name__}: {exc}",
                        "intent": "",
                        "tools": [],
                        "status": "",
                        "order_id": None,
                        "kb_citations": [],
                    },
                }
            )
    summary = summarise(results)
    settings = llm_settings()
    provider = f"{settings.provider}:{settings.model}"

    if args.json:
        print(
            json.dumps(
                {
                    "provider": provider,
                    "frozen_now": now().isoformat(),
                    "summary": summary,
                    "results": [
                        {
                            key: item[key]
                            for key in (
                                "id",
                                "note",
                                "turns",
                                "expect",
                                "approve",
                                "checks",
                                "passed",
                            )
                        }
                        | {"actual": {k: v for k, v in item["actual"].items() if k != "response"}}
                        for item in results
                    ],
                },
                indent=2,
            )
        )
    elif args.markdown:
        print_markdown(results, summary)
    else:
        print_table(results, summary, provider, now().isoformat())

    if args.strict and summary["failed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
