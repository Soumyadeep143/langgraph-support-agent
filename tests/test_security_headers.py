from fastapi.testclient import TestClient

from support_agent.api import app


def test_security_headers_are_set() -> None:
    client = TestClient(app)
    r = client.get("/health")
    assert r.status_code == 200
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "max-age" in r.headers["strict-transport-security"]


def test_config_lists_every_mutating_route() -> None:
    """The console prints this list, so a missing route understates the gate."""
    from fastapi.testclient import TestClient

    from support_agent.api import app

    body = TestClient(app).get("/config").json()
    routes = body["mutating_routes"]
    assert "POST /tickets" in routes
    assert "POST /tickets/{thread_id}/approval" in routes
    assert "POST /tickets/{thread_id}/escalate" in routes
