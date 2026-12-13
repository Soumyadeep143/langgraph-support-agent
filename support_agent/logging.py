"""Structured JSON logging with a request id per turn or HTTP request.

Every line is one JSON object on stderr, which keeps stdout clean for the CLI's
result output, the eval table and `--json`. Container runtimes collect both streams. The request id comes from the ``X-Request-ID`` header when a caller sends
one and is generated otherwise, so a single ticket can be followed from the HTTP
request through the graph nodes to the reply.

Deliberate: the customer's message text is never logged. Only its length and the
derived facts (intent, status, tools, thread id) go to the log.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import uuid
from contextvars import ContextVar
from typing import Any

REQUEST_ID_HEADER = "X-Request-ID"
_request_id: ContextVar[str] = ContextVar("request_id", default="-")

# Extra keys a caller may attach with ``extra={...}``.
_EXTRA_KEYS = (
    "event",
    "method",
    "path",
    "http_status",
    "thread_id",
    "turn",
    "intent",
    "status",
    "tools",
    "duration_ms",
    "ticket_chars",
    "provider",
    "checkpointer",
    "approver",
    "decision",
)


def new_request_id() -> str:
    return f"req-{uuid.uuid4().hex[:16]}"


def set_request_id(value: str | None = None) -> str:
    resolved = (value or "").strip() or new_request_id()
    _request_id.set(resolved)
    return resolved


def ensure_request_id(value: str | None = None) -> str:
    """Reuse the id already in context (set by the HTTP middleware), else create one.

    This is what keeps one HTTP request and the graph turn it triggers on the same
    request id instead of splitting the trace in two.
    """
    current = _request_id.get()
    if current and current != "-":
        return current
    return set_request_id(value)


def get_request_id() -> str:
    return _request_id.get()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": get_request_id(),
        }
        for key in _EXTRA_KEYS:
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str | int | None = None) -> logging.Logger:
    """Install the JSON handler on the ``support_agent`` logger once."""
    logger = logging.getLogger("support_agent")
    if getattr(logger, "_configured", False):
        return logger
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    logger.handlers = [handler]
    logger.setLevel(level or os.environ.get("SUPPORT_AGENT_LOG_LEVEL", "INFO"))
    logger.propagate = False
    logger._configured = True  # type: ignore[attr-defined]
    return logger


def get_logger() -> logging.Logger:
    return configure_logging()
