"""Shared test setup.

The environment is pinned before any support_agent import: a frozen clock so
refund and cancellation windows are deterministic, an in-process checkpointer,
a throwaway state directory, and the stub provider so tests never touch a paid
API.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from typing import Any

os.environ.setdefault("SUPPORT_AGENT_NOW", "2026-12-13T10:00:00+05:30")
os.environ["SUPPORT_AGENT_CHECKPOINTER"] = "memory"
os.environ["SUPPORT_AGENT_STATE_DIR"] = tempfile.mkdtemp(prefix="support-tests-")
os.environ["SUPPORT_AGENT_PROVIDER"] = "stub"

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def clean_state() -> Iterator[None]:
    """Fresh fixtures, customer memory and agent for every test."""
    from support_agent import ratelimit
    from support_agent.memory import reset_customer_memory
    from support_agent.service import reset_agent
    from support_agent.tools.store import reset_store

    ratelimit.reset()
    reset_store()
    reset_customer_memory()
    reset_agent()
    yield
    ratelimit.reset()
    reset_store()
    reset_customer_memory()
    reset_agent()


@pytest.fixture()
def agent() -> Any:
    from support_agent.service import SupportAgent

    return SupportAgent()
