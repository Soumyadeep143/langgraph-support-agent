"""The provider chain: Gemini first, Groq on a provider fault, no silent fallthrough.

A local stub server answers both wire formats, so the chain is exercised end to
end without a key or the network. Each test states which provider fails and how.
"""
from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

GEMINI_TEXT = "gemini says hello"
GROQ_TEXT = "groq says hello"


class _Handler(BaseHTTPRequestHandler):
    status: dict[str, int] = {}
    calls: list[str] = []

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        provider = "gemini" if "generateContent" in self.path else "groq"
        type(self).calls.append(provider)
        status = type(self).status.get(provider, 200)
        if status >= 400:
            body = {"error": {"message": f"{provider} failed with {status}"}}
        elif provider == "gemini":
            body = {"candidates": [{"content": {"parts": [{"text": GEMINI_TEXT}]}}]}
        else:
            body = {"choices": [{"message": {"content": GROQ_TEXT}}]}
        encoded = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, *args: Any) -> None:
        return


@contextmanager
def stub(status: dict[str, int] | None = None) -> Iterator[tuple[str, list[str]]]:
    _Handler.status = status or {}
    _Handler.calls = []
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", _Handler.calls
    finally:
        server.shutdown()
        server.server_close()


def _client(monkeypatch: pytest.MonkeyPatch, base: str):
    monkeypatch.delenv("SUPPORT_AGENT_PROVIDER", raising=False)
    monkeypatch.delenv("SUPPORT_AGENT_MODEL", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("GEMINI_BASE_URL", f"{base}/v1beta")
    monkeypatch.setenv("GROQ_BASE_URL", f"{base}/openai/v1")
    from support_agent.llm import LLMClient

    return LLMClient()


def test_gemini_answers_and_groq_is_not_called(monkeypatch: pytest.MonkeyPatch) -> None:
    with stub() as (base, calls):
        client = _client(monkeypatch, base)
        assert [s.provider for s in client.chain] == ["gemini", "groq"]
        assert client.complete_text("system", "user") == GEMINI_TEXT
        assert calls == ["gemini"]
        described = client.describe()
        assert described["provider"] == "gemini" and described["available"] is True
        assert [entry["provider"] for entry in described["chain"]] == ["gemini", "groq"]


@pytest.mark.parametrize("status", [429, 500, 403])
def test_provider_fault_falls_through_to_groq(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    with stub({"gemini": status}) as (base, calls):
        client = _client(monkeypatch, base)
        assert client.complete_text("system", "user") == GROQ_TEXT
        assert calls == ["gemini", "groq"]
        described = client.describe()
        assert described["provider"] == "groq", "health must name the provider that answered"
        chain = {entry["provider"]: entry for entry in described["chain"]}
        assert chain["gemini"]["healthy"] is False
        assert str(status) in (chain["gemini"]["last_error"] or "")
        assert chain["groq"]["healthy"] is True
        assert [a["provider"] for a in client.attempts] == ["gemini", "groq"]


def test_unhealthy_provider_is_skipped_on_the_next_request(monkeypatch: pytest.MonkeyPatch) -> None:
    with stub({"gemini": 429}) as (base, calls):
        client = _client(monkeypatch, base)
        assert client.complete_text("system", "user") == GROQ_TEXT
        assert client.complete_text("system", "user") == GROQ_TEXT
        assert calls == ["gemini", "groq", "groq"], "a provider in cooldown must not be tried again"


def test_every_provider_failing_is_visible_not_silent(monkeypatch: pytest.MonkeyPatch) -> None:
    with stub({"gemini": 500, "groq": 429}) as (base, calls):
        client = _client(monkeypatch, base)
        assert client.complete_text("system", "user") is None
        assert calls == ["gemini", "groq"]
        described = client.describe()
        assert described["available"] is False
        assert described["status"].startswith("degraded to rules")
        errors = [entry["last_error"] for entry in described["chain"]]
        assert all(errors), errors
        assert "500" in described["chain"][0]["last_error"]
        assert "429" in described["chain"][1]["last_error"]


def test_our_own_bad_request_does_not_fall_through(monkeypatch: pytest.MonkeyPatch) -> None:
    with stub({"gemini": 400}) as (base, calls):
        client = _client(monkeypatch, base)
        assert client.complete_text("system", "user") is None
        assert calls == ["gemini"], "a malformed request must not be retried on the next provider"


def test_health_reports_the_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    with stub() as (base, _calls):
        _client(monkeypatch, base)
        from support_agent.config import settings_summary

        summary = settings_summary()
        assert summary["provider_chain"] == ["gemini", "groq"]
        assert summary["llm_enabled"] is True
        assert summary["provider"] == "gemini"
        assert {entry["provider"] for entry in summary["llm_providers"]} == {"gemini", "groq"}
