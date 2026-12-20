"""FACTORY_TEAM decides who is on the board."""

import pytest
from fastapi.testclient import TestClient

from app.main import Settings, create_app
from app.state import DEFAULT_TEAM, parse_team


def test_parses_ids_names_and_optional_roles():
    team = parse_team("ana:Ana:Backend, ben:Ben Li:Design: web, cy:Cy,")
    assert [(t.id, t.name, t.role) for t in team] == [
        ("ana", "Ana", "Backend"),
        ("ben", "Ben Li", "Design: web"),
        ("cy", "Cy", ""),
    ]


def test_default_team_is_valid():
    assert [t.id for t in parse_team(DEFAULT_TEAM)] == ["nikola", "dime", "taskov", "jakov"]


@pytest.mark.parametrize("text", ["", " , ", "ana", ":Ana", "ana:", "ana:Ana, ana:Ana B"])
def test_rejects_unusable_teams(text):
    with pytest.raises(ValueError, match="FACTORY_TEAM"):
        parse_team(text)


def test_server_uses_the_team_set_after_import(monkeypatch, tmp_path):
    monkeypatch.setenv("FACTORY_TEAM", "ana:Ana:Backend, ben:Ben")
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        assert [t["id"] for t in client.get("/api/snapshot").json()["teammates"]] == ["ana", "ben"]
