"""Runtime configuration: paths, injectable clock, and LLM provider selection.

Nothing here ever hardcodes a credential. A provider is only used when the
matching environment variable is set; otherwise the agent runs in deterministic
stub mode so every command in this repo works with no key at all.
"""

from __future__ import annotations

import json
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
    # The account's own model list is the reference: llama-3.3-70b-versatile is
    # not served to this key, openai/gpt-oss-120b is.
    "groq": "openai/gpt-oss-120b",
    # gemini-2.0-flash is not served to this key; its model list carries 2.5 and 3.x.
    "gemini": "gemini-2.5-flash",
    "openai": "gpt-4o-mini",
}

_KEY_ENV = {
    "groq": ("GROQ_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
}

STUB_MODEL = "deterministic-stub"

# The product order for the fallback chain. Gemini first, then Groq, then any
# OpenAI-compatible endpoint. A provider appears in the chain only if its key is
# set; which one answers is decided per request by the client in llm.py.
PROVIDER_ORDER = ("gemini", "groq", "openai")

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
        for candidate in PROVIDER_ORDER:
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


def llm_chain() -> list[LLMSettings]:
    """Every provider this deployment can use, in product order.

    ``SUPPORT_AGENT_PROVIDER`` still forces a single provider, because that is
    how an operator pins one for a test or a demo. Unset (or ``auto``) means the
    chain is built from whichever keys exist.
    """
    forced = (os.environ.get("SUPPORT_AGENT_PROVIDER") or "auto").strip().lower()
    if forced not in ("auto", ""):
        return [llm_settings()]
    chain: list[LLMSettings] = []
    for provider in PROVIDER_ORDER:
        if any(os.environ.get(name) for name in _KEY_ENV[provider]):
            settings = _settings_for(provider)
            if settings is not None and not settings.is_stub:
                chain.append(settings)
    return chain


def _settings_for(provider: str) -> LLMSettings | None:
    """Build settings for one named provider, or None when its key is missing."""
    api_key = next((os.environ.get(name) for name in _KEY_ENV[provider] if os.environ.get(name)), None)
    if not api_key:
        return None
    timeout = float(os.environ.get("SUPPORT_AGENT_LLM_TIMEOUT") or 20.0)
    model = os.environ.get("SUPPORT_AGENT_MODEL") or DEFAULT_MODELS[provider]
    base_url = os.environ.get("OPENAI_BASE_URL") or None
    if provider == "openai" and not base_url:
        base_url = "https://api.openai.com/v1"
    gemini_base = os.environ.get("GEMINI_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta"
    return LLMSettings(provider, model, api_key, base_url, timeout, gemini_base_url=gemini_base)


def build_commit() -> str | None:
    """The commit this process was built from, when the host tells us.

    Render sets RENDER_GIT_COMMIT on every deploy, so a report can name the
    exact code a live response came from instead of inferring it.
    """
    value = (
        os.environ.get("SUPPORT_AGENT_COMMIT") or os.environ.get("RENDER_GIT_COMMIT") or ""
    ).strip()
    return value[:12] or None


def rate_limit_enabled() -> bool:
    """Whether the in-process rate limit runs. On unless explicitly turned off."""
    raw = (os.environ.get("SUPPORT_AGENT_RATE_LIMIT") or "on").strip().lower()
    return raw not in {"off", "0", "false", "no", "disabled"}


def _positive_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def rate_limit_reads_per_minute() -> int:
    """Budget for reading. Generous: a console polling a few routes must fit."""
    return _positive_int("SUPPORT_AGENT_RATE_LIMIT_READS", 240)


def rate_limit_writes_per_minute() -> int:
    """Budget for the routes that change state, which are the expensive ones."""
    return _positive_int("SUPPORT_AGENT_RATE_LIMIT_WRITES", 60)


def settings_summary() -> dict[str, Any]:
    settings = llm_settings()
    chain = llm_chain()
    return {
        "provider": settings.provider,
        "model": settings.model,
        "provider_chain": [s.provider for s in chain],
        "llm_providers": [{"provider": s.provider, "model": s.model} for s in chain],
        "llm_enabled": bool(chain),
        "reason": settings.reason,
        "data_dir": str(data_dir()),
        "state_dir": str(state_dir()),
        "demo_token_required": bool(demo_token()),
        "rate_limit_enabled": rate_limit_enabled(),
        "rate_limit_reads_per_minute": rate_limit_reads_per_minute(),
        "rate_limit_writes_per_minute": rate_limit_writes_per_minute(),
        "commit": build_commit(),
    }


DEFAULT_OPERATORS = {"demo-approver": {"name": "demo operator", "role": "admin"}}


def operators() -> dict[str, dict[str, str]]:
    """Operator tokens and their roles, from SUPPORT_AGENT_OPERATORS (JSON).

    A token maps to {"name", "role"}. Roles are "viewer", "approver" and
    "admin"; approving needs approver or admin. The token is the identity: the
    audit row records the name from here, not the name typed into a form.
    """
    raw = (os.environ.get("SUPPORT_AGENT_OPERATORS") or "").strip()
    if not raw:
        return dict(DEFAULT_OPERATORS)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        print("[support-agent] SUPPORT_AGENT_OPERATORS is not valid JSON; using the demo operator.")
        return dict(DEFAULT_OPERATORS)
    if not isinstance(parsed, dict):
        return dict(DEFAULT_OPERATORS)
    out: dict[str, dict[str, str]] = {}
    for token, value in parsed.items():
        if not isinstance(value, dict):
            continue
        out[str(token)] = {
            "name": str(value.get("name") or "operator"),
            "role": str(value.get("role") or "viewer").lower(),
        }
    return out or dict(DEFAULT_OPERATORS)


def demo_open_approvals() -> bool:
    """Whether this deployment hands the approver token to visitors.

    True on the public demo so a stranger can try the gate, and it is printed on
    the System page. Set SUPPORT_AGENT_DEMO_OPEN_APPROVALS=false and the token
    stops being served, which makes approvals a real permission check.
    """
    raw = (os.environ.get("SUPPORT_AGENT_DEMO_OPEN_APPROVALS") or "true").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def tool_mode() -> str:
    """Whether the irreversible tools are simulated or talk to a real provider.

    "simulated" is the default and the only mode this repository can prove: the
    refund tools write a local record and the console says money did not move.
    "live" requires SUPPORT_AGENT_REFUND_PROVIDER_URL and
    SUPPORT_AGENT_REFUND_PROVIDER_KEY; without them a live deployment refuses
    the action instead of reporting a refund it cannot confirm.
    """
    raw = (os.environ.get("SUPPORT_AGENT_TOOL_MODE") or "simulated").strip().lower()
    return "live" if raw in {"live", "real", "production"} else "simulated"


def refund_provider_url() -> str:
    return (os.environ.get("SUPPORT_AGENT_REFUND_PROVIDER_URL") or "").strip()


def refund_provider_key() -> str:
    return (os.environ.get("SUPPORT_AGENT_REFUND_PROVIDER_KEY") or "").strip()


def refund_provider_configured() -> bool:
    return bool(refund_provider_url() and refund_provider_key())
