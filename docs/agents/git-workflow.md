# Git workflow

GitHub Flow: `main` is always green and only changes through squash-merged pull requests. Hooks enforce the rules marked (enforced); the rest is convention.

## Branches

- Branch from fresh `main`, one branch per issue or idea: `<type>/<issue#>-<kebab-summary>`, for example `feat/12-login-flow`, `docs/demo-deck`. Drop the number when there is no issue.
- Keep branches short-lived (hours to a few days). Rebase on `main` instead of merging `main` in.
- No commits to `main` (enforced: pre-commit `no-commit-to-branch`).
- Throwaway prototypes and research spikes go on a `prototype/<name>` or `research/<name>` branch that is never merged. The issue links to the branch; only the verdict lands on `main` (see the `prototype` skill).

## Commits: Conventional Commits 1.0

Format (enforced on every commit message): `<type>(<scope>)!: <imperative summary>`

- **Types:** `feat` (new behaviour), `fix` (bug fix), `docs`, `refactor` (no behaviour change), `test`, `perf`, `build`, `ci`, `chore`, `style`, `revert`. `!` or a `BREAKING CHANGE:` footer marks breaking changes.
- **Scopes:** the area touched, a noun: `product`, `research`, `prototype`, `deck`, `skills`, `agents`, `handoff`, `ci`, then app modules once code exists (`api`, `web`, `worker`, …). Record new module scopes here.
- **Summary:** imperative, lower case, no period, under 72 characters. The body says why, not what.
- **Size:** one logical change per commit, each leaving the repo in a working state. Small commits make review and `git bisect` cheap.
- **Co-authors:** commits made with an AI agent end with a `Co-Authored-By:` trailer naming the agent and model.
- **Secrets:** gitleaks scans every commit (enforced). A leaked key gets rotated, not just deleted, because git history keeps it.

Examples:

```text
docs(deck): add demo-day deck
feat(api): add health endpoint
chore(skills): bump mattpocock/skills to 58af1d7
```

## Pull requests

- PR title = the squash commit message, so it must be a Conventional Commit (enforced in CI).
- Body: the template in `.github/pull_request_template.md`; write it with the `pr` skill. Link issues with `Closes #n`.
- CI must pass: pre-commit hooks on all files plus the PR title check.
- Squash-merge only. A human deletes merged branches; agents never delete branches (hard rule 3). Agents open PRs and fix review findings. A human merges; the orchestrator may merge only under hard rule 1 in `AGENTS.md`.
- Run `/code-review` before asking for review. For code touching money, personal data or auth, also run the `differential-review` skill.

## Agents

These apply to every coding agent (Claude Code, Grok Build, Codex, …). The hard rules are in `AGENTS.md`.

- Branch first, commit early, push the feature branch, open a draft PR when the work is reviewable.
- Never force-push, `reset --hard`, `clean`, or delete branches (denied in `.claude/settings.json`). Ask the user instead.
- Never use `--no-verify` (blocked by `.claude/hooks/guard.py`). Fix what the hook reports.

## Maintenance

- `uvx pre-commit autoupdate`: bump hook versions (monthly, as `ci: bump pre-commit hooks`).
- Dependabot bumps the pinned GitHub Actions monthly.
- `scripts/sync-skills.sh`: re-vendor skills after changing a sha in `.claude/skills.lock`.
