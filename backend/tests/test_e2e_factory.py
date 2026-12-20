"""Approve & Apply through FastAPI and a bare Git remote. Only GitHub is simulated."""

import shutil
from contextlib import contextmanager
from functools import partial

import pytest
from fastapi.testclient import TestClient

from app.factory_git import FactoryGitError, merge_pr, open_pr
from app.main import Settings, create_app
from app.routes.jobs import Collaborators
from tests.test_server_factory_git import DIFF, FIXED, RULES, git, proposal
from tests.test_server_factory_git import template as template
from tests.test_server_factory_git import world as world

APPLY = "/api/proposals/p1/apply"


@contextmanager
def board(world, draft):
    jobs = Collaborators(
        open_pr=partial(open_pr, repo=world.repo), merge_pr=partial(merge_pr, repo=world.repo)
    )
    app = create_app(Settings(data_dir=world.root / "data", repo=world.repo, collaborators=jobs))
    with TestClient(app) as client:
        client.portal.call(app.state.services.store.put_proposal, draft)
        yield client


def test_retry_then_approve_with_unrelated_dirty_worktree(world):
    dirty = world.write("README.md", "local edit\n")
    with board(world, proposal(status="failed")) as client:
        opened = client.post(APPLY).raise_for_status().json()
        assert opened["status"] == "needs_review"
        assert world.at_origin("main") == RULES
        message = git(world.origin, "log", "-1", "--format=%B", opened["branch"])
        assert message.startswith("fix(factory): block reads of .env\n")
        assert message.rstrip().endswith("Co-Authored-By: Grok 4.7 <noreply@x.ai>")
        for _ in range(2):
            assert client.post(APPLY).raise_for_status().json()["status"] == "applied"
        assert world.rules() == world.at_origin("main") == FIXED
        assert dirty.read_text() == "local edit\n"
        assert len(world.prs()) == 1


@pytest.mark.parametrize("protected_diff", [True, False])
def test_protected_workflow_never_published(world, protected_diff):
    target = ".github/workflows/ci.yml"
    draft = proposal(
        status="failed",
        target_file=target,
        unified_diff=DIFF.replace("factory/guardrails.yaml", target) if protected_diff else DIFF,
    )
    with board(world, draft) as client:
        response = client.post(APPLY)
        assert response.status_code == 502 and "only touch files under factory/" in response.json()["detail"]
        world.assert_nothing_published()


def test_retry_rejects_a_different_factory_patch_on_the_same_branch(world):
    (world.gh_home / "create_fails").touch()
    with pytest.raises(FactoryGitError, match="is down"):
        open_pr(proposal(), repo=world.repo)
    (world.gh_home / "create_fails").unlink()
    with pytest.raises(FactoryGitError, match="differs"):
        open_pr(proposal(unified_diff=DIFF.replace("no-env", "other")), repo=world.repo)
    assert world.prs() == []


def test_apply_rechecks_git_even_if_github_omits_a_protected_file(world):
    opened = open_pr(proposal(), repo=world.repo)
    git(world.repo, "checkout", "-q", "--detach", f"origin/{opened.branch}")
    world.write("AGENTS.md", "unexpected\n")
    git(world.repo, "add", "AGENTS.md")
    git(world.repo, "commit", "-qm", "fix: unrelated")
    git(world.repo, "push", "-q", "origin", f"HEAD:refs/heads/{opened.branch}")
    world.edit_pr(headRefOid=git(world.repo, "rev-parse", "HEAD").strip())
    with board(world, opened) as client:
        response = client.post(APPLY)
        assert response.status_code == 502 and "factory/" in response.json()["detail"]
        assert world.at_origin("main") == RULES


def test_queued_merge_is_not_applied(world):
    opened = open_pr(proposal(), repo=world.repo)
    gh = world.root / "bin/gh"
    gh.write_text(gh.read_text().split('elif command == "merge":')[0])
    with board(world, opened) as client:
        response = client.post(APPLY)
        assert response.status_code == 502 and "pending" in response.json()["detail"]
        assert client.get("/api/snapshot").json()["proposals"][0]["status"] == "needs_review"


def test_retargeted_pr_stays_open(world):
    opened = open_pr(proposal(), repo=world.repo)
    world.edit_pr(baseRefName="release")
    with pytest.raises(FactoryGitError, match="main"):
        merge_pr(opened, repo=world.repo)
    assert world.prs()[0]["state"] == "OPEN"


def test_feature_branch_sync_preserves_deleted_factory(world):
    opened = open_pr(proposal(), repo=world.repo)
    git(world.repo, "checkout", "-qb", "feat/demo")
    (world.repo / "factory/guardrails.yaml").unlink()
    with pytest.raises(FactoryGitError, match="not on main"):
        merge_pr(opened, repo=world.repo)
    assert not (world.repo / "factory/guardrails.yaml").exists()


def test_missing_gh_has_a_recovery_instruction(world):
    (world.root / "bin/gh").unlink()
    (world.root / "bin/git").symlink_to(shutil.which("git"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PATH", str(world.root / "bin"))
        with pytest.raises(FactoryGitError, match=r"install.*gh"):
            open_pr(proposal(), repo=world.repo)
    world.assert_nothing_published()


def test_github_errors_keep_credentials_out_of_the_board(world):
    gh = world.root / "bin/gh"
    token = "xai-" + "0" * 24
    gh.write_text(f"#!/bin/sh\necho 'access denied {token}' >&2\nexit 1\n")
    with board(world, proposal(status="failed")) as client:
        response = client.post(APPLY)
        assert response.status_code == 502 and "access denied" in response.json()["detail"]
        assert token not in response.text + client.get("/api/snapshot").text
