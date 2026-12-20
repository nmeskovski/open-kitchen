# ADR 0003. Limit optimizer changes to the factory and require human approval

Accepted on 2026-12-18.

## Context

The optimizer reads agent transcripts and proposes changes to the rules
that govern future runs. A model can propose the wrong change or name a file
outside the factory. A teammate needs to inspect the actual change before
it affects another run.

## Decision

The [optimizer](../../backend/app/optimizer/agent.py) validates a proposed file
and produces a unified diff. The [Git integration](../../backend/app/factory_git.py)
checks the paths, applies the patch in a temporary worktree based on
`origin/main`, and checks the staged and committed changes. It limits changes
to regular files under `factory/`. A successful proposal opens a PR for review.

A teammate reviews the PR and presses **Apply**. The
[server](../../backend/app/routes/jobs.py) separates PR creation from merging.
If PR creation failed, the first retry opens the PR for review.
Merging requires another action.

Before a merge, the Git integration checks the repository, proposal branch
and file list. It asks GitHub to squash the exact head commit it checked.

## Consequences

A path check cannot tell whether a rule is useful. The reviewer must read
the current PR diff. Anyone who can reach the server can press **Apply**
under the [trusted LAN assumption](0001-stack-and-topology.md).

After the merge, the server updates its own checkout. Unsaved factory edits
can prevent that update. Retrying an applied proposal retries the local sync.
A bridge on another laptop needs the merged files in its own checkout
before the new guardrail can prevent a tool call.

The [Git tests](../../backend/tests/test_server_factory_git.py) use a local
remote and a stand-in for GitHub to check these cases.
