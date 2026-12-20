"""Retries within one HTTP request must agree with the timeline after restart."""

from tests.test_server import event_body, run_body, server, snapshot


def test_duplicate_sequence_keeps_the_accepted_event_on_disk(tmp_path):
    first = event_body(1, "question", text="Which port?")
    duplicate = event_body(1, "done")
    with server(tmp_path) as http:
        http.post("/api/runs", json=run_body()).raise_for_status()
        result = http.post("/api/runs/r1/events", json=[first, duplicate])
        assert result.json() == {"accepted": 1}
        timeline = http.get("/api/runs/r1/events").json()
        assert [event["kind"] for event in timeline] == ["question"]

    with server(tmp_path) as http:
        assert http.get("/api/runs/r1/events").json() == timeline
        assert snapshot(http).questions[0].prompt == "Which port?"
