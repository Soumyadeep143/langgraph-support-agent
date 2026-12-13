"""LLM mode, exercised against a local stub server (no key, no network).

The adapter speaks two wire formats. Both are tested here against a throwaway
HTTP server, so the "bring your own free-tier key" path is verified end to end:
triage by LLM, reply writing by LLM, and the graceful degrade to the
deterministic path when the provider fails.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

TRIAGE_JSON = {
    "intent": "refund_request",
    "confidence": 0.91,
    "urgency": "normal",
    "sentiment": "neutral",
    "rationale": "stub server triage",
}
REPLY_TEXT = "Stubbed LLM reply from the local test server."


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8")
        payload = json.loads(raw or "{}")
        system = self._system_prompt(payload)
        content = json.dumps(TRIAGE_JSON) if "triage stage" in system else REPLY_TEXT
        body: dict[str, Any]
        if "candidates" in self.path or "generateContent" in self.path:
            body = {"candidates": [{"content": {"parts": [{"text": content}]}}]}
        else:
            body = {"choices": [{"message": {"content": content}}]}
        encoded = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    @staticmethod
    def _system_prompt(payload: dict[str, Any]) -> str:
        if "messages" in payload:
            return str(payload["messages"][0]["content"])
        parts = payload.get("systemInstruction", {}).get("parts", [{}])
        return str(parts[0].get("text", ""))

    def log_message(self, *args: Any) -> None:  # keep pytest output clean
        return


@contextmanager
def stub_server() -> Iterator[str]:
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def openai_provider(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    with stub_server() as base:
        monkeypatch.setenv("SUPPORT_AGENT_PROVIDER", "openai")
        monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")
        monkeypatch.setenv("OPENAI_BASE_URL", f"{base}/v1")
        from support_agent.llm import reset_client

        reset_client()
        yield
        reset_client()


@pytest.fixture()
def gemini_provider(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    with stub_server() as base:
        monkeypatch.setenv("SUPPORT_AGENT_PROVIDER", "gemini")
        monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
        monkeypatch.setenv("GEMINI_BASE_URL", f"{base}/v1beta")
        from support_agent.llm import reset_client

        reset_client()
        yield
        reset_client()


def test_openai_compatible_provider_triages_by_llm(openai_provider: None) -> None:
    from support_agent.config import llm_settings
    from support_agent.llm import LLMClient
    from support_agent.triage import triage

    client = LLMClient(llm_settings())
    assert client.available is True
    result = triage("please make it right", client)
    assert result.source == "llm"
    assert result.intent == "refund_request"
    assert result.confidence == 0.91


def test_gemini_provider_triages_by_llm(gemini_provider: None) -> None:
    from support_agent.config import llm_settings
    from support_agent.llm import LLMClient
    from support_agent.triage import triage

    client = LLMClient(llm_settings())
    assert client.settings.provider == "gemini"
    result = triage("please make it right", client)
    assert result.source == "llm"
    assert result.intent == "refund_request"


def test_graph_uses_the_llm_for_triage_and_the_reply(openai_provider: None) -> None:
    from support_agent.service import SupportAgent

    agent = SupportAgent()
    result = agent.handle_message("llm-1", "Where is my order ORD-1003?")
    assert result.triage_source == "llm"
    assert result.response == REPLY_TEXT
    # the stub server triages every ticket as refund_request, so the graph took the
    # refund path: the model chose the route, the deterministic tools did the work.
    assert result.intent == "refund_request"
    assert result.tools_called == ["order_lookup", "refund_eligibility"]
    assert result.order_id == "ORD-1003"


def test_a_failing_provider_degrades_to_the_deterministic_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:9/v1")  # nothing listens here
    monkeypatch.setenv("SUPPORT_AGENT_LLM_TIMEOUT", "2")

    from support_agent.llm import LLMClient, reset_client
    from support_agent.service import SupportAgent
    from support_agent.triage import triage

    reset_client()
    client = LLMClient()
    assert client.available is True
    assert client.complete_json("system", "user") is None
    assert client.available is False  # one failure disables the provider for the process
    assert "degraded" in client.status

    result = triage("I want a refund for ORD-1007, the lamp arrived damaged.", client)
    assert result.source == "rules"
    assert result.intent == "refund_request"

    agent = SupportAgent()
    turn = agent.handle_message("llm-2", "Where is my order ORD-1003?")
    assert turn.triage_source == "rules"
    assert "ORD-1003" in turn.response
    reset_client()


def test_no_key_means_stub_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GROQ_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SUPPORT_AGENT_PROVIDER", "auto")

    from support_agent.config import llm_settings

    settings = llm_settings()
    assert settings.is_stub is True
    assert "no provider key" in settings.reason


@pytest.mark.parametrize(
    "raw,expected",
    [
        ('{"intent": "refund_request"}', {"intent": "refund_request"}),
        ('```json\n{"intent": "order_status"}\n```', {"intent": "order_status"}),
        ('Sure! {"intent": "complaint"} hope that helps', {"intent": "complaint"}),
        ("not json at all", None),
        ("[1, 2, 3]", None),
    ],
)
def test_json_parsing_tolerates_model_chatter(raw: str, expected: dict[str, Any] | None) -> None:
    from support_agent.llm import parse_json_object

    assert parse_json_object(raw) == expected
