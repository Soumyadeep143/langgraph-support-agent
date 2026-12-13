"""The CLI, exercised through main() instead of a subprocess."""

from __future__ import annotations

import json
import sys
from typing import Any

import pytest
from pytest import CaptureFixture, MonkeyPatch

from support_agent.cli import main

REFUND_TICKET = "I want a refund for ORD-1007, the lamp arrived damaged."


def test_ticket_prints_intent_status_and_tools(capsys: CaptureFixture[str]) -> None:
    assert main(["ticket", "--thread", "cli-1", "--message", "Where is my order ORD-1003?"]) == 0
    out = capsys.readouterr().out
    assert "intent      : order_status" in out
    assert "status      : resolved" in out
    assert "order_lookup" in out


def test_ticket_json_emits_the_whole_turn(capsys: CaptureFixture[str]) -> None:
    args = ["ticket", "--thread", "cli-2", "--message", "Where is my order ORD-1003?", "--json"]
    assert main(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["thread_id"] == "cli-2"
    assert payload["intent"] == "order_status"
    assert payload["tools_called"] == ["order_lookup"]


def test_ticket_without_a_thread_id_creates_one(capsys: CaptureFixture[str]) -> None:
    assert main(["ticket", "--message", "Where is my order ORD-1003?"]) == 0
    assert "[thread t-" in capsys.readouterr().out


def test_staged_action_prints_an_approval_hint(capsys: CaptureFixture[str]) -> None:
    assert main(["ticket", "--thread", "cli-3", "--message", REFUND_TICKET]) == 0
    out = capsys.readouterr().out
    assert "awaiting_approval" in out
    assert "NOT executed" in out
    assert "cli approve --thread cli-3" in out


def test_auto_approve_executes_the_refund(capsys: CaptureFixture[str]) -> None:
    args = ["ticket", "--thread", "cli-4", "--message", REFUND_TICKET, "--auto-approve"]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "auto-approving" in out
    assert "issue_refund" in out
    assert "action      :" in out


def test_approve_without_a_pending_action_exits_two(capsys: CaptureFixture[str]) -> None:
    main(["ticket", "--thread", "cli-5", "--message", "Where is my order ORD-1001?"])
    capsys.readouterr()
    assert main(["approve", "--thread", "cli-5", "--decision", "approved"]) == 2
    assert "no action waiting" in capsys.readouterr().err


def test_approve_rejected_reports_the_decision(capsys: CaptureFixture[str]) -> None:
    main(["ticket", "--thread", "cli-6", "--message", REFUND_TICKET])
    capsys.readouterr()
    args = ["approve", "--thread", "cli-6", "--decision", "rejected", "--note", "outside policy"]
    assert main(args) == 0
    assert "did not approve" in capsys.readouterr().out


def test_history_lists_both_sides_and_rejects_unknown_threads(
    capsys: CaptureFixture[str],
) -> None:
    main(["ticket", "--thread", "cli-7", "--message", "Where is my order ORD-1001?"])
    capsys.readouterr()
    assert main(["history", "--thread", "cli-7"]) == 0
    out = capsys.readouterr().out
    assert "customer:" in out
    assert "agent:" in out
    assert main(["history", "--thread", "nope"]) == 2
    assert "not found" in capsys.readouterr().err


def test_history_json(capsys: CaptureFixture[str]) -> None:
    main(["ticket", "--thread", "cli-8", "--message", "Where is my order ORD-1001?"])
    capsys.readouterr()
    assert main(["history", "--thread", "cli-8", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["thread_id"] == "cli-8"
    assert payload["history"][0]["role"] == "customer"


def test_tools_lists_the_registry(capsys: CaptureFixture[str]) -> None:
    assert main(["tools"]) == 0
    out = capsys.readouterr().out
    assert "issue_refund" in out
    assert "kb_search" in out


def test_chat_runs_a_turn_then_an_approval(
    monkeypatch: MonkeyPatch, capsys: CaptureFixture[str]
) -> None:
    replies = iter([REFUND_TICKET, "y", "quit"])
    monkeypatch.setattr("builtins.input", lambda *_: next(replies))
    assert main(["chat", "--thread", "cli-chat"]) == 0
    out = capsys.readouterr().out
    assert "awaiting_approval" in out
    assert "Approved, and done" in out


def test_chat_quits_on_end_of_input(monkeypatch: MonkeyPatch, capsys: CaptureFixture[str]) -> None:
    def raise_eof(*_: Any) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", raise_eof)
    assert main(["chat", "--thread", "cli-chat-2"]) == 0
    assert "Support triage agent" in capsys.readouterr().out


def test_serve_delegates_to_uvicorn(monkeypatch: MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class FakeUvicorn:
        @staticmethod
        def run(app: str, **kwargs: Any) -> None:
            captured.update({"app": app, **kwargs})

    monkeypatch.setitem(sys.modules, "uvicorn", FakeUvicorn)
    assert main(["serve", "--host", "0.0.0.0", "--port", "9999"]) == 0
    assert captured["app"] == "support_agent.api:app"
    assert captured["port"] == 9999
    assert captured["host"] == "0.0.0.0"


def test_version_flag_exits_cleanly() -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
