"""factory_git against real git, a local bare `origin` and a fake `gh`. No network."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.factory_git import (
    FactoryGitError,
    LocalSyncFailed,
    _check_changes,
    list_factory_files,
    merge_pr,
    open_pr,
)
from app.schemas import Proposal

SLUG = "acme-test/widgets"
RULES = "rules:\n  - id: one\n    tool: Bash\n"
DIFF = """\
--- a/factory/guardrails.yaml
+++ b/factory/guardrails.yaml
@@ -1,3 +1,4 @@
 rules:
   - id: one
     tool: Bash
+  - id: no-env
"""

FAKE_GH = """\
import json, os, subprocess, sys
from pathlib import Path

home = Path(os.environ["FAKE_GH_HOME"])
args = sys.argv[1:]
with (home / "calls.jsonl").open("a") as calls:
    calls.write(json.dumps(args) + "\\n")
state = home / "prs.json"
prs = json.loads(state.read_text()) if state.exists() else []
opt = lambda name: args[args.index(name) + 1]

def git(*argv):
    argv = ["git", "-C", str(home / "clone"), *argv]
    return subprocess.run(argv, check=True, capture_output=True, text=True).stdout

command = args[1]
if command == "list":
    print(json.dumps([pr for pr in prs if pr["headRefName"] == opt("--head")]))
elif command == "create":
    if (home / "create_fails").exists():
        sys.exit("GraphQL: https://user:hunter2@github.com is down")
    n = len(prs) + 1
    git("fetch", "-q", "origin")
    head = opt("--head")
    prs.append({
        "number": n, "url": f"https://github.com/acme-test/widgets/pull/{n}", "state": "OPEN",
        "isCrossRepository": False, "headRefName": head,
        "headRefOid": git("rev-parse", f"origin/{head}").strip(),
        "files": [{"path": p} for p in git("diff", "--name-only", f"origin/main...origin/{head}").split()],
        "title": opt("--title"), "body": Path(opt("--body-file")).read_text(),
    })
    state.write_text(json.dumps(prs))
    print(prs[-1]["url"])
elif command == "view":
    print(json.dumps(prs[int(args[2]) - 1]))
elif command == "merge":
    pr = prs[int(args[2]) - 1]
    if pr["state"] != "OPEN" or opt("--match-head-commit") != pr["headRefOid"]:
        sys.exit("not mergeable")
    git("fetch", "-q", "origin")
    git("checkout", "-q", "--detach", "origin/main")
    git("merge", "-q", "--squash", pr["headRefOid"])
    git("commit", "-q", "-m", pr["title"])
    git("push", "-q", "origin", "HEAD:refs/heads/main")
    pr["state"] = "MERGED"
    state.write_text(json.dumps(prs))
    if (home / "merge_reports_failure").exists():
        sys.exit("connection reset")
"""


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class World:
    """A clone of a local bare origin whose URL looks like GitHub, plus the fake gh's state."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.origin, self.repo = root / "origin.git", root / "repo"
        self.gh_home, self.tmp = root / "gh", root / "tmp"

    def build(self) -> None:
        root = self.root
        self.gh_home.mkdir()
        self.tmp.mkdir()
        git(root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(root, "init", "-q", "-b", "main", str(self.repo))
        self.set_identity(self.repo)
        git(self.repo, "remote", "add", "origin", f"https://github.com/{SLUG}.git")
        git(self.repo, "config", f"url.{self.origin}.insteadOf", f"https://github.com/{SLUG}.git")
        self.write("factory/guardrails.yaml", RULES)
        self.write("README.md", "hello\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "chore: init")
        git(self.repo, "push", "-q", "origin", "main")
        git(root, "clone", "-q", str(self.origin), str(self.gh_home / "clone"))
        self.set_identity(self.gh_home / "clone")

    def copy_to(self, root: Path) -> World:
        """Copying is much faster than running the dozen git commands of `build` per test."""
        shutil.copytree(self.root, root, dirs_exist_ok=True, symlinks=True)
        copy = World(root)
        for config in (copy.repo / ".git/config", copy.gh_home / "clone/.git/config"):
            config.write_text(config.read_text().replace(str(self.origin), str(copy.origin)))
        return copy

    @staticmethod
    def set_identity(repo: Path) -> None:
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "test@example.com")

    def write(self, path: str, text: str) -> Path:
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        return file

    def rules(self) -> str:
        return (self.repo / "factory/guardrails.yaml").read_text()

    def branches(self) -> list[str]:
        return git(self.origin, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()

    def at_origin(self, ref: str, path: str = "factory/guardrails.yaml") -> str:
        return git(self.origin, "show", f"{ref}:{path}")

    def prs(self) -> list[dict]:
        state = self.gh_home / "prs.json"
        return json.loads(state.read_text()) if state.exists() else []

    def edit_pr(self, **changes: object) -> None:
        prs = self.prs()
        prs[0].update(changes)
        (self.gh_home / "prs.json").write_text(json.dumps(prs))

    def assert_no_leftovers(self) -> None:
        assert git(self.repo, "worktree", "list", "--porcelain").count("worktree ") == 1
        assert list(self.tmp.iterdir()) == []

    def assert_nothing_published(self) -> None:
        assert self.branches() == ["main"]
        assert self.prs() == []
        self.assert_no_leftovers()


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> World:
    template = World(tmp_path_factory.mktemp("template"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        patch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        patch.setenv("GIT_ALLOW_PROTOCOL", "file")
        template.build()
    return template


@pytest.fixture
def world(template: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(f"#!{sys.executable}\n{FAKE_GH}")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_HOME", str(tmp_path / "gh"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")  # git itself refuses any network remote
    world = template.copy_to(tmp_path)
    monkeypatch.setattr("tempfile.tempdir", str(world.tmp))
    return world


def proposal(**changes: object) -> Proposal:
    fields: dict[str, object] = {
        "id": "p1",
        "cluster_id": "c1",
        "title": "Block reads of .env",
        "problem": "Agents read `.env`; $(touch pwned) @someone",
        "solution": "Add a rule. Closes #3",
        "kind": "guardrail",
        "target_file": "factory/guardrails.yaml",
        "unified_diff": DIFF,
        "created_at": datetime.now(UTC),
    }
    return Proposal.model_validate(fields | changes)


# --- open_pr ---


def test_open_pr_pushes_the_fix_and_opens_a_pull_request(world: World) -> None:
    original = proposal()
    opened = open_pr(original, repo=world.repo)

    assert (opened.status, opened.branch, opened.pr_number) == ("needs_review", "factory/fix-p1", 1)
    assert opened.pr_url == f"https://github.com/{SLUG}/pull/1"
    assert original.status == "drafting"
    assert world.at_origin("factory/fix-p1") == RULES + "  - id: no-env\n"
    assert world.rules() == RULES  # nothing changes locally until the merge
    subject = git(world.origin, "log", "-1", "--format=%s", "factory/fix-p1").strip()
    assert subject == world.prs()[0]["title"] == "fix(factory): block reads of .env"
    body = world.prs()[0]["body"]
    assert "$(touch pwned)" in body and "`factory/guardrails.yaml`" in body
    assert "@someone" not in body and "#3" not in body
    world.assert_no_leftovers()


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("feat(x)!: Add\n\nrule.", "fix(factory): add rule"),
        ("API keys\x00 leak", "fix(factory): API keys leak"),
        ("\n", "fix(factory): apply proposal p1"),
        ("word " * 40, "fix(factory): " + " ".join(["word"] * 11)),
        ("x" * 200, "fix(factory): " + "x" * 58),
    ],
)
def test_title_is_one_short_conventional_line(world: World, title: str, expected: str) -> None:
    open_pr(proposal(title=title), repo=world.repo)
    assert world.prs()[0]["title"] == expected


@pytest.mark.parametrize(
    "diff",
    [
        DIFF.replace("-1,3 +1,4", "-1,9 +1,2"),
        DIFF.rstrip("\n"),
        DIFF + "\n\n",
        DIFF.replace("\n", "\r\n"),
        f"```diff\n{DIFF}```\n",
        DIFF.replace("a/factory", "factory").replace("b/factory", "factory"),
        "diff --git a/factory/guardrails.yaml b/factory/guardrails.yaml\nindex 1234567..89abcde 100644\n"
        + DIFF,
        DIFF.replace("no-env\n", "no-env  \n"),
    ],
    ids=[
        "counts",
        "no-newline",
        "blank-lines",
        "crlf",
        "fenced",
        "no-prefix",
        "git-header",
        "trailing-space",
    ],
)
def test_sloppy_but_unambiguous_diffs_apply(world: World, diff: str) -> None:
    open_pr(proposal(unified_diff=diff), repo=world.repo)
    assert world.at_origin("factory/fix-p1") == RULES + "  - id: no-env\n"


def test_new_file(world: World) -> None:
    diff = "--- /dev/null\n+++ b/factory/agents/dev/agent.md\n@@ -0,0 +1 @@\n+Run the check.\n"
    open_pr(proposal(unified_diff=diff), repo=world.repo)
    assert world.at_origin("factory/fix-p1", "factory/agents/dev/agent.md") == "Run the check.\n"


NEW = "@@ -0,0 +1 @@\n+x\n"
README = "--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-hello\n+bye\n"


@pytest.mark.parametrize(
    "diff",
    [
        README,
        "diff --git a/factory/guardrails.yaml b/factory/guardrails.yaml\n"
        + DIFF
        + "diff --git a/README.md b/README.md\n"
        + README,
        DIFF + README,
        f"--- /dev/null\n+++ b/factory/../evil\n{NEW}",
        f"--- /dev/null\n+++ b/../evil\n{NEW}",
        f"--- /dev/null\n+++ /tmp/evil\n{NEW}",
        f"--- /dev/null\n+++ b/Factory/evil\n{NEW}",
        f"--- /dev/null\n+++ b/factory-evil/x\n{NEW}",
        "diff --git a/README.md b/factory/r\nsimilarity index 100%\n"
        "rename from README.md\nrename to factory/r\n",
        "diff --git a/README.md b/factory/r\nsimilarity index 100%\ncopy from README.md\ncopy to factory/r\n",
        "diff --git a/factory/l b/factory/l\nnew file mode 120000\n--- /dev/null\n+++ b/factory/l\n"
        "@@ -0,0 +1 @@\n+../.env\n\\ No newline at end of file\n",
        "diff --git a/factory/guardrails.yaml b/factory/guardrails.yaml\nold mode 100644\nnew mode 100755\n"
        + DIFF,
        "",
        " \n\n",
        "I would add a rule.",
        "--- a/factory/guardrails.yaml\n+++ b/factory/guardrails.yaml\n@@ -1,3 +1,3 @@\n"
        " rules:\n   - id: one\n     tool: Bash\n",
        DIFF.replace("   - id: one", "   - id: other"),
        DIFF.replace("+  - id: no-env", "+  - id: no-env\ngarbage"),
    ],
)
def test_bad_diffs_are_rejected_and_nothing_is_published(world: World, diff: str) -> None:
    with pytest.raises(FactoryGitError):
        open_pr(proposal(unified_diff=diff), repo=world.repo)
    world.assert_nothing_published()


def test_diff_cannot_write_through_a_symlink_in_factory(world: World) -> None:
    (world.repo / "factory/out").symlink_to("..")
    git(world.repo, "add", ".")
    git(world.repo, "commit", "-q", "-m", "chore: link")
    git(world.repo, "push", "-q", "origin", "main")
    with pytest.raises(FactoryGitError):
        open_pr(proposal(unified_diff=f"--- /dev/null\n+++ b/factory/out/evil\n{NEW}"), repo=world.repo)
    world.assert_nothing_published()


@pytest.mark.parametrize("bad_id", ["../main", "a b", "-x", "a..b", "x.lock", "x\n"])
def test_unsafe_proposal_id_is_rejected(world: World, bad_id: str) -> None:
    with pytest.raises(FactoryGitError, match="branch name"):
        open_pr(proposal(id=bad_id), repo=world.repo)
    world.assert_nothing_published()


def test_retry_returns_the_open_pull_request(world: World) -> None:
    draft = proposal()
    assert open_pr(draft, repo=world.repo) == open_pr(draft, repo=world.repo)
    assert len(world.prs()) == 1


def test_retry_after_a_crash_between_push_and_pr_reuses_the_branch(world: World) -> None:
    (world.gh_home / "create_fails").touch()
    with pytest.raises(FactoryGitError) as failure:
        open_pr(proposal(), repo=world.repo)
    assert "is down" in str(failure.value) and "hunter2" not in str(failure.value)
    world.assert_no_leftovers()
    pushed = git(world.origin, "rev-parse", "factory/fix-p1")

    (world.gh_home / "create_fails").unlink()
    assert open_pr(proposal(), repo=world.repo).pr_number == 1
    assert git(world.origin, "rev-parse", "factory/fix-p1") == pushed


def test_retry_with_a_leftover_local_branch(world: World) -> None:
    git(world.repo, "branch", "factory/fix-p1")
    assert open_pr(proposal(), repo=world.repo).pr_number == 1


def test_existing_remote_branch_with_other_changes_is_rejected(world: World) -> None:
    git(world.repo, "checkout", "-q", "-b", "factory/fix-p1")
    world.write("README.md", "changed\n")
    git(world.repo, "commit", "-q", "-am", "fix: sneak")
    git(world.repo, "push", "-q", "origin", "factory/fix-p1")
    with pytest.raises(FactoryGitError, match="only touch files under factory/"):
        open_pr(proposal(), repo=world.repo)
    assert world.prs() == []


def test_closed_pull_request_is_not_reopened(world: World) -> None:
    open_pr(proposal(), repo=world.repo)
    world.edit_pr(state="CLOSED")
    with pytest.raises(FactoryGitError, match="closed"):
        open_pr(proposal(), repo=world.repo)


def test_worktree_is_removed_when_the_commit_hook_refuses(world: World) -> None:
    hook = world.repo / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho secret found >&2\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(FactoryGitError, match="secret found"):
        open_pr(proposal(), repo=world.repo)
    world.assert_nothing_published()


def test_fixes_made_by_a_commit_hook_are_committed(world: World) -> None:
    hook = world.repo / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(
        "#!/bin/sh\ngrep -q fixed factory/guardrails.yaml && exit 0\n"
        "echo '# fixed' >> factory/guardrails.yaml\nexit 1\n"
    )
    hook.chmod(0o755)
    open_pr(proposal(), repo=world.repo)
    assert world.at_origin("factory/fix-p1").endswith("no-env\n# fixed\n")


# --- merge_pr ---

FIXED = RULES + "  - id: no-env\n"


def test_merge_on_main_pulls(world: World) -> None:
    applied = merge_pr(open_pr(proposal(), repo=world.repo), repo=world.repo)
    assert applied.status == "applied"
    assert world.at_origin("main") == world.rules() == FIXED
    assert git(world.repo, "rev-parse", "main") == git(world.origin, "rev-parse", "main")
    assert git(world.repo, "status", "--porcelain") == ""


def test_merge_on_another_branch_updates_only_factory_each_time(world: World) -> None:
    git(world.repo, "checkout", "-q", "-b", "feat/server")
    world.write("README.md", "my edit\n")
    head = git(world.repo, "rev-parse", "HEAD")

    merge_pr(open_pr(proposal(), repo=world.repo), repo=world.repo)
    assert world.rules() == FIXED

    # factory/ now differs from HEAD because of the first sync; the second must still land.
    diff = "--- /dev/null\n+++ b/factory/new.md\n@@ -0,0 +1 @@\n+hi\n"
    merge_pr(open_pr(proposal(id="p2", unified_diff=diff), repo=world.repo), repo=world.repo)
    assert (world.repo / "factory/new.md").read_text() == "hi\n"

    assert world.rules() == FIXED
    assert (world.repo / "README.md").read_text() == "my edit\n"
    assert git(world.repo, "rev-parse", "HEAD") == head
    assert git(world.repo, "diff", "--cached", "--name-only") == ""
    world.assert_no_leftovers()


@pytest.mark.parametrize("branch", ["main", "feat/server"])
@pytest.mark.parametrize("dirty", ["factory/guardrails.yaml", "factory/untracked.md"])
def test_uncommitted_factory_changes_are_kept(world: World, branch: str, dirty: str) -> None:
    opened = open_pr(proposal(), repo=world.repo)
    if branch != "main":
        git(world.repo, "checkout", "-q", "-b", branch)
    file = world.write(dirty, "mine\n")
    with pytest.raises(LocalSyncFailed, match=r"is merged.*not on main"):
        merge_pr(opened, repo=world.repo)
    assert file.read_text() == "mine\n"
    assert world.at_origin("main") == FIXED


def test_factory_files_committed_only_on_this_branch_are_kept(world: World) -> None:
    opened = open_pr(proposal(), repo=world.repo)
    git(world.repo, "checkout", "-q", "-b", "feat/server")
    file = world.write("factory/mine.md", "mine\n")
    git(world.repo, "add", ".")
    git(world.repo, "commit", "-q", "-m", "feat: mine")
    with pytest.raises(LocalSyncFailed):
        merge_pr(opened, repo=world.repo)
    assert file.read_text() == "mine\n"
    assert git(world.repo, "status", "--porcelain") == ""


def test_merging_again_repairs_a_failed_local_sync(world: World) -> None:
    opened = open_pr(proposal(), repo=world.repo)
    world.write("factory/guardrails.yaml", "mine\n")
    with pytest.raises(LocalSyncFailed):
        merge_pr(opened, repo=world.repo)
    git(world.repo, "restore", "factory")
    assert merge_pr(opened, repo=world.repo).status == "applied"
    assert world.rules() == FIXED


@pytest.mark.parametrize(
    "raw",
    [
        ":100644 100644 a b M\0backend/app/main.py\0",
        ":100644 100755 a b M\0factory/x\0",
        ":000000 120000 a b A\0factory/link\0",
        "",
    ],
)
def test_what_git_staged_is_checked_too(raw: str) -> None:
    with pytest.raises(FactoryGitError):
        _check_changes(raw)


def test_model_text_cannot_close_issues_or_ping_people(world: World) -> None:
    text = "Fixes #3, fixes GH-3, closes https://github.com/a/b/issues/3, thanks @someone"
    open_pr(proposal(title="block reads, fixes #3", problem=text), repo=world.repo)
    pr = world.prs()[0]
    for trigger in ("#3", "GH-3", "github.com/a/b", "@someone"):
        assert trigger not in pr["title"] + pr["body"]


def test_merging_twice_is_a_success(world: World) -> None:
    opened = open_pr(proposal(), repo=world.repo)
    merge_pr(opened, repo=world.repo)
    assert merge_pr(opened, repo=world.repo).status == "applied"


def test_merge_that_landed_despite_an_error_is_a_success(world: World) -> None:
    opened = open_pr(proposal(), repo=world.repo)
    (world.gh_home / "merge_reports_failure").touch()
    assert merge_pr(opened, repo=world.repo).status == "applied"
    assert world.rules() == FIXED


@pytest.mark.parametrize(
    "change",
    [
        {"state": "CLOSED"},
        {"headRefName": "feat/other"},
        {"isCrossRepository": True},
        {"files": [{"path": "factory/x"}, {"path": "backend/app/main.py"}]},
    ],
)
def test_merge_refuses_a_pull_request_that_is_not_the_fix(world: World, change: dict[str, object]) -> None:
    opened = open_pr(proposal(), repo=world.repo)
    world.edit_pr(**change)
    with pytest.raises(FactoryGitError):
        merge_pr(opened, repo=world.repo)
    assert world.at_origin("main") == RULES


def test_merge_needs_a_pull_request(world: World) -> None:
    with pytest.raises(FactoryGitError, match="no pull request"):
        merge_pr(proposal(), repo=world.repo)


# --- list_factory_files ---


@pytest.mark.parametrize(
    "remote",
    [
        "https://github.com/acme-test/widgets.git",
        "https://github.com/acme-test/widgets",
        "https://user:token@github.com/acme-test/widgets.git",
        "git@github.com:acme-test/widgets.git",
        "ssh://git@github.com/acme-test/widgets.git",
        "ssh://git@ssh.github.com:443/acme-test/widgets.git",
    ],
)
def test_github_url_from_remote(world: World, remote: str) -> None:
    git(world.repo, "remote", "set-url", "origin", remote)
    (file,) = list_factory_files(repo=world.repo)
    assert file.github_url == "https://github.com/acme-test/widgets/blob/main/factory/guardrails.yaml"


def test_lists_sorted_text_files_only(world: World) -> None:
    world.write(".gitignore", ".env\n")
    world.write("factory/.env", "KEY=secret\n")
    world.write("factory/agents/dev/agent.md", "é\n")
    (world.repo / "factory/bin").write_bytes(b"\xff\xfe\x00")
    (world.repo / "factory/link").symlink_to("../README.md")
    (world.repo / "factory/dir").symlink_to("agents")
    files = list_factory_files(repo=world.repo)
    assert [(f.path, f.content) for f in files] == [
        ("factory/agents/dev/agent.md", "é\n"),
        ("factory/guardrails.yaml", RULES),
    ]


def test_missing_factory_is_empty(world: World) -> None:
    git(world.repo, "rm", "-rq", "factory")
    assert list_factory_files(repo=world.repo) == []


def test_unrecognised_origin_is_an_error(world: World) -> None:
    git(world.repo, "remote", "set-url", "origin", "https://gitlab.com/a/b.git")
    with pytest.raises(FactoryGitError, match="not a GitHub repository"):
        open_pr(proposal(), repo=world.repo)
