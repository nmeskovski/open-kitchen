from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import Settings, create_app
from app.replay import Recorder
from tests.test_server_replay import _make_run, _make_snapshot
from tests.test_server_static import build_board


@pytest.mark.parametrize("path", ["/api/health", "/health"])
@pytest.mark.parametrize("mode", ["live", "replay"])
@pytest.mark.parametrize("built", [False, True])
def test_health(tmp_path: Path, path: str, mode: str, built: bool) -> None:
    if built:
        build_board(tmp_path)
    else:
        (tmp_path / "frontend" / "out").mkdir(parents=True)

    replay = None
    if mode == "replay":
        replay = tmp_path / "session.jsonl"
        snapshot = _make_snapshot(runs=[_make_run(), _make_run("r2")])
        Recorder(replay, snapshot, []).close()

    settings = Settings(repo=tmp_path, data_dir=tmp_path / "data", replay_file=replay)
    with TestClient(create_app(settings)) as client:
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "mode": mode,
            "runs": 2 if replay else 0,
            "tasks": 1 if replay else 0,
            "scores": 1 if replay else 0,
            "proposals": 1 if replay else 0,
            "grok_spend_usd": 0.15 if replay else 0.0,
            "ui_built": built,
        }
