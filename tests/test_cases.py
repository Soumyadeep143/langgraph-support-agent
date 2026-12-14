"""The operational layer: assignment, priority, comments, the queue and metrics.

The graph decides a ticket. These tests are about everything around that: who
owns a case, how urgent it is, what people said about it, which role is allowed
to change it, and whether the numbers the console shows are counted from real
records rather than guessed.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from support_agent import accounts, audit, cases
from support_agent.api import app
from support_agent.config import demo_token

PASSWORD = "correct horse battery staple"
REFUND = "I want a refund for ORD-1007, the lamp arrived damaged."


@pytest.fixture(autouse=True)
def clean_decision_records() -> Iterator[None]:
    """Each test starts with no decisions, cases or comments on disk.

    The queue and metrics tests count records, so a row left behind by an
    earlier test would change the number they are asserting.
    """
    from support_agent import escalations

    audit.reset()
    cases.reset()
    escalations.reset()
    yield
    audit.reset()
    cases.reset()
    escalations.reset()


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def roles(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """A reviewer, a viewer and an approver, each with a real password."""
    monkeypatch.setenv("SUPPORT_AGENT_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv(
        "SUPPORT_AGENT_ACCOUNTS",
        json.dumps(
            {
                "sam@example.com": {
                    "name": "Sam Reviewer",
                    "role": "reviewer",
                    "password_hash": accounts.hash_password(PASSWORD),
                },
                "watch@example.com": {
                    "name": "Watch Only",
                    "role": "viewer",
                    "password_hash": accounts.hash_password(PASSWORD),
                },
                "priya@example.com": {
                    "name": "Priya Raman",
                    "role": "approver",
                    "password_hash": accounts.hash_password(PASSWORD),
                },
            }
        ),
    )
    return {"password": PASSWORD}


def write_headers(**extra: str) -> dict[str, str]:
    return {"X-Demo-Token": demo_token(), **extra}


def signed_in(client: TestClient, email: str, password: str = PASSWORD) -> dict[str, str]:
    token = client.post("/auth/login", json={"email": email, "password": password}).json()["token"]
    return write_headers(Authorization=f"Bearer {token}")


def park(client: TestClient, thread_id: str, message: str = REFUND) -> dict[str, Any]:
    response = client.post(
        "/tickets",
        json={"message": message, "thread_id": thread_id},
        headers=write_headers(),
    )
    assert response.status_code == 200, response.text
    payload: dict[str, Any] = response.json()
    return payload


def resolve(
    client: TestClient, thread_id: str, message: str = "Where is my order ORD-1001?"
) -> None:
    response = client.post(
        "/tickets",
        json={"message": message, "thread_id": thread_id},
        headers=write_headers(),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "resolved"


def inbox_row(client: TestClient, thread_id: str) -> dict[str, Any]:
    rows = client.get("/tickets").json()["tickets"]
    return next(row for row in rows if row["thread_id"] == thread_id)


# --------------------------------------------------------------- assignment
def test_assignment_and_priority_are_stored_on_the_case(client: TestClient) -> None:
    park(client, "c-1")
    response = client.patch(
        "/tickets/c-1/case",
        json={"assignee": "Sam Reviewer", "priority": "urgent"},
        headers=write_headers(),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["case"]["assignee"] == "Sam Reviewer"
    assert body["case"]["priority"] == "urgent"
    assert body["case"]["priority_source"] == "assigned"

    row = inbox_row(client, "c-1")
    assert row["assignee"] == "Sam Reviewer"
    assert row["priority"] == "urgent"
    assert row["priority_source"] == "assigned"

    ticket = client.get("/tickets/c-1").json()
    assert ticket["case"]["assignee"] == "Sam Reviewer"


def test_priority_defaults_to_what_triage_read_and_says_so(client: TestClient) -> None:
    park(client, "c-derived")
    row = inbox_row(client, "c-derived")
    # Nobody has set a priority, so the queue shows the triage urgency and
    # labels where it came from instead of pretending a person chose it.
    assert row["priority_source"] == "derived"
    assert row["priority"] in cases.PRIORITIES


def test_unassigning_puts_a_case_back_in_the_pool(client: TestClient) -> None:
    park(client, "c-2")
    client.patch("/tickets/c-2/case", json={"assignee": "Sam"}, headers=write_headers())
    response = client.patch("/tickets/c-2/case", json={"assignee": ""}, headers=write_headers())
    assert response.json()["case"]["assignee"] is None
    facets = client.get("/tickets").json()["facets"]
    assert facets["by_assignee"].get("unassigned") == 1


def test_an_unknown_priority_is_refused(client: TestClient) -> None:
    park(client, "c-3")
    response = client.patch(
        "/tickets/c-3/case", json={"priority": "whenever"}, headers=write_headers()
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "bad_case_field"
    assert "low, normal, high, urgent" in response.json()["detail"]["message"]


def test_assigning_an_unknown_thread_is_a_404(client: TestClient) -> None:
    response = client.patch(
        "/tickets/nope/case", json={"priority": "high"}, headers=write_headers()
    )
    assert response.status_code == 404


def test_every_assignment_is_written_to_the_audit_trail(client: TestClient) -> None:
    park(client, "c-4")
    client.patch(
        "/tickets/c-4/case",
        json={"assignee": "Sam", "priority": "high"},
        headers=write_headers(),
    )
    rows = audit.read(limit=10, thread_id="c-4")
    assignment = next(row for row in rows if row["event"] == "case_assigned")
    assert assignment["assignee"] == "Sam"
    assert assignment["priority"] == "high"
    assert assignment["previous_priority"] is None


# ------------------------------------------------------------------ filters
def test_the_inbox_filters_by_priority_assignee_and_text(client: TestClient) -> None:
    park(client, "f-1")
    resolve(client, "f-2")
    client.patch(
        "/tickets/f-1/case",
        json={"assignee": "Sam", "priority": "urgent"},
        headers=write_headers(),
    )

    urgent = client.get("/tickets?priority=urgent").json()
    assert [row["thread_id"] for row in urgent["tickets"]] == ["f-1"]

    resolved = client.get("/tickets?status=resolved").json()
    assert [row["thread_id"] for row in resolved["tickets"]] == ["f-2"]

    mine = client.get("/tickets?assignee=Sam").json()
    assert [row["thread_id"] for row in mine["tickets"]] == ["f-1"]

    pool = client.get("/tickets?assignee=unassigned").json()
    assert [row["thread_id"] for row in pool["tickets"]] == ["f-2"]

    by_order = client.get("/tickets?q=ORD-1007").json()
    assert [row["thread_id"] for row in by_order["tickets"]] == ["f-1"]

    nothing = client.get("/tickets?q=nothing-matches-this").json()
    assert nothing["count"] == 0
    assert nothing["matched"] == 0


def test_facet_counts_ignore_the_active_filter(client: TestClient) -> None:
    park(client, "g-1")
    resolve(client, "g-2")
    client.patch("/tickets/g-1/case", json={"priority": "high"}, headers=write_headers())

    body = client.get("/tickets?priority=high").json()
    assert body["matched"] == 1
    # The bar still knows the other thread exists, so choosing a filter does not
    # make the queue look emptier than it is.
    assert body["facets"]["total"] == 2
    assert body["facets"]["by_status"]["resolved"] == 1
    assert body["facets"]["by_status"]["awaiting_approval"] == 1
    assert body["facets"]["awaiting"] == 1


def test_sorting_by_age_puts_the_longest_wait_first(client: TestClient) -> None:
    park(client, "a-1")
    park(client, "a-2")
    body = client.get("/tickets?sort=age").json()
    ages = [row["pending_age_seconds"] or 0 for row in body["tickets"]]
    assert ages == sorted(ages, reverse=True)


def test_sorting_by_priority_puts_the_most_urgent_first(client: TestClient) -> None:
    park(client, "p-1")
    park(client, "p-2")
    client.patch("/tickets/p-1/case", json={"priority": "low"}, headers=write_headers())
    client.patch("/tickets/p-2/case", json={"priority": "urgent"}, headers=write_headers())
    body = client.get("/tickets?sort=priority").json()
    assert [row["thread_id"] for row in body["tickets"]][0] == "p-2"


# ----------------------------------------------------------------- comments
def test_comments_are_recorded_on_the_case_and_counted_in_the_inbox(
    client: TestClient,
) -> None:
    park(client, "m-1")
    response = client.post(
        "/tickets/m-1/comments",
        json={"body": "Called the customer, waiting on the courier."},
        headers=write_headers(),
    )
    assert response.status_code == 200, response.text
    comment = response.json()["comment"]
    assert comment["author"] == "demo operator"
    assert comment["kind"] == "comment"

    listed = client.get("/tickets/m-1/comments").json()
    assert listed["count"] == 1
    assert listed["comments"][0]["id"] == comment["id"]

    ticket = client.get("/tickets/m-1").json()
    assert ticket["comments"][0]["body"] == "Called the customer, waiting on the courier."
    assert inbox_row(client, "m-1")["comments"] == 1


def test_a_comment_needs_text(client: TestClient) -> None:
    park(client, "m-2")
    blank = client.post("/tickets/m-2/comments", json={"body": "   "}, headers=write_headers())
    assert blank.status_code == 422
    empty = client.post("/tickets/m-2/comments", json={"body": ""}, headers=write_headers())
    assert empty.status_code == 422


def test_a_comment_on_an_unknown_thread_is_a_404(client: TestClient) -> None:
    response = client.post(
        "/tickets/nope/comments", json={"body": "hello"}, headers=write_headers()
    )
    assert response.status_code == 404


def test_a_decision_reason_is_kept_with_the_case(client: TestClient) -> None:
    park(client, "m-3")
    decision = client.post(
        "/tickets/m-3/approval",
        json={"decision": "approved", "note": "Damaged in transit, refunding in full."},
        headers=write_headers(),
    )
    assert decision.status_code == 200, decision.text
    comments = client.get("/tickets/m-3/comments").json()["comments"]
    reason = next(row for row in comments if row["kind"] == "decision_reason")
    assert reason["body"] == "Damaged in transit, refunding in full."
    assert reason["role"] in {"approver", "admin"}


# -------------------------------------------------------------------- roles
def test_a_reviewer_can_assign_and_comment_but_cannot_decide(
    client: TestClient, roles: dict[str, str]
) -> None:
    headers = signed_in(client, "sam@example.com", roles["password"])
    park(client, "r-1")

    assigned = client.patch("/tickets/r-1/case", json={"assignee": "Sam Reviewer"}, headers=headers)
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["operator_role"] == "reviewer"

    comment = client.post("/tickets/r-1/comments", json={"body": "Mine."}, headers=headers)
    assert comment.status_code == 200, comment.text
    assert comment.json()["comment"]["role"] == "reviewer"

    decided = client.post("/tickets/r-1/approval", json={"decision": "approved"}, headers=headers)
    assert decided.status_code == 403
    assert decided.json()["detail"]["code"] == "insufficient_role"
    # The refusal left the thread parked rather than deciding it.
    assert client.get("/tickets/r-1").json()["status"] == "awaiting_approval"


def test_a_viewer_cannot_change_a_case(client: TestClient, roles: dict[str, str]) -> None:
    headers = signed_in(client, "watch@example.com", roles["password"])
    park(client, "v-1")
    assigned = client.patch("/tickets/v-1/case", json={"priority": "high"}, headers=headers)
    assert assigned.status_code == 403
    comment = client.post("/tickets/v-1/comments", json={"body": "hi"}, headers=headers)
    assert comment.status_code == 403
    assert client.get("/tickets/v-1").json()["case"]["priority_source"] == "derived"


def test_an_approver_can_do_what_a_reviewer_can(client: TestClient, roles: dict[str, str]) -> None:
    headers = signed_in(client, "priya@example.com", roles["password"])
    park(client, "r-2")
    assigned = client.patch("/tickets/r-2/case", json={"priority": "high"}, headers=headers)
    assert assigned.status_code == 200
    decided = client.post("/tickets/r-2/approval", json={"decision": "rejected"}, headers=headers)
    assert decided.status_code == 200, decided.text


# ------------------------------------------------------------ queue, metrics
def test_the_approval_queue_lists_only_waiting_threads_oldest_first(
    client: TestClient,
) -> None:
    park(client, "q-1")
    resolve(client, "q-2")
    park(client, "q-3")

    body = client.get("/queue/approvals").json()
    assert {row["thread_id"] for row in body["approvals"]} == {"q-1", "q-3"}
    assert body["waiting"] == 2
    assert body["sla_minutes"] >= 1
    ages = [row["pending_age_seconds"] or 0 for row in body["approvals"]]
    assert ages == sorted(ages, reverse=True)

    overdue = client.get("/queue/approvals?overdue_only=true").json()
    assert overdue["waiting"] == 0


def test_metrics_count_what_the_service_recorded(client: TestClient) -> None:
    park(client, "x-1")
    park(client, "x-2")
    resolve(client, "x-3")
    client.post(
        "/tickets/x-1/approval",
        json={"decision": "approved", "note": "fine"},
        headers=write_headers(),
    )

    body = client.get("/metrics").json()
    assert body["threads"]["total"] == 3
    assert body["threads"]["by_status"]["resolved"] == 2
    assert body["approvals"]["decided"] == 1
    assert body["approvals"]["waiting"] == 1
    assert body["decisions_by_operator"][0]["operator"] == "demo operator"
    assert body["decisions_by_operator"][0]["approved"] == 1
    assert body["tools"]["calls"] >= 1
    assert isinstance(body["tools"]["by_tool"], list)
    assert body["comments"] >= 1
    assert "newest" in body["window"]


def test_metrics_survive_a_queue_with_nothing_in_it(client: TestClient) -> None:
    body = client.get("/metrics").json()
    assert body["threads"]["total"] == 0
    assert body["approvals"]["decided"] == 0
    assert body["approvals"]["median_wait_seconds"] is None
    assert body["tools"]["calls"] == 0


# ------------------------------------------------------------- durability
def test_a_case_survives_a_new_agent_and_store_instance(client: TestClient) -> None:
    from support_agent.persistence import reset_store
    from support_agent.service import reset_agent

    park(client, "d-1")
    client.patch(
        "/tickets/d-1/case",
        json={"assignee": "Sam", "priority": "high"},
        headers=write_headers(),
    )
    client.post("/tickets/d-1/comments", json={"body": "kept"}, headers=write_headers())

    # A redeploy replaces the process and the cached store; the case record and
    # the comment are on disk, so they come back with the new one.
    reset_store()
    reset_agent()

    case = cases.for_thread("d-1")
    assert case["assignee"] == "Sam"
    assert case["priority"] == "high"
    assert [row["body"] for row in cases.comments("d-1")] == ["kept"]


# --------------------------------------------------------------- validation
def test_an_empty_assignment_is_refused(client: TestClient) -> None:
    park(client, "z-1")
    response = client.patch("/tickets/z-1/case", json={}, headers=write_headers())
    assert response.status_code == 422
    assert "nothing to change" in response.json()["detail"]["message"]


def test_a_comment_that_is_too_long_is_refused(client: TestClient) -> None:
    park(client, "z-2")
    response = client.post(
        "/tickets/z-2/comments",
        json={"body": "x" * (cases.MAX_COMMENT_CHARS + 1)},
        headers=write_headers(),
    )
    assert response.status_code == 422


def test_an_unknown_comment_kind_is_refused() -> None:
    with pytest.raises(cases.BadCaseField):
        cases.add_comment("z-3", "hello", author="Sam", role="reviewer", kind="shout")
    with pytest.raises(cases.BadCaseField):
        cases.add_comment("z-3", "   ", author="Sam", role="reviewer")


def test_the_age_helper_treats_bad_input_as_unknown() -> None:
    from support_agent.service import _age_seconds

    assert _age_seconds(None) is None
    assert _age_seconds("not-a-timestamp") is None
    # A naive timestamp is read as local time rather than crashing the queue.
    assert _age_seconds("2026-12-13T10:00:00") == 0


def test_an_empty_priority_leaves_the_priority_unset(client: TestClient) -> None:
    park(client, "z-4")
    response = client.patch("/tickets/z-4/case", json={"priority": ""}, headers=write_headers())
    assert response.status_code == 422  # nothing to change, said out loud
    assigned = client.patch("/tickets/z-4/case", json={"assignee": "Sam"}, headers=write_headers())
    assert assigned.json()["case"]["priority_source"] == "derived"


def test_a_comment_over_the_limit_is_refused_before_it_is_stored() -> None:
    with pytest.raises(cases.BadCaseField) as excinfo:
        cases.add_comment("z-5", "x" * (cases.MAX_COMMENT_CHARS + 1), author="Sam", role="reviewer")
    assert str(cases.MAX_COMMENT_CHARS) in str(excinfo.value)


def test_a_cleared_field_reaches_the_database_instead_of_being_ignored() -> None:
    """The Postgres upsert must tell "not supplied" from "cleared".

    COALESCE(EXCLUDED.assignee, cases.assignee) reads as tidy and silently keeps
    the old assignee, so releasing a case answered 200 and changed nothing. Only
    the database store had the bug, which is why the file-store tests passed.
    """
    from support_agent.persistence import CASE_TABLE, _case_conflict_set

    both = _case_conflict_set(True, True)
    assert "assignee = EXCLUDED.assignee" in both
    assert "priority = EXCLUDED.priority" in both
    assert "COALESCE" not in both

    assignee_only = _case_conflict_set(True, False)
    assert "assignee = EXCLUDED.assignee" in assignee_only
    assert f"priority = {CASE_TABLE}.priority" in assignee_only

    priority_only = _case_conflict_set(False, True)
    assert f"assignee = {CASE_TABLE}.assignee" in priority_only
    assert "priority = EXCLUDED.priority" in priority_only


def test_a_damaged_comment_file_reads_as_empty_rather_than_failing(tmp_path: Path) -> None:
    from support_agent.persistence import FileDecisionStore

    store = FileDecisionStore(tmp_path)
    store.comment_path.write_text(
        'not json\n\n{"id": "c-1", "thread_id": "other", "body": "elsewhere"}\n', encoding="utf-8"
    )
    assert store.read_comments(thread_id="mine") == []
    assert store.read_comments(limit=5)[0]["thread_id"] == "other"

    store.case_path.write_text("{ this is not json", encoding="utf-8")
    assert store.get_case("anything") is None
    assert store.all_cases() == {}


def test_a_message_with_no_thread_id_gets_one() -> None:
    from support_agent.service import SupportAgent

    result = SupportAgent().handle_message("", "Where is my order ORD-1001?")
    assert result.thread_id.startswith("t-")
    assert result.status == "resolved"


def test_metrics_cut_the_queue_by_who_owns_it(client: TestClient) -> None:
    park(client, "w-1")
    park(client, "w-2")
    resolve(client, "w-3")
    client.patch("/tickets/w-1/case", json={"assignee": "Sam"}, headers=write_headers())

    body = client.get("/metrics").json()
    owners = {row["assignee"]: row for row in body["by_assignee"]}
    assert owners["Sam"]["cases"] == 1
    assert owners["Sam"]["awaiting_approval"] == 1
    assert owners["unassigned"]["cases"] == 2
    assert owners["unassigned"]["resolved"] == 1


def test_the_queue_falls_back_when_the_fast_path_cannot_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A database it cannot read must degrade to the generic listing, not fail."""
    from support_agent.service import SupportAgent

    agent = SupportAgent()
    agent.handle_message("fast-1", "Where is my order ORD-1001?")

    # No database configured: the fast path declines and the listing answers.
    monkeypatch.setenv("SUPPORT_AGENT_DATABASE_URL", "")
    assert agent._newest_per_thread_from_postgres(10) is None
    rows = agent.list_threads(limit=10)
    assert [row["thread_id"] for row in rows] == ["fast-1"]

    # A URL that cannot be reached is the same answer, not an exception.
    monkeypatch.setenv("SUPPORT_AGENT_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    assert agent._newest_per_thread_from_postgres(10) is None
    assert [row["thread_id"] for row in agent.list_threads(limit=10)] == ["fast-1"]


def test_the_decision_store_reuses_its_connection() -> None:
    """A reused connection must behave like a fresh one, including on failure."""
    from support_agent.persistence import _ReusedConnection

    class Fake:
        closed = False

        def __init__(self) -> None:
            self.executed: list[Any] = []

        def execute(self, *args: Any) -> str:
            self.executed.append(args)
            return "ok"

    fake = Fake()
    with _ReusedConnection(fake) as connection:
        assert connection.execute("SELECT 1") == "ok"
    # The context manager hands it back rather than closing it.
    assert fake.closed is False
    assert fake.executed == [("SELECT 1",)]
    # Attribute access reaches the real connection.
    assert _ReusedConnection(fake).closed is False


def test_a_store_with_no_database_declines_the_reused_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The store must not invent a connection it cannot open."""
    import psycopg

    from support_agent.persistence import PostgresDecisionStore

    monkeypatch.setenv("SUPPORT_AGENT_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    store = PostgresDecisionStore.__new__(PostgresDecisionStore)
    import threading

    store._url = "postgresql://nobody@127.0.0.1:1/none"
    store._schema = "none"
    store._lock = threading.Lock()
    store._conn = None
    store._ready = False
    # Unreachable database: the store raises rather than returning a dead handle,
    # which is what lets decision_store() fall back to files.
    with pytest.raises(psycopg.OperationalError):
        store._reused()


def test_queue_rows_read_messages_stored_as_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """A database stores the state as JSON, so the message is a dict, not an object.

    Reading only LangChain objects made every row on the live queue say "No message
    recorded" while the same code passed locally.
    """
    from support_agent.service import SupportAgent

    class JsonCheckpointer:
        def list(self, _config: Any = None) -> list[Any]:
            values = {
                "status": "resolved",
                "intent": "order_status",
                "turn": 1,
                "messages": [
                    {"type": "human", "content": "Where is my order ORD-1001?"},
                    {"type": "ai", "content": "It is on the way."},
                ],
                "tool_calls": [{"name": "order_lookup", "ok": True, "attempts": 1}],
                "approval_requested_at": "2026-12-13T10:00:00+05:30",
            }

            class Tuple:
                config = {"configurable": {"thread_id": "json-1"}}
                checkpoint = {"ts": "2026-12-13T10:00:00+00:00", "channel_values": values}

            return [Tuple()]

    agent = SupportAgent.__new__(SupportAgent)
    agent.checkpointer = cast(Any, JsonCheckpointer())
    monkeypatch.setenv("SUPPORT_AGENT_DATABASE_URL", "")
    rows = agent.list_threads(limit=5)
    assert rows[0]["customer_message"] == "Where is my order ORD-1001?"
    assert rows[0]["last_message"] == "It is on the way."
    # A resolved thread is not waiting, even though it once required approval.
    assert rows[0]["overdue"] is False
    assert rows[0]["pending_age_seconds"] is None


def test_queue_rows_read_langchains_serialised_message_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Postgres stores LangChain messages with the class in `id` and fields in `kwargs`."""
    from support_agent.service import SupportAgent

    class JsonCheckpointer:
        def list(self, _config: Any = None) -> list[Any]:
            values = {
                "status": "resolved",
                "turn": 1,
                "messages": [
                    {
                        "id": ["langchain_core", "messages", "HumanMessage"],
                        "kwargs": {"content": "Where is my order ORD-1001?", "type": "human"},
                    },
                    {
                        "id": ["langchain_core", "messages", "AIMessage"],
                        "kwargs": {"content": "It is on the way.", "type": "ai"},
                    },
                ],
            }

            class Tuple:
                config = {"configurable": {"thread_id": "json-2"}}
                checkpoint = {"ts": "2026-12-13T10:00:00+00:00", "channel_values": values}

            return [Tuple()]

    agent = SupportAgent.__new__(SupportAgent)
    agent.checkpointer = cast(Any, JsonCheckpointer())
    monkeypatch.setenv("SUPPORT_AGENT_DATABASE_URL", "")
    row = agent.list_threads(limit=5)[0]
    assert row["customer_message"] == "Where is my order ORD-1001?"
    assert row["last_message"] == "It is on the way."
    assert row["turns"] == 1


def test_queue_rows_use_the_turn_when_the_message_list_is_not_in_the_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A database keeps the conversation in a blob table; the row still has the turn."""
    from support_agent.service import SupportAgent

    class BlobCheckpointer:
        def list(self, _config: Any = None) -> list[Any]:
            values = {
                "status": "awaiting_approval",
                "turn": 2,
                "ticket": "I want a refund for ORD-1007, the lamp arrived damaged.",
                "response": "This action is staged for a human decision.",
                "requires_approval": True,
                "approval_requested_at": "2026-12-13T10:00:00+05:30",
                "pending_action": {"type": "refund", "amount": 89.0, "order_id": "ORD-1007"},
            }

            class Tuple:
                config = {"configurable": {"thread_id": "blob-1"}}
                checkpoint = {"ts": "2026-12-13T10:00:00+00:00", "channel_values": values}

            return [Tuple()]

    agent = SupportAgent.__new__(SupportAgent)
    agent.checkpointer = cast(Any, BlobCheckpointer())
    monkeypatch.setenv("SUPPORT_AGENT_DATABASE_URL", "")
    row = agent.list_threads(limit=5)[0]
    assert row["customer_message"].startswith("I want a refund for ORD-1007")
    assert row["last_message"].startswith("This action is staged")
    assert row["status"] == "awaiting_approval"
    assert row["pending_amount"] == 89.0


def test_a_parked_row_recovers_its_action_from_the_interrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A thread parked before pending_action was in state still shows its action."""
    from support_agent.service import SupportAgent

    class LegacyCheckpointer:
        def list(self, _config: Any = None) -> list[Any]:
            values = {"status": "awaiting_approval", "turn": 1, "ticket": "refund please"}

            class Tuple:
                config = {"configurable": {"thread_id": "legacy-1"}}
                checkpoint = {"ts": "2026-12-13T10:00:00+00:00", "channel_values": values}

            return [Tuple()]

    agent = SupportAgent.__new__(SupportAgent)
    agent.checkpointer = cast(Any, LegacyCheckpointer())
    agent.pending = lambda thread_id: {  # type: ignore[method-assign]
        "action": {"type": "refund", "amount": 89.0, "currency": "USD", "order_id": "ORD-1007"},
        "requested_at": "2026-12-13T10:00:00+05:30",
    }
    monkeypatch.setenv("SUPPORT_AGENT_DATABASE_URL", "")
    row = agent.list_threads(limit=5)[0]
    assert row["pending_type"] == "refund"
    assert row["pending_amount"] == 89.0
    assert row["pending_order_id"] == "ORD-1007"
