"""Command line interface.

python -m support_agent.cli ticket --message "I was charged twice for ORD-1001"
python -m support_agent.cli approve --thread <id> --decision approved --approver ops-lead
python -m support_agent.cli chat --thread local
python -m support_agent.cli history --thread <id>
python -m support_agent.cli tools
python -m support_agent.cli serve --port 8000
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import __version__
from .config import settings_summary
from .service import NoPendingApproval, SupportAgent, get_agent
from .tools import ALL_TOOLS


def _print_result(result: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result.as_dict(), indent=2))
        return
    print(f"\n[thread {result.thread_id}] turn {result.turn}")
    print(f"  intent      : {result.intent} ({result.confidence:.2f}, {result.triage_source})")
    print(f"  status      : {result.status}")
    print(f"  tools       : {', '.join(result.tools_called) or '-'}")
    if result.order_id:
        print(f"  order       : {result.order_id}")
    if result.pending_action and result.status == "awaiting_approval":
        action = result.pending_action
        print(
            f"  pending     : {action.get('type')} {action.get('amount')} "
            f"{action.get('currency')} on {action.get('order_id')} "
            f"({action.get('reason_code')}) - NOT executed"
        )
    if result.action_result:
        print(f"  action      : {result.action_result.get('message', result.action_result)}")
    if result.escalation:
        print(
            f"  escalation  : {result.escalation.get('escalation_id')} -> {result.escalation.get('queue')}"
        )
    print("\nagent>")
    for paragraph in result.response.split("\n\n"):
        print(f"  {paragraph}")
    if result.status == "awaiting_approval":
        print(
            f"\nNothing has been executed. Approve or reject with:\n"
            f"  python -m support_agent.cli approve --thread {result.thread_id} "
            f"--decision approved --approver <your name>"
        )
    print()


def cmd_ticket(args: argparse.Namespace) -> int:
    agent = get_agent()
    result = agent.handle_message(args.thread, args.message, args.email)
    _print_result(result, args.json)
    if args.auto_approve and result.status == "awaiting_approval":
        print("[demo] auto-approving as 'demo-reviewer' (simulated human reviewer)\n")
        result = agent.resume(result.thread_id, "approved", approver="demo-reviewer")
        _print_result(result, args.json)
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    agent = get_agent()
    try:
        result = agent.resume(args.thread, args.decision, args.approver, args.note)
    except NoPendingApproval as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    _print_result(result, args.json)
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    agent = get_agent()
    summary = agent.state_summary(args.thread)
    if not summary.get("found"):
        print(f"error: thread {args.thread!r} not found", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(summary, indent=2))
        return 0
    print(f"thread {args.thread}: intent={summary.get('intent')} status={summary.get('status')}")
    for message in summary.get("history", []):
        print(f"  {message['role']:>8}: {message['content'][:300]}")
    return 0


def cmd_tools(_: argparse.Namespace) -> int:
    for tool in ALL_TOOLS:
        print(f"- {tool.name}: {(tool.description or '').strip().splitlines()[0]}")
    return 0


def cmd_chat(args: argparse.Namespace) -> int:
    agent = get_agent()
    print(
        f"Support triage agent v{__version__} - thread '{args.thread}'. Ctrl-D or 'quit' to exit."
    )
    print(json.dumps(settings_summary(), indent=2))
    while True:
        try:
            message = input("\ncustomer> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not message:
            continue
        if message.lower() in {"quit", "exit"}:
            return 0
        result = agent.handle_message(args.thread, message)
        _print_result(result, False)
        while result.status == "awaiting_approval":
            try:
                answer = input("approve this action? [y/N] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            decision = "approved" if answer in {"y", "yes"} else "rejected"
            result = agent.resume(args.thread, decision, approver="local-reviewer")
            _print_result(result, False)


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("support_agent.api:app", host=args.host, port=args.port, reload=args.reload)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="support-agent", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    ticket = sub.add_parser("ticket", help="send one customer message")
    ticket.add_argument("--message", required=True)
    ticket.add_argument("--thread", default=None, help="conversation id (new thread when omitted)")
    ticket.add_argument("--email", default=None, help="customer email")
    ticket.add_argument("--json", action="store_true", help="print the full result as JSON")
    ticket.add_argument(
        "--auto-approve",
        action="store_true",
        help="demo only: approve a staged action immediately as a simulated reviewer",
    )
    ticket.set_defaults(func=cmd_ticket)

    approve = sub.add_parser("approve", help="approve or reject a staged action")
    approve.add_argument("--thread", required=True)
    approve.add_argument("--decision", choices=["approved", "rejected"], required=True)
    approve.add_argument("--approver", default="cli-reviewer")
    approve.add_argument("--note", default=None)
    approve.add_argument("--json", action="store_true")
    approve.set_defaults(func=cmd_approve)

    history = sub.add_parser("history", help="show a thread's state and messages")
    history.add_argument("--thread", required=True)
    history.add_argument("--json", action="store_true")
    history.set_defaults(func=cmd_history)

    chat = sub.add_parser("chat", help="interactive multi-turn session")
    chat.add_argument("--thread", default="local")
    chat.set_defaults(func=cmd_chat)

    tools_cmd = sub.add_parser("tools", help="list the tool registry")
    tools_cmd.set_defaults(func=cmd_tools)

    serve = sub.add_parser("serve", help="run the FastAPI service")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")
    serve.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "thread", None) is None and args.command == "ticket":
        args.thread = SupportAgent.new_thread_id()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
