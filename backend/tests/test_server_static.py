"""One port serves the board's static build next to /api and /ws."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import Settings, create_app


def settings_for(repo: Path) -> Settings:
    return Settings(data_dir=repo / "data", repo=repo, settle_s=0.02)


def build_board(repo: Path) -> None:
    out = repo / "frontend" / "out"
    (out / "runs" / "detail").mkdir(parents=True)
    (out / "index.html").write_text("<!doctype html><title>Board</title>")
    (out / "runs" / "detail" / "index.html").write_text("<!doctype html><title>Run detail</title>")


def test_the_board_api_and_socket_share_one_port(tmp_path: Path) -> None:
    build_board(tmp_path)
    with TestClient(create_app(settings_for(tmp_path))) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert page.headers["content-type"].startswith("text/html")
        assert "<title>Board</title>" in page.text

        detail = client.get("/runs/detail/?id=cc-1")
        assert detail.status_code == 200
        assert "<title>Run detail</title>" in detail.text

        snapshot = client.get("/api/snapshot")
        assert snapshot.status_code == 200
        assert snapshot.json()["mode"] == "live"

        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "snapshot"

        miss = client.get("/api/nope")
        assert miss.status_code == 404
        assert miss.json() == {"detail": "Not Found"}


def test_without_a_build_the_server_runs_api_only(tmp_path: Path) -> None:
    with TestClient(create_app(settings_for(tmp_path))) as client:
        assert client.get("/").status_code == 404
        assert client.get("/api/snapshot").status_code == 200
