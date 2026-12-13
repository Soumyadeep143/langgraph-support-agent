"""Runtime configuration: paths, injectable clock, and LLM provider selection.

Nothing here ever hardcodes a credential. A provider is only used when the
matching environment variable is set; otherwise the agent runs in deterministic
stub mode so every command in this repo works with no key at all.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_ROOT.parent

try:  # optional: pick up a local .env, never overriding real environment variables
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env", override=False)
except Exception:  # noqa: BLE001 - the package works fine without python-dotenv
    pass

IST = timezone(timedelta(hours=5, minutes=30), "IST")

DEFAULT_MODELS = {
    "groq": "llama-3.3-70b-versatile",
    "gemini": "gemini-2.0-flash",
    "openai": "gpt-4o-mini",
}

_KEY_ENV = {
    "groq": ("GROQ_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
}

STUB_MODEL = "deterministic-stub"

# A demo gate, not authentication. The console reads this from GET /config and
# sends it on the routes that mutate state, so a drive-by or cross-site write is
# refused while a visitor can still try the demo. It does not stop someone who
# reads the page, and the System page says so.
DEFAULT_DEMO_TOKEN = "demo-approve"


def approval_sla_minutes() -> int:
    """How long an approval may wait before the console calls it overdue.

    A target, not an enforcement: nothing expires, and a late decision is still
    a valid decision. It exists so an operator can see what has been sitting.
    """
    try:
        value = int(os.environ.get("SUPPORT_AGENT_APPROVAL_SLA_MINUTES") or 30)
    except ValueError:
        value = 30
    return max(1, value)


def demo_token() -> str:
    """Token required on the mutating routes. Empty string disables the gate."""
    return (os.environ.get("SUPPORT_AGENT_DEMO_TOKEN") or DEFAULT_DEMO_TOKEN).strip()


def data_dir() -> Path:
    """Directory holding the JSON fixtures (orders, policy, knowledge base)."""
    return Path(os.environ.get("SUPPORT_AGENT_DATA_DIR") or REPO_ROOT / "data").resolve()


def state_dir() -> Path:
    """Writable directory for SQLite checkpoints, customer memory and eval output."""
    path = Path(os.environ.get("SUPPORT_AGENT_STATE_DIR") or REPO_ROOT / "var").resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def now() -> datetime:
    """Current time.

    ``SUPPORT_AGENT_NOW`` freezes the clock (ISO 8601) so the eval suite and the
    policy tests are reproducible: refund windows and cancellation windows are
    computed against this value instead of wall-clock time.
    """
    frozen = os.environ.get("SUPPORT_AGENT_NOW")
    if frozen:
        parsed = datetime.fromisoformat(frozen)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)
    return datetime.now(IST)


@dataclass(frozen=True)
class LLMSettings:
    provider: str
    model: str
    api_key: str | None = None
    base_url: str | None = None
    timeout: float = 20.0
    temperature: float = 0.0
    reason: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"

    @property
    def is_stub(self) -> bool:
        return self.provider == "stub"


def llm_settings() -> LLMSettings:
    """Resolve the LLM provider from the environment.

    SUPPORT_AGENT_PROVIDER: auto (default) | stub | groq | gemini | openai
    """
    forced = (os.environ.get("SUPPORT_AGENT_PROVIDER") or "auto").strip().lower()
    timeout = float(os.environ.get("SUPPORT_AGENT_LLM_TIMEOUT") or 20.0)

    if forced in {"stub", "none", "off", "deterministic"}:
        return LLMSettings(
            "stub", STUB_MODEL, None, None, timeout, reason="forced by SUPPORT_AGENT_PROVIDER"
        )

    if forced == "auto":
        for candidate in ("groq", "gemini", "openai"):
            if any(os.environ.get(name) for name in _KEY_ENV[candidate]):
                forced = candidate
                break
        else:
            return LLMSettings(
                "stub", STUB_MODEL, None, None, timeout, reason="no provider key set"
            )

    if forced not in DEFAULT_MODELS:
        return LLMSettings(
            "stub", STUB_MODEL, None, None, timeout, reason=f"unknown provider {forced!r}"
        )

    api_key = next(
        (os.environ.get(name) for name in _KEY_ENV[forced] if os.environ.get(name)), None
    )
    if not api_key:
        return LLMSettings(
            "stub", STUB_MODEL, None, None, timeout, reason=f"{forced} selected but no API key"
        )

    model = os.environ.get("SUPPORT_AGENT_MODEL") or DEFAULT_MODELS[forced]
    base_url = os.environ.get("OPENAI_BASE_URL") or None
    if forced == "openai" and not base_url:
        base_url = "https://api.openai.com/v1"
    gemini_base = (
        os.environ.get("GEMINI_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta"
    )
    return LLMSettings(forced, model, api_key, base_url, timeout, gemini_base_url=gemini_base)


def build_commit() -> str | None:
    """The commit this process was built from, when the host tells us.

    Render sets RENDER_GIT_COMMIT on every deploy, so a report can name the
    exact code a live response came from instead of inferring it.
    """
    value = (os.environ.get("SUPPORT_AGENT_COMMIT") or os.environ.get("RENDER_GIT_COMMIT") or "").strip()
    return value[:12] or None


def settings_summary() -> dict[str, Any]:
    settings = llm_settings()
    return {
        "provider": settings.provider,
        "model": settings.model,
        "llm_enabled": not settings.is_stub,
        "reason": settings.reason,
        "data_dir": str(data_dir()),
        "state_dir": str(state_dir()),
        "demo_token_required": bool(demo_token()),
        "commit": build_commit(),
    }
