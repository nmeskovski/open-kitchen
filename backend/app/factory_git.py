"""Turn a Proposal into a real GitHub pull request on `factory/`, then merge it.

Synchronous: the server calls these functions through `asyncio.to_thread`.

The diff comes from a model, so it is untrusted. It is checked twice: once as text, and
once against what git actually staged. The commit is made in a temporary detached worktree
and pushed straight to the proposal's remote branch, so a crash leaves no local branch
behind and a retry only has to look at GitHub.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
import threading
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel, TypeAdapter, ValidationError

from app.schemas import FactoryFile, Proposal
from bridge.redact import redact_text

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
FACTORY = "factory"
MAIN = "refs/remotes/origin/main"

LOCAL_TIMEOUT_S = 30
NETWORK_TIMEOUT_S = 60
COMMIT_TIMEOUT_S = 180  # the first run of the pre-commit hooks installs their environments
TITLE_MAX = 72
CO_AUTHOR = "Co-Authored-By: Grok 4.7 <noreply@x.ai>"

# Fetches and worktree changes in one clone contend for git's ref locks.
_lock = threading.Lock()


class FactoryGitError(RuntimeError):
    """A git or GitHub step failed. The message is safe to show in the UI."""


class _PullRequest(BaseModel):
    number: int
    url: str
    state: Literal["OPEN", "MERGED", "CLOSED"]
    isCrossRepository: bool = False


class _ChangedFile(BaseModel):
    path: str


class _PullRequestDetail(_PullRequest):
    baseRefName: str = "main"
    headRefName: str
    headRefOid: str
    files: list[_ChangedFile]


class LocalSyncFailed(FactoryGitError):
    """The PR is merged on GitHub, but `factory/` on this laptop is still the old version."""


_PullRequests = TypeAdapter(list[_PullRequest])


# --- public interface ---


def open_pr(proposal: Proposal, *, repo: Path = REPO_ROOT) -> Proposal:
    """Open the pull request for `proposal`, or return the one a previous attempt opened."""
    _path_level(proposal.target_file)
    branch = _branch_name(proposal)
    patches, strip = _parse_diff(proposal.unified_diff)
    with _lock:
        slug = _github_slug(repo)
        pr = _find_pr(repo, slug, branch)
        if pr is None:
            if _git(repo, "ls-remote", "--heads", "origin", f"refs/heads/{branch}", network=True).strip():
                # A previous attempt pushed the branch but did not get as far as the PR.
                _verify_branch(repo, branch, patches, strip)
            else:
                _fetch(repo, "main")
                _push_fix(repo, proposal, branch, patches, strip)
            pr = _create_pr(repo, slug, branch, proposal)
        elif pr.state == "CLOSED":
            raise FactoryGitError(f"PR #{pr.number} for this proposal was closed without merging; reopen it")
        elif pr.state == "OPEN":
            _verify_branch(repo, branch, patches, strip, _view_pr(repo, slug, pr.number).headRefOid)
    return proposal.model_copy(
        update={"branch": branch, "pr_number": pr.number, "pr_url": pr.url, "status": "needs_review"}
    )


def merge_pr(proposal: Proposal, *, repo: Path = REPO_ROOT) -> Proposal:
    """Squash-merge the proposal's pull request and bring `factory/` on disk up to date.

    Safe to repeat. Raises `LocalSyncFailed` when only the second half failed.
    """
    if proposal.pr_number is None:
        raise FactoryGitError("this proposal has no pull request to merge")
    _path_level(proposal.target_file)
    branch = _branch_name(proposal)
    with _lock:
        slug = _github_slug(repo)
        pr = _view_pr(repo, slug, proposal.pr_number)
        if pr.headRefName != branch or pr.isCrossRepository:
            raise FactoryGitError(f"PR #{pr.number} does not belong to this proposal (expected {branch})")
        if pr.state == "CLOSED":
            raise FactoryGitError(f"PR #{pr.number} was closed without merging; reopen it first")
        if pr.state == "OPEN":
            _merge(repo, slug, pr, proposal)
        try:
            _sync_factory(repo)
        except (FactoryGitError, OSError) as error:
            raise LocalSyncFailed(
                f"PR #{pr.number} is merged, but {FACTORY}/ on this laptop was not updated: {error}"
            ) from error
    return proposal.model_copy(update={"status": "applied"})


def list_factory_files(*, repo: Path = REPO_ROOT) -> list[FactoryFile]:
    """Every text file under `factory/` that git does not ignore, sorted by path."""
    if not (repo / FACTORY).is_dir():
        return []
    listed = _git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", FACTORY)
    texts = {
        path: text for path in listed.split("\0") if path and (text := _read_text(repo / path)) is not None
    }
    if not texts:
        return []
    base = f"https://github.com/{_github_slug(repo)}/blob/main"
    return [
        FactoryFile(path=path, content=text, github_url=f"{base}/{quote(path)}")
        for path, text in sorted(texts.items())
    ]


def _read_text(path: Path) -> str | None:
    if path.is_symlink() or not path.is_file():
        return None
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return None if "\0" in text else text


# --- the untrusted diff ---

_FORBIDDEN_HEADERS = (
    "rename ",
    "copy ",
    "similarity ",
    "dissimilarity ",
    "old mode ",
    "new mode ",
    "GIT binary patch",
    "Binary files ",
)


def _parse_diff(diff: str) -> tuple[list[str], int]:
    """Check the diff text and return the patch variants to try, plus git's `-p` level.

    The two variants differ only in trailing blank lines: `git apply --recount` reads them
    as context, and they may be either real context or padding from the model.
    """
    text = diff.replace("\r\n", "\n")
    fenced = re.fullmatch(r"\s*```[\w-]*\n(.*?)\n```\s*", text, re.DOTALL)
    text = (fenced.group(1) if fenced else text).lstrip("\n")
    if not text.strip():
        raise FactoryGitError("the proposal's diff is empty")

    levels: set[int] = set()
    in_hunk = False
    hunks = 0
    for line in text.split("\n"):
        if line.startswith("diff --git "):
            in_hunk = False
            levels.update(_path_level(path) for path in line.split()[2:])
        elif line.startswith("@@ "):
            in_hunk = True
            hunks += 1
        elif in_hunk:
            # Any other line makes git ignore --recount and silently drop part of the hunk.
            if line and line[0] not in " +-\\":
                raise FactoryGitError(f"the diff is malformed near: {_one_line(line)[:80]}")
        elif line.startswith(("--- ", "+++ ")):
            path = line[4:].split("\t")[0].rstrip()
            if path != "/dev/null":
                levels.add(_path_level(path))
        elif line.startswith(_FORBIDDEN_HEADERS):
            raise FactoryGitError(f"the diff may only edit text files, not: {_one_line(line)[:80]}")
        elif line.startswith(("new file mode ", "deleted file mode ")) and not line.rstrip().endswith(
            " 100644"
        ):
            raise FactoryGitError("the diff may only add or delete regular files")
    if not hunks or len(levels) != 1:
        raise FactoryGitError("the proposal's diff is not a valid unified diff")
    return list(dict.fromkeys([text.rstrip("\n") + "\n", text + "\n"])), levels.pop()


def _path_level(path: str) -> int:
    """1 for git's `a/factory/...` form, 0 for a bare `factory/...` path."""
    level = 1 if path.startswith(("a/", "b/")) else 0
    target = path[2:] if level else path
    if not target.startswith(f"{FACTORY}/") or ".." in target.split("/"):
        raise FactoryGitError(f"the diff may only touch files under {FACTORY}/, not {_one_line(path)[:80]}")
    return level


_RAW_DIFF = ("diff", "--raw", "-z", "--no-renames", "--no-ext-diff")


def _check_changes(raw: str) -> None:
    """Reject anything but plain edits of regular files under `factory/` (`git diff --raw -z`)."""
    fields = raw.split("\0")[:-1]
    if not fields:
        raise FactoryGitError("the proposal's diff changes nothing")
    for meta, path in zip(fields[::2], fields[1::2], strict=True):
        old_mode, new_mode, *_, status = meta.removeprefix(":").split()
        if not path.startswith(f"{FACTORY}/"):
            raise FactoryGitError(
                f"the diff may only touch files under {FACTORY}/, not {_one_line(path)[:80]}"
            )
        regular = {
            "A": new_mode == "100644",
            "M": old_mode == new_mode and old_mode.startswith("100"),
            "D": old_mode.startswith("100"),
        }
        if not regular.get(status, False):
            raise FactoryGitError(f"the diff may not change the type or mode of {_one_line(path)[:80]}")


# --- commit and push ---


def _verify_branch(
    repo: Path, branch: str, patches: list[str], strip: int, expected_head: str | None = None
) -> None:
    """Compare Git trees at the original fork point, even when main advanced during review."""
    _fetch(repo, "main", branch)
    head = _git(repo, "rev-parse", f"refs/remotes/origin/{branch}").strip()
    if expected_head is not None and head != expected_head:
        raise FactoryGitError(f"{branch} changed during review. Refresh the PR and retry.")
    base = _git(repo, "merge-base", MAIN, head).strip()
    _check_changes(_git(repo, *_RAW_DIFF, base, head))
    with tempfile.TemporaryDirectory(prefix="factory-review-") as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        _git(repo, "read-tree", base, env=env)
        _apply(repo, Path(tmp), patches, strip, env=env)
        if _git(repo, *_RAW_DIFF, "--cached", head, env=env):
            raise FactoryGitError(f"{branch} differs from the proposed patch. Review the PR on GitHub.")


def _push_fix(repo: Path, proposal: Proposal, branch: str, patches: list[str], strip: int) -> None:
    with _temporary_worktree(repo) as (tree, scratch):
        _apply(tree, scratch, patches, strip)
        _check_changes(_git(tree, *_RAW_DIFF, "--cached", "HEAD"))
        message = _write(
            scratch / "message",
            f"{_title(proposal)}\n\n"
            f"Proposed by the factory optimizer (proposal {proposal.id}).\n\n"
            f"{CO_AUTHOR}\n",
        )
        commit = ["git", "commit", "--quiet", "-F", str(message)]
        if _run(commit, cwd=tree, timeout=COMMIT_TIMEOUT_S, check=False).returncode != 0:
            # The whitespace hooks fix files and fail the commit; stage their fixes and retry once.
            _git(tree, "add", "--all", "--", FACTORY)
            _run(commit, cwd=tree, timeout=COMMIT_TIMEOUT_S)
        _check_changes(_git(tree, *_RAW_DIFF, MAIN, "HEAD"))
        _git(tree, "push", "--quiet", "origin", f"HEAD:refs/heads/{branch}", network=True)


@contextmanager
def _temporary_worktree(repo: Path) -> Iterator[tuple[Path, Path]]:
    """Yield a detached checkout of origin/main and a scratch directory next to it."""
    with tempfile.TemporaryDirectory(prefix="factory-fix-", ignore_cleanup_errors=True) as tmp:
        scratch = Path(tmp)
        tree = scratch / "tree"
        try:
            _git(repo, "worktree", "add", "--quiet", "--detach", str(tree), MAIN)
            yield tree, scratch
        finally:
            try:
                _git(repo, "worktree", "remove", "--force", str(tree))
            except FactoryGitError as error:
                log.warning("could not remove the temporary worktree: %s", error)


def _apply(
    tree: Path, scratch: Path, patches: list[str], strip: int, *, env: dict[str, str] | None = None
) -> None:
    mode = "--cached" if env else "--index"
    for patch in patches:
        file = _write(scratch / "fix.patch", patch)
        argv = ["git", "apply", mode, "--recount", "--whitespace=fix", f"-p{strip}", str(file)]
        result = _run(argv, cwd=tree, check=False, env=env)
        if result.returncode == 0:
            return
    raise FactoryGitError(f"the diff does not apply to main: {_tail(result.stderr)}")


# --- GitHub ---


def _find_pr(repo: Path, slug: str, branch: str) -> _PullRequest | None:
    out = _gh(
        repo, slug, "list", "--head", branch, "--state", "all", "--json", "number,url,state,isCrossRepository"
    )
    try:
        # A fork can have a branch with the same name; it is not ours.
        prs = [pr for pr in _PullRequests.validate_json(out) if not pr.isCrossRepository]
    except ValidationError as error:
        raise FactoryGitError("gh returned an unexpected pull request list") from error
    return min(prs, key=lambda pr: ("OPEN", "MERGED", "CLOSED").index(pr.state), default=None)


def _view_pr(repo: Path, slug: str, number: int) -> _PullRequestDetail:
    fields = "number,url,state,isCrossRepository,baseRefName,headRefName,headRefOid,files"
    try:
        pr = _PullRequestDetail.model_validate_json(_gh(repo, slug, "view", str(number), "--json", fields))
    except ValidationError as error:
        raise FactoryGitError(f"gh returned unexpected data for PR #{number}") from error

    if pr.baseRefName != "main":
        raise FactoryGitError(f"PR #{number} must target main. Check its base on GitHub.")
    return pr


def _create_pr(repo: Path, slug: str, branch: str, proposal: Proposal) -> _PullRequest:
    with tempfile.TemporaryDirectory(prefix="factory-pr-") as tmp:
        body = _write(Path(tmp) / "body.md", _body(proposal))
        argv = ["--base", "main", "--head", branch, "--title", _title(proposal), "--body-file", str(body)]
        try:
            created = _gh(repo, slug, "create", *argv)
        except FactoryGitError:
            # The request may have reached GitHub even though gh reported a failure.
            if (pr := _find_pr(repo, slug, branch)) is None:
                raise
            return pr
    url = re.search(r"https://\S+/pull/(\d+)", created)
    if url is None:
        raise FactoryGitError("gh did not return the pull request's URL; try again")
    return _PullRequest(number=int(url[1]), url=url[0], state="OPEN")


def _merge(repo: Path, slug: str, pr: _PullRequestDetail, proposal: Proposal) -> None:
    outside = [file.path for file in pr.files if not file.path.startswith(f"{FACTORY}/")]
    if outside or not pr.files:
        raise FactoryGitError(f"PR #{pr.number} must change only files under {FACTORY}/; merge it on GitHub")
    _verify_branch(repo, pr.headRefName, *_parse_diff(proposal.unified_diff), pr.headRefOid)
    try:
        _gh(
            repo,
            slug,
            "merge",
            str(pr.number),
            "--squash",
            "--match-head-commit",
            pr.headRefOid,
            "--subject",
            _title(proposal),
            "--body",
            CO_AUTHOR,
        )
    except FactoryGitError:
        if _view_pr(repo, slug, pr.number).state != "MERGED":
            raise
    else:
        if _view_pr(repo, slug, pr.number).state != "MERGED":
            raise FactoryGitError(f"PR #{pr.number} merge pending. Check GitHub and retry Apply.")


def _github_slug(repo: Path) -> str:
    url = _run(["git", "config", "--get", "remote.origin.url"], cwd=repo, check=False).stdout.strip()
    match = re.fullmatch(
        r"(?:https?://(?:[^@/]+@)?|ssh://(?:[^@/]+@)?|[^@/:]+@)(?:www\.|ssh\.)?github\.com"
        r"(?::\d+/|[:/])([\w.-]+)/([\w.-]+?)(?:\.git)?/?",
        url,
    )
    if match is None:
        raise FactoryGitError("the origin remote is not a GitHub repository")
    return f"{match[1]}/{match[2]}"


# --- model-written text ---


def _branch_name(proposal: Proposal) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", proposal.id):
        raise FactoryGitError("the proposal id is not safe to use in a branch name")
    return f"{FACTORY}/fix-{proposal.id}"


def _one_line(text: str) -> str:
    """Collapse whitespace and drop control and formatting characters."""
    spaced = " ".join(text.split())
    return "".join(char for char in spaced if not unicodedata.category(char).startswith("C"))


def _inert(text: str) -> str:
    """Model text must not ping people (@name) or close issues (#1, GH-1, or an issue's URL)."""
    return re.sub(r"([@#]|\bGH-|github\.com/)(?=\w)", "\\1\u200b", text.strip(), flags=re.IGNORECASE)


def _title(proposal: Proposal) -> str:
    summary = re.sub(r"^[a-z]+(\([^)]*\))?!?:\s*", "", _one_line(proposal.title), flags=re.IGNORECASE)
    if summary[:1].isupper() and not summary[1:2].isupper():
        summary = summary[0].lower() + summary[1:]
    prefix = f"fix({FACTORY}): "
    room = TITLE_MAX - len(prefix)
    if len(summary) > room:
        cut = summary[: room + 1]
        summary = cut.rsplit(" ", 1)[0] if " " in cut else cut[:room]
    summary = summary.rstrip(" .,;:-")
    return prefix + _inert(summary or f"apply proposal {proposal.id}"[:room])


def _body(proposal: Proposal) -> str:
    target = _one_line(proposal.target_file).replace("`", "")
    return (
        f"## Problem\n\n{_inert(proposal.problem)}\n\n"
        f"## Solution\n\n{_inert(proposal.solution)}\n\n"
        f"## Target file\n\n`{target}`\n\n"
        f"Written by the factory optimizer (proposal `{proposal.id}`). Review the diff before merging.\n"
    )


# --- local factory/ ---


def _sync_factory(repo: Path) -> None:
    _fetch(repo, "main")
    with tempfile.TemporaryDirectory(prefix="factory-index-") as tmp:
        # A private index describes factory/ as it is on disk and leaves the real index alone.
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        if _has_unsaved_edits(repo, env):
            raise FactoryGitError(f"{FACTORY}/ has changes that are not on main, and they were kept")
        head = _run(["git", "symbolic-ref", "--quiet", "--short", "HEAD"], cwd=repo, check=False)
        if head.stdout.strip() == "main":
            _git(repo, "merge", "--quiet", "--ff-only", MAIN)
        else:
            _git(repo, "restore", f"--source={MAIN}", "--worktree", "--", FACTORY, env=env)


def _has_unsaved_edits(repo: Path, env: dict[str, str]) -> bool:
    """True when factory/ on disk matches no version that was ever on main.

    `git status` is not enough: on a feature branch, an earlier sync already left
    factory/ different from HEAD, and that must not block the next one. Matching HEAD is
    not enough either: the branch may have committed its own version.
    """
    _git(repo, "read-tree", "HEAD", env=env)
    if not (repo / FACTORY).is_dir():
        return bool(_git(repo, "ls-files", "--", FACTORY, env=env))
    _git(repo, "add", "--all", "--", FACTORY, env=env)
    root = _git(repo, "write-tree", env=env).strip()
    on_disk = _run(["git", "rev-parse", "--verify", "--quiet", f"{root}:{FACTORY}"], cwd=repo, check=False)
    if on_disk.returncode != 0:
        return bool(_git(repo, "ls-tree", "HEAD", "--", FACTORY))
    commits = _git(repo, "log", "--format=%H", MAIN, "--", FACTORY).split()
    saved = _run(
        ["git", "cat-file", "--batch-check=%(objectname)"],
        cwd=repo,
        stdin="".join(f"{commit}:{FACTORY}\n" for commit in commits),
    )
    return on_disk.stdout.strip() not in saved.stdout.split("\n")


# --- subprocesses ---


def _fetch(repo: Path, *branches: str) -> None:
    refs = [f"+refs/heads/{branch}:refs/remotes/origin/{branch}" for branch in branches]
    _git(repo, "fetch", "--quiet", "origin", *refs, network=True)


def _git(cwd: Path, *args: str, network: bool = False, env: dict[str, str] | None = None) -> str:
    timeout = NETWORK_TIMEOUT_S if network else LOCAL_TIMEOUT_S
    return _run(["git", *args], cwd=cwd, timeout=timeout, env=env).stdout


def _gh(repo: Path, slug: str, command: str, *args: str) -> str:
    return _run(["gh", "pr", command, *args, "--repo", slug], cwd=repo, timeout=NETWORK_TIMEOUT_S).stdout


def _run(
    argv: list[str],
    *,
    cwd: Path,
    timeout: int = LOCAL_TIMEOUT_S,
    check: bool = True,
    stdin: str = "",
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    # Variables a surrounding git hook sets would point git at the wrong repository.
    inherited = {
        k: v for k, v in os.environ.items() if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
    }
    inherited.setdefault("GIT_SSH_COMMAND", "ssh -oBatchMode=yes")
    quiet = {"GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"}
    name = " ".join(argv[:3] if argv[0] == "gh" else argv[:2])
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            env=inherited | quiet | (env or {}),
            input=stdin,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise FactoryGitError(f"{name} timed out after {timeout} s") from error
    except OSError as error:
        if isinstance(error, FileNotFoundError) and argv[0] == "gh":
            raise FactoryGitError(
                "Please install GitHub CLI (gh) and run gh auth login on the server."
            ) from error
        raise FactoryGitError(f"could not run {name}: {error.strerror}") from error
    if check and result.returncode != 0:
        raise FactoryGitError(f"{name} failed: {_tail(result.stderr or result.stdout)}")
    return result


def _tail(output: str) -> str:
    text = re.sub(r"://[^@/\s]+@", "://***@", output.strip())
    text = re.sub(r"\b(?:gh[a-z]_|github_pat_)\w+", "***", text)
    return redact_text(text)[-400:] or "no error output"


def _write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode("utf-8", errors="replace"))
    return path
