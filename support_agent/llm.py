"""A tiny provider-agnostic LLM adapter.

Supported providers, all usable on a free tier:

* ``groq``   - GROQ_API_KEY, OpenAI-compatible chat completions
* ``gemini`` - GEMINI_API_KEY / GOOGLE_API_KEY, Google AI Studio
* ``openai`` - OPENAI_API_KEY (+ OPENAI_BASE_URL for any OpenAI-compatible
               server: Together, vLLM, Ollama at http://localhost:11434/v1)

With no key the adapter reports ``available == False`` and every caller falls
back to the deterministic path. One failed call disables the provider for the
life of the process, so a bad key or a rate limit degrades the demo to stub mode
instead of crashing a ticket.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any

import httpx

from .config import LLMSettings, llm_settings

_JSON_BLOCK = re.compile(r"\{.*\}", re.S)


class LLMClient:
    def __init__(self, settings: LLMSettings | None = None) -> None:
        self.settings = settings or llm_settings()
        self.last_error: str | None = None
        self._disabled_reason: str | None = None

    # ------------------------------------------------------------------ status
    @property
    def available(self) -> bool:
        return not self.settings.is_stub and self._disabled_reason is None

    @property
    def status(self) -> str:
        if self.settings.is_stub:
            return f"stub ({self.settings.reason or 'no key'})"
        if self._disabled_reason:
            return f"degraded to stub ({self._disabled_reason})"
        return f"{self.settings.provider}:{self.settings.model}"

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.settings.provider,
            "model": self.settings.model,
            "available": self.available,
            "status": self.status,
        }

    # ------------------------------------------------------------------- calls
    def complete_text(self, system: str, user: str, max_tokens: int = 700) -> str | None:
        if not self.available:
            return None
        try:
            with httpx.Client(timeout=self.settings.timeout) as client:
                return self._dispatch(client, system, user, max_tokens, json_mode=False)
        except Exception as exc:  # noqa: BLE001 - any transport/provider error degrades to stub
            self._degrade(exc)
            return None

    def complete_json(self, system: str, user: str, max_tokens: int = 500) -> dict[str, Any] | None:
        raw = self.complete_text(system, user, max_tokens=max_tokens) if self.available else None
        if raw is None:
            return None
        return parse_json_object(raw)

    # ---------------------------------------------------------------- internals
    def _dispatch(
        self, client: httpx.Client, system: str, user: str, max_tokens: int, json_mode: bool
    ) -> str:
        provider = self.settings.provider
        if provider == "gemini":
            url = (
                f"{self.settings.gemini_base_url.rstrip('/')}/models/"
                f"{self.settings.model}:generateContent"
            )
            generation: dict[str, Any] = {
                "temperature": self.settings.temperature,
                "maxOutputTokens": max_tokens,
            }
            if json_mode:
                generation["responseMimeType"] = "application/json"
            gemini_body: dict[str, Any] = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": generation,
            }
            response = client.post(url, params={"key": self.settings.api_key}, json=gemini_body)
            response.raise_for_status()
            data = response.json()
            return str(data["candidates"][0]["content"]["parts"][0]["text"])

        if provider == "groq":
            url = "https://api.groq.com/openai/v1/chat/completions"
        else:
            base = (self.settings.base_url or "https://api.openai.com/v1").rstrip("/")
            url = f"{base}/chat/completions"

        chat_body: dict[str, Any] = {
            "model": self.settings.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.settings.temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            chat_body["response_format"] = {"type": "json_object"}
        response = client.post(
            url,
            headers={"Authorization": f"Bearer {self.settings.api_key}"},
            json=chat_body,
        )
        response.raise_for_status()
        return str(response.json()["choices"][0]["message"]["content"])

    def _degrade(self, exc: Exception) -> None:
        self.last_error = f"{type(exc).__name__}: {exc}"
        self._disabled_reason = self.last_error
        print(
            "[support-agent] LLM call failed; continuing in deterministic stub mode. "
            f"Reason: {self.last_error}",
            file=sys.stderr,
        )


def parse_json_object(raw: str) -> dict[str, Any] | None:
    """Parse a JSON object out of a model reply, tolerating prose and code fences."""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text.split("\n", 1)[-1] if "\n" in text else text
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        match = _JSON_BLOCK.search(text)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None


_default_client: LLMClient | None = None


def get_client() -> LLMClient:
    """Process-wide client (kept so one provider failure is remembered)."""
    global _default_client
    if _default_client is None:
        _default_client = LLMClient()
    return _default_client


def reset_client(settings: LLMSettings | None = None) -> LLMClient:
    global _default_client
    _default_client = LLMClient(settings)
    return _default_client
