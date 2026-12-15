"""A provider-agnostic LLM client with a fallback chain.

Providers, in the order this product tries them:

1. ``gemini`` - GEMINI_API_KEY / GOOGLE_API_KEY, Google AI Studio
2. ``groq``   - GROQ_API_KEY, OpenAI-compatible chat completions
3. ``openai`` - OPENAI_API_KEY (+ OPENAI_BASE_URL for any OpenAI-compatible
                server: Together, vLLM, Ollama at http://localhost:11434/v1)

Which one answers is not a constant. The chain is built from the keys that are
configured, and a provider that just failed moves to the back for a cooldown, so
the next request does not wait on a provider that is rate limited or down.

A failure the provider owns (auth, quota, 429, 5xx, timeout, transport error, an
unparseable body) falls through to the next configured provider and is recorded.
A failure we caused (a 4xx that is not 401/403/429) stops the chain: sending the
same bad request to a second provider would only bury our own bug.

With no key at all the client reports ``available == False`` and the callers use
the deterministic rule path, which they label as such. When every configured
provider fails, ``describe()`` carries each provider's error so ``/health`` shows
the failure instead of quietly claiming the stub.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import Any

import httpx

from .config import LLMSettings, llm_chain, llm_settings

_JSON_BLOCK = re.compile(r"\{.*\}", re.S)

# How long a failed provider stays at the back of the chain. A quota window
# resets, so this is a cooldown rather than a permanent disqualification.
COOLDOWN_SECONDS = 120


class RequestFault(RuntimeError):
    """The request itself was wrong. Another provider would reject it too."""


class LLMClient:
    def __init__(
        self,
        settings: LLMSettings | None = None,
        chain: list[LLMSettings] | None = None,
    ) -> None:
        if chain is not None:
            self.chain = list(chain)
        elif settings is not None:
            self.chain = [settings]
        else:
            self.chain = llm_chain()
        self.settings = self.chain[0] if self.chain else (settings or llm_settings())
        self.last_error: str | None = None
        self.attempts: list[dict[str, Any]] = []
        self.active: LLMSettings | None = None
        self._unhealthy: dict[str, float] = {}
        self._errors: dict[str, str | None] = {}
        self._calls: dict[str, int] = {}
        self._failures: dict[str, int] = {}

    # ------------------------------------------------------------------ status
    @property
    def available(self) -> bool:
        return bool(self.chain) and any(self._healthy(s.provider) for s in self.chain)

    @property
    def status(self) -> str:
        if not self.chain:
            return f"stub ({self.settings.reason or 'no key'})"
        if not self.available:
            errors = "; ".join(f"{s.provider}: {self._unhealthy_error(s.provider)}" for s in self.chain)
            return f"degraded to rules (all providers failed: {errors})"
        active = self.active or self._ordered()[0]
        return f"{active.provider}:{active.model}"

    def describe(self) -> dict[str, Any]:
        ordered = self._ordered()
        active = self.active if self.active and self._healthy(self.active.provider) else (ordered[0] if ordered else None)
        return {
            "provider": active.provider if active else self.settings.provider,
            "model": active.model if active else self.settings.model,
            "available": self.available,
            "status": self.status,
            "chain": [
                {
                    "provider": s.provider,
                    "model": s.model,
                    "healthy": self._healthy(s.provider),
                    "last_error": self._unhealthy_error(s.provider),
                    "calls": self._calls.get(s.provider, 0),
                    "failures": self._failures.get(s.provider, 0),
                }
                for s in self.chain
            ],
            "last_error": self.last_error,
        }

    # ------------------------------------------------------------- health state
    def _healthy(self, provider: str) -> bool:
        until = self._unhealthy.get(provider)
        return until is None or time.time() >= until

    def _unhealthy_error(self, provider: str) -> str | None:
        return self._errors.get(provider)

    def _ordered(self) -> list[LLMSettings]:
        healthy = [s for s in self.chain if self._healthy(s.provider)]
        unhealthy = [s for s in self.chain if not self._healthy(s.provider)]
        return healthy + unhealthy

    def _record(self, provider: str, error: str | None) -> None:
        self._calls[provider] = self._calls.get(provider, 0) + 1
        if error is None:
            self._unhealthy.pop(provider, None)
            self._errors[provider] = None
            return
        self._failures[provider] = self._failures.get(provider, 0) + 1
        self._errors[provider] = error
        self._unhealthy[provider] = time.time() + COOLDOWN_SECONDS
        self.last_error = f"{provider}: {error}"

    # ------------------------------------------------------------------- calls
    def complete_text(self, system: str, user: str, max_tokens: int = 700) -> str | None:
        if not self.chain:
            return None
        self.attempts = []
        for settings in self._ordered():
            if not self._healthy(settings.provider):
                self.attempts.append(
                    {"provider": settings.provider, "model": settings.model, "error": "unhealthy (cooldown)"}
                )
                continue
            try:
                with httpx.Client(timeout=settings.timeout) as client:
                    text = self._dispatch(client, settings, system, user, max_tokens, json_mode=False)
            except RequestFault as exc:
                self._record(settings.provider, str(exc))
                self.attempts.append({"provider": settings.provider, "model": settings.model, "error": str(exc)})
                self._log(f"request rejected as malformed, not retried elsewhere: {exc}")
                return None
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code if exc.response is not None else 0
                message = f"HTTP {status}"
                if status in (401, 403, 429) or status >= 500:
                    self._record(settings.provider, message)
                    self.attempts.append({"provider": settings.provider, "model": settings.model, "error": message})
                    continue
                self._record(settings.provider, message)
                self.attempts.append({"provider": settings.provider, "model": settings.model, "error": message})
                self._log(f"request rejected as malformed, not retried elsewhere: {message}")
                return None
            except Exception as exc:  # noqa: BLE001 - transport, timeout, bad payload
                message = f"{type(exc).__name__}: {exc}"
                self._record(settings.provider, message)
                self.attempts.append({"provider": settings.provider, "model": settings.model, "error": message})
                continue
            self._record(settings.provider, None)
            self.settings = settings
            self.active = settings
            self.attempts.append({"provider": settings.provider, "model": settings.model, "error": None})
            return text
        if self.attempts:
            self._log("every configured provider failed; using the deterministic path")
        return None

    def complete_json(self, system: str, user: str, max_tokens: int = 500) -> dict[str, Any] | None:
        raw = self.complete_text(system, user, max_tokens=max_tokens)
        if raw is None:
            return None
        return parse_json_object(raw)

    # ---------------------------------------------------------------- internals
    def _dispatch(
        self,
        client: httpx.Client,
        settings: LLMSettings,
        system: str,
        user: str,
        max_tokens: int,
        json_mode: bool,
    ) -> str:
        provider = settings.provider
        if provider == "gemini":
            url = f"{settings.gemini_base_url.rstrip('/')}/models/{settings.model}:generateContent"
            generation: dict[str, Any] = {
                "temperature": settings.temperature,
                "maxOutputTokens": max_tokens,
            }
            if json_mode:
                generation["responseMimeType"] = "application/json"
            gemini_body: dict[str, Any] = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": generation,
            }
            response = client.post(url, params={"key": settings.api_key}, json=gemini_body)
            _check(response)
            data = response.json()
            return str(data["candidates"][0]["content"]["parts"][0]["text"])

        if provider == "groq":
            base = (os.environ.get("GROQ_BASE_URL") or "https://api.groq.com/openai/v1").rstrip("/")
            url = f"{base}/chat/completions"
        else:
            base = (settings.base_url or "https://api.openai.com/v1").rstrip("/")
            url = f"{base}/chat/completions"

        chat_body: dict[str, Any] = {
            "model": settings.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": settings.temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            chat_body["response_format"] = {"type": "json_object"}
        response = client.post(
            url,
            headers={"Authorization": f"Bearer {settings.api_key}"},
            json=chat_body,
        )
        _check(response)
        return str(response.json()["choices"][0]["message"]["content"])

    def _log(self, message: str) -> None:
        print(f"[support-agent] {message}", file=sys.stderr)


def _check(response: httpx.Response) -> None:
    """Raise RequestFault for our own 4xx, HTTPStatusError for anything else."""
    if response.status_code < 400:
        return
    if response.status_code in (401, 403, 429) or response.status_code >= 500:
        response.raise_for_status()
    raise RequestFault(f"HTTP {response.status_code}")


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
    """Process-wide client, so provider health is remembered across requests."""
    global _default_client
    if _default_client is None:
        _default_client = LLMClient()
    return _default_client


def reset_client(settings: LLMSettings | None = None, chain: list[LLMSettings] | None = None) -> LLMClient:
    global _default_client
    _default_client = LLMClient(settings, chain)
    return _default_client
