"""Simulated versus live tools, and the rule that a refund is never claimed unconfirmed.

The default mode is simulated: a refund writes a local record and the result says
so. Live mode talks to a provider and only reports success when the provider
returns a confirmation reference. A live deployment with no provider refuses the
action instead of inventing one.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from support_agent.tools.actions import issue_refund


@pytest.fixture(autouse=True)
def clean_mode(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("SUPPORT_AGENT_TOOL_MODE", raising=False)
    monkeypatch.delenv("SUPPORT_AGENT_REFUND_PROVIDER_URL", raising=False)
    monkeypatch.delenv("SUPPORT_AGENT_REFUND_PROVIDER_KEY", raising=False)
    yield


def _stub_provider(response_body: dict[str, Any], status: int = 200) -> tuple[str, HTTPServer]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - the name http.server calls
            length = int(self.headers.get("content-length", "0"))
            self.rfile.read(length)
            body = json.dumps(response_body).encode("utf-8")
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:  # silence the test output
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return f"http://127.0.0.1:{server.server_port}/refunds", server


def test_simulated_mode_never_claims_a_provider_confirmed_it() -> None:
    result = issue_refund.invoke(
        {"order_id": "ORD-1001", "amount": 89.0, "reason": "damaged", "approver": "ops"}
    )
    assert result["simulated"] is True
    assert result["provider_confirmed"] is False
    assert result["mode"] == "simulated"
    assert "no money moved" in result["message"]


def test_live_mode_without_a_provider_refuses_instead_of_claiming_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_TOOL_MODE", "live")
    with pytest.raises(RuntimeError) as excinfo:
        issue_refund.invoke({"order_id": "ORD-1001", "amount": 89.0, "reason": "damaged"})
    assert "no refund provider is configured" in str(excinfo.value)


def test_live_mode_reports_success_only_with_a_provider_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url, server = _stub_provider({"id": "re_provider_123", "status": "succeeded"})
    try:
        monkeypatch.setenv("SUPPORT_AGENT_TOOL_MODE", "live")
        monkeypatch.setenv("SUPPORT_AGENT_REFUND_PROVIDER_URL", url)
        monkeypatch.setenv("SUPPORT_AGENT_REFUND_PROVIDER_KEY", "test-key")
        result = issue_refund.invoke(
            {"order_id": "ORD-1001", "amount": 89.0, "reason": "damaged", "approver": "ops"}
        )
    finally:
        server.shutdown()

    assert result["provider_confirmed"] is True
    assert result["simulated"] is False
    assert result["refund"]["provider_reference"] == "re_provider_123"
    assert "confirmed by the payment provider" in result["message"]


def test_live_mode_refuses_a_provider_answer_without_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url, server = _stub_provider({"status": "pending"})
    try:
        monkeypatch.setenv("SUPPORT_AGENT_TOOL_MODE", "live")
        monkeypatch.setenv("SUPPORT_AGENT_REFUND_PROVIDER_URL", url)
        monkeypatch.setenv("SUPPORT_AGENT_REFUND_PROVIDER_KEY", "test-key")
        with pytest.raises(RuntimeError) as excinfo:
            issue_refund.invoke({"order_id": "ORD-1001", "amount": 89.0, "reason": "damaged"})
    finally:
        server.shutdown()
    assert "without a confirmation" in str(excinfo.value)


def test_live_mode_refuses_when_the_provider_cannot_be_reached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_TOOL_MODE", "live")
    monkeypatch.setenv("SUPPORT_AGENT_REFUND_PROVIDER_URL", "http://127.0.0.1:1/refunds")
    monkeypatch.setenv("SUPPORT_AGENT_REFUND_PROVIDER_KEY", "test-key")
    with pytest.raises(RuntimeError) as excinfo:
        issue_refund.invoke({"order_id": "ORD-1001", "amount": 89.0, "reason": "damaged"})
    assert "did not confirm" in str(excinfo.value)


def test_health_reports_the_tool_mode_and_provider_state() -> None:
    from fastapi.testclient import TestClient

    from support_agent.api import app

    body = TestClient(app).get("/health").json()
    assert body["tool_mode"] == "simulated"
    assert body["refund_provider_configured"] is False
    assert body["tools_kind"] == "simulated"
