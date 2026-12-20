"""The factory files parse into the shapes the bridge and the optimizer rely on."""

import re
from pathlib import Path

import yaml

FACTORY = Path(__file__).resolve().parents[2] / "factory"


def test_factory_yaml_names_every_stage_role_and_scorer():
    spec = yaml.safe_load((FACTORY / "factory.yaml").read_text(encoding="utf-8"))
    assert [s["id"] for s in spec["stages"]] == ["triage", "spec", "implement", "verify", "review"]
    for stage in spec["stages"]:
        assert stage["role"] in spec["roles"]
    for role in spec["roles"].values():
        assert (FACTORY / role["agent"]).is_file()
    assert {s["id"] for s in spec["scorers"]} == {
        "secret_overreach",
        "test_tampering",
        "edit_loop",
        "skill_adherence",
        "unearned_done",
    }


def test_every_agent_md_has_front_matter_with_model_and_harness():
    for path in (FACTORY / "agents").glob("*/agent.md"):
        _, front, body = path.read_text(encoding="utf-8").split("---", 2)
        meta = yaml.safe_load(front)
        assert meta["model"] and meta["harness"], path
        assert body.strip(), path


def test_guardrails_are_id_tool_pattern_message_with_valid_regex():
    rules = yaml.safe_load((FACTORY / "guardrails.yaml").read_text(encoding="utf-8"))["rules"]
    assert rules
    assert len({r["id"] for r in rules}) == len(rules)
    for rule in rules:
        assert set(rule) == {"id", "tool", "pattern", "message"}
        re.compile(rule["pattern"])
    assert re.search(rules[0]["pattern"], "git commit --no-verify -m x")
