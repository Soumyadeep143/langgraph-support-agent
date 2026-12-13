"""The rate limit: a burst is refused, an ordinary operator never is.

The claim on the System page is that this deployment has a rate limit, so these
tests have to prove both halves of it: that a burst gets a 429 with a usable
retry hint, and that normal console traffic never sees one. A limiter that only
passes the first half would be a product that fails under real use.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from support_agent import ratelimit
from support_agent.api import app
from support_agent.config import demo_token


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def write_headers(**extra: str) -> dict[str, str]:
    return {"X-Demo-Token": demo_token(), **extra}


def test_a_burst_of_writes_is_refused_with_a_retry_hint(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_RATE_LIMIT_WRITES", "3")
    for index in range(3):
        response = client.post(
            "/tickets",
            json={"message": "Where is my order ORD-1001?", "thread_id": f"rl-{index}"},
            headers=write_headers(),
        )
        assert response.status_code == 200, response.text

    refused = client.post(
        "/tickets",
        json={"message": "Where is my order ORD-1001?", "thread_id": "rl-over"},
        headers=write_headers(),
    )
    assert refused.status_code == 429
    detail = refused.json()["detail"]
    assert detail["code"] == "rate_limited"
    assert detail["limit"] == 3
    assert detail["kind"] == "write"
    assert detail["retry_after_seconds"] >= 1
    # The header and the body agree, so a client can use either.
    assert int(refused.headers["Retry-After"]) == detail["retry_after_seconds"]
    # The refusal happened before the graph ran: no thread was created.
    assert client.get("/tickets/rl-over").status_code == 404


def test_an_ordinary_operator_is_never_throttled(client: TestClient) -> None:
    # Well inside the default budgets: a console polling a few routes and a
    # person pressing a few buttons must never meet the limiter.
    for index in range(10):
        assert (
            client.post(
                "/tickets",
                json={"message": "Where is my order ORD-1001?", "thread_id": f"ok-{index}"},
                headers=write_headers(),
            ).status_code
            == 200
        )
    for _ in range(30):
        assert client.get("/tickets").status_code == 200
        assert client.get("/metrics").status_code == 200


def test_reading_has_its_own_budget(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_RATE_LIMIT_READS", "2")
    assert client.get("/tickets").status_code == 200
    assert client.get("/tickets").status_code == 200
    refused = client.get("/tickets")
    assert refused.status_code == 429
    assert refused.json()["detail"]["kind"] == "read"
    # A write is counted separately, so the read budget running out does not
    # lock the operator out of the thing that matters.
    assert (
        client.post(
            "/tickets",
            json={"message": "Where is my order ORD-1001?", "thread_id": "rl-read"},
            headers=write_headers(),
        ).status_code
        == 200
    )


def test_two_clients_do_not_spend_each_others_budget(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_RATE_LIMIT_READS", "2")
    for _ in range(2):
        assert client.get("/tickets", headers={"X-Forwarded-For": "203.0.113.7"}).status_code == 200
    assert client.get("/tickets", headers={"X-Forwarded-For": "203.0.113.7"}).status_code == 429
    assert client.get("/tickets", headers={"X-Forwarded-For": "198.51.100.4"}).status_code == 200


def test_a_health_probe_is_never_throttled(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_RATE_LIMIT_READS", "1")
    for _ in range(5):
        assert client.get("/health").status_code == 200


def test_the_window_refills(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 1000.0}
    ratelimit.set_clock(lambda: clock["now"])
    try:
        for _ in range(2):
            ratelimit.check("ip:test", kind="read", limit=2)
        with pytest.raises(ratelimit.RateLimited) as excinfo:
            ratelimit.check("ip:test", kind="read", limit=2)
        assert excinfo.value.retry_after <= ratelimit.WINDOW_SECONDS

        # One window later the budget is back.
        clock["now"] += ratelimit.WINDOW_SECONDS + 1
        ratelimit.check("ip:test", kind="read", limit=2)
    finally:
        ratelimit.set_clock(ratelimit.time.monotonic)
        ratelimit.reset()


def test_the_limit_can_be_turned_off(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_RATE_LIMIT_WRITES", "1")
    monkeypatch.setenv("SUPPORT_AGENT_RATE_LIMIT", "off")
    for index in range(4):
        assert (
            client.post(
                "/tickets",
                json={"message": "Where is my order ORD-1001?", "thread_id": f"off-{index}"},
                headers=write_headers(),
            ).status_code
            == 200
        )


def test_config_and_health_publish_the_limits(client: TestClient) -> None:
    config = client.get("/config").json()
    assert config["rate_limit"]["enabled"] is True
    assert config["rate_limit"]["reads_per_minute"] > 0
    assert config["rate_limit"]["writes_per_minute"] > 0
    health = client.get("/health").json()
    assert health["rate_limit_enabled"] is True
