"""A per-client rate limit, in process.

The API is public and has no account wall in front of it, so nothing stopped a
script from sending thousands of tickets or hammering the approval route. This is
the smallest thing that answers that: a sliding window per client, a tighter
budget for the routes that change state, and a 429 that says how long to wait.

Deliberately not a distributed limiter. It counts inside one process, so it
protects the instance it runs in and resets on restart, and a second worker would
hold its own counters. That limit is stated on the System page rather than
implied away: edge protection belongs in front of the service, and this is what
the service can do for itself.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

WINDOW_SECONDS = 60.0
WRITE_METHODS = frozenset({"POST", "PATCH", "PUT", "DELETE"})

# (client key, kind) -> timestamps of the requests still inside the window
_BUCKETS: dict[tuple[str, str], list[float]] = {}
_GUARD = threading.Lock()
_CLOCK: Callable[[], float] = time.monotonic


class RateLimited(Exception):
    """Raised by :func:`check` when a client has spent its budget."""

    def __init__(self, retry_after: float, limit: int) -> None:
        self.retry_after = max(1.0, retry_after)
        self.limit = limit
        super().__init__(f"rate limit of {limit} requests per minute reached")


def set_clock(clock: Callable[[], float]) -> None:
    """Replace the clock (tests). Pass ``time.monotonic`` to restore it."""
    global _CLOCK
    _CLOCK = clock


def reset() -> None:
    """Forget every counter (tests, and a config change)."""
    with _GUARD:
        _BUCKETS.clear()


def kind_for(method: str) -> str:
    return "write" if method.upper() in WRITE_METHODS else "read"


def check(key: str, *, kind: str, limit: int) -> None:
    """Spend one unit of a client's budget, or raise :class:`RateLimited`."""
    if limit <= 0:
        return
    now = _CLOCK()
    cutoff = now - WINDOW_SECONDS
    with _GUARD:
        stamps = _BUCKETS.setdefault((key, kind), [])
        # Drop what has aged out of the window before counting.
        while stamps and stamps[0] <= cutoff:
            stamps.pop(0)
        if len(stamps) >= limit:
            raise RateLimited(stamps[0] + WINDOW_SECONDS - now, limit)
        stamps.append(now)


def client_key(ip: str | None, identity: str | None = None) -> str:
    """Who to count against.

    The address is the thing that can be abused anonymously. A signed-in
    operator is counted separately from that address so two people behind one
    office address do not spend each other's budget.
    """
    if identity:
        return f"id:{identity}"
    return f"ip:{ip or 'unknown'}"


def snapshot() -> dict[str, int]:
    """How many clients are currently inside a window (health and tests)."""
    with _GUARD:
        return {f"{key}:{kind}": len(stamps) for (key, kind), stamps in _BUCKETS.items()}
