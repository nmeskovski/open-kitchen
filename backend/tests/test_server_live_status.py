"""A live run moves its linked card; a person can still move it by hand."""

import pytest

from tests.test_server import (
    NOW,
    ask,
    backfill_body,
    event_body,
    ok,
    post_events,
    run_body,
    server,
    snapshot,
    statuses,
)


def test_error_preserves_the_question_until_answered(tmp_path):
    with server(tmp_path) as http:
        question = ask(http)
        post_events(http, event_body(2, "error"), event_body(3, "done"))
        assert statuses(http) == ("needs_input", "needs_input")
        ok(http.post("/api/runs", json=run_body(status="failed", tokens_in=5)))  # a mid-run update
        assert statuses(http) == ("needs_input", "needs_input")

    with server(tmp_path) as http:
        assert statuses(http) == ("needs_input", "needs_input")
        assert snapshot(http).runs[0].ended_at is None
        assert [e["kind"] for e in ok(http.get("/api/runs/r1/events"))] == ["question", "error", "done"]
        ok(http.post(f"/api/questions/{question}/answer", json={"answer": "9000", "by": "dime"}))
        assert statuses(http) == ("running", "in_progress")
        post_events(http, event_body(4, "error"))
        assert statuses(http) == ("failed", "in_progress")


@pytest.mark.parametrize(
    ("kind", "expected"),
    [("assistant", "in_progress"), ("question", "needs_input"), ("done", "done"), ("error", "in_progress")],
)
def test_linking_follows_the_run_and_a_person_can_still_move_the_card(tmp_path, kind, expected):
    with server(tmp_path) as http:
        ok(http.post("/api/runs", json=run_body()))
        post_events(http, event_body(1, kind))
        current = snapshot(http).tasks[0]
        moved = ok(http.patch(f"/api/tasks/{current.id}", json={"status": "up_next", "assignee_id": "jakov"}))
        assert (moved["status"], moved["assignee_id"]) == ("up_next", "jakov")
        task = ok(http.post("/api/tasks", json={"title": "Destination"}))
        path = f"/api/tasks/{task['id']}"
        assert ok(http.patch(path, json={"run_id": "r1"}))["status"] == expected
        assert statuses(http)[1] == expected
        assert ok(http.patch(path, json={"run_id": None, "status": "done"}))["status"] == "done"


def test_a_manual_move_holds_until_the_agent_changes_status(tmp_path):
    with server(tmp_path) as http:
        original = ok(http.post("/api/runs", json=run_body()))
        path = f"/api/tasks/{original['task_id']}"
        assert ok(http.patch(path, json={"status": "up_next"}))["status"] == "up_next"
        ok(http.post("/api/runs", json={**original, "tokens_in": 5}))  # same status: no move
        post_events(http, event_body(1, "assistant"))
        assert ok(http.patch(path, json={"assignee_id": "jakov"}))["status"] == "up_next"
        assert statuses(http) == ("running", "up_next")
        post_events(http, event_body(2, "done"))
        assert statuses(http) == ("done", "done")
        assert ok(http.patch(path, json={"status": "in_progress"}))["status"] == "in_progress"

    with server(tmp_path) as http:
        assert statuses(http) == ("done", "in_progress")


def test_relink_moves_open_questions_without_a_second_waiting_card(tmp_path):
    with server(tmp_path) as http:
        question = ask(http)
        target = ok(http.post("/api/tasks", json={"title": "New card"}))["id"]
        ok(http.patch(f"/api/tasks/{target}", json={"run_id": "r1", "status": "done"}))
        state = snapshot(http)
        assert [t.id for t in state.tasks if t.status == "needs_input"] == [target]
        assert state.questions[0].task_id == target
        ok(http.post(f"/api/questions/{question}/answer", json={"answer": "9000", "by": "dime"}))
        assert statuses(http) == ("running", "in_progress")


def test_view_only_card_can_still_move(tmp_path):
    with server(tmp_path) as http:
        task = ok(http.post("/api/tasks", json={"title": "Imported"}))
        ok(http.post("/api/runs", json=backfill_body(task_id=task["id"])))
        assert ok(http.patch(f"/api/tasks/{task['id']}", json={"status": "up_next"}))["status"] == "up_next"


def test_bridge_usage_updates_cannot_undo_a_card_move(tmp_path):
    with server(tmp_path) as http:
        original = ok(http.post("/api/runs", json=run_body()))
        post_events(http, event_body(1, "question", text="Which port?"))
        target = ok(http.post("/api/tasks", json={"title": "Destination"}))["id"]
        ok(http.patch(f"/api/tasks/{target}", json={"run_id": "r1"}))
        updated = ok(http.post("/api/runs", json={**original, "tokens_in": 123}))
        assert (updated["tokens_in"], updated["task_id"]) == (123, target)
        assert [t.id for t in snapshot(http).tasks if t.run_id == "r1"] == [target]


@pytest.mark.parametrize("waiting", [False, True])
def test_second_bridge_gets_its_own_card_even_after_retry(tmp_path, waiting):
    with server(tmp_path) as http:
        original = ok(http.post("/api/runs", json=run_body()))["task_id"]
        if waiting:
            post_events(http, event_body(1, "question", text="Which port?"))
        second = run_body("r2", task_id=original, teammate_id="jakov", title="Review")
        assigned = ok(http.post("/api/runs", json=second))["task_id"]
        assert assigned and assigned != original

    with server(tmp_path) as http:
        assert ok(http.post("/api/runs", json=second))["task_id"] == assigned
        state = snapshot(http)
        assert {t.id: t.run_id for t in state.tasks} == {original: "r1", assigned: "r2"}
        assert statuses(http, "r2") == ("running", "in_progress")
        if waiting:
            assert statuses(http) == ("needs_input", "needs_input")
            (question,) = state.questions
            assert question.task_id == original
            with http.websocket_connect("/ws/bridge/r1") as bridge:
                ok(http.post(f"/api/questions/{question.id}/answer", json={"answer": "8000", "by": "dime"}))
                assert bridge.receive_json()["question_id"] == question.id
        assert statuses(http) == ("running", "in_progress")


def test_second_bridge_can_reuse_a_finished_card(tmp_path):
    with server(tmp_path) as http:
        card = ok(http.post("/api/runs", json=run_body()))["task_id"]
        post_events(http, event_body(1, "done"))
        assert ok(http.post("/api/runs", json=run_body("r2", task_id=card)))["task_id"] == card
        assert [task.run_id for task in snapshot(http).tasks] == ["r2"]


def test_explicit_relink_detaches_the_previous_runs_question(tmp_path):
    with server(tmp_path) as http:
        ask(http)
        task = snapshot(http).tasks[0]
        ok(http.post("/api/runs", json=run_body("r2")))
        ok(http.patch(f"/api/tasks/{task.id}", json={"run_id": "r2"}))
        state = snapshot(http)
        assert state.questions[0].task_id is None
        assert next(r for r in state.runs if r.id == "r1").task_id is None
        assert statuses(http, "r2") == ("running", "in_progress")


@pytest.mark.parametrize(
    ("final", "expected"), [("done", ("done", "done")), ("failed", ("failed", "in_progress"))]
)
def test_a_bridge_that_exits_unanswered_settles_its_question(tmp_path, final, expected):
    """The bridge's last post carries `ended_at`: nobody is left to take an answer."""
    with server(tmp_path) as http:
        question = ask(http)
        ok(http.post("/api/runs", json=run_body(status=final, ended_at=NOW)))
        state = snapshot(http)
        assert statuses(http) == expected
        assert state.runs[0].ended_at is not None
        assert [(q.status, q.answered_by) for q in state.questions] == [("answered", None)]
        late = http.post(f"/api/questions/{question}/answer", json={"answer": "9000", "by": "dime"})
        assert late.status_code == 409

    with server(tmp_path) as http:
        assert statuses(http) == expected


@pytest.mark.parametrize("status", ["needs_input", "running"])
def test_a_final_post_that_still_claims_to_wait_ends_the_run(tmp_path, status):
    with server(tmp_path) as http:
        ask(http)
        ok(http.post("/api/runs", json=run_body(status=status, ended_at=NOW)))
        assert statuses(http) == ("done", "done")
        assert [q.status for q in snapshot(http).questions] == ["answered"]


def test_a_final_post_cannot_hide_a_failure(tmp_path):
    with server(tmp_path) as http:
        ok(http.post("/api/runs", json=run_body()))
        post_events(http, event_body(1, "error"))
        ok(http.post("/api/runs", json=run_body(status="done", ended_at=NOW)))
        assert statuses(http) == ("failed", "in_progress")


@pytest.mark.parametrize("via", ["link", "relink"])
def test_linking_a_waiting_card_to_an_imported_run_resets_it(tmp_path, via):
    with server(tmp_path) as http:
        ask(http)
        card = snapshot(http).tasks[0]
        assert card.status == "needs_input"
        ok(http.post("/api/runs", json=backfill_body()))
        if via == "relink":
            ok(http.patch(f"/api/tasks/{card.id}", json={"run_id": None}))
            ok(http.patch(f"/api/tasks/{card.id}", json={"status": "needs_input"}))
        moved = ok(http.patch(f"/api/tasks/{card.id}", json={"run_id": "b1"}))
        assert (moved["status"], moved["run_id"]) == ("up_next", "b1")
        assert ok(http.patch(f"/api/tasks/{card.id}", json={"status": "done"}))["status"] == "done"
