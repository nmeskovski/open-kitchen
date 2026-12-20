---
name: handoff
description: Close a work session by rewriting HANDOFF.md to the current state and archiving finished work into HANDOFF-DONE.md. Use for /handoff, "wrap up", "end of session", or before /clear when work will continue later.
argument-hint: "What will the next session focus on?"
---

Project-local skill (not vendored). Inspired by Matt Pocock's `handoff`, adapted to keep state in the repo.

Two files, two jobs:

- **`HANDOFF.md`** is the live baton. A SessionStart hook loads it into every new session, so every line costs context each session. Cap: 60 lines.
- **`HANDOFF-DONE.md`** is the archive. Append-only, newest entry at the bottom, never read whole (the guard hook blocks it). Agents reach it by `grep -n '^## ' HANDOFF-DONE.md` and a ranged Read.

## Steps

1. **Gather.** Read `HANDOFF.md`, `git status`, `git log --oneline -15`, and open PRs/issues (`gh pr list`, `gh issue list`). Done when you can say what changed this session and what is still open.
2. **Archive.** For each item finished this session, append one entry to the end of `HANDOFF-DONE.md`:

   ```md
   ## YYYY-MM-DD — <short title>
   - **Outcome:** <what now exists or changed, one or two lines>
   - **Where:** <paths, PR/issue numbers, commit shas>
   - **Decisions:** <decision and why; point to ADR/GLOSSARY if recorded>
   - **Learned:** <gotchas the next agent would hit; omit if none>
   ```

   Done when every finished item from `HANDOFF.md`'s Now/Next sections has an entry and is removed from `HANDOFF.md`.
3. **Rewrite `HANDOFF.md`** using its existing headings. It holds only live state:
   - **Goal:** current objective in one or two lines
   - **Now:** in-flight work, with branch name and exact file paths
   - **Next:** ordered next steps; tailor to the user's argument if given
   - **Open questions:** decisions waiting on the user
   - **Suggested skills:** which skills the next session should invoke
   - **Pointers:** paths and links to specs, ADRs, research. Point instead of copying.

   Done when it is at most 60 lines, every line is still true, and nothing finished remains.
4. **Redact.** No secrets, tokens, or personal data of interviewees or clients (use interview IDs like I1, I2).
5. **Commit** on the current branch: `docs(handoff): <what the session did>`. If on `main`, create a branch first (see `docs/agents/git-workflow.md`).
