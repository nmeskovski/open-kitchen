#!/usr/bin/env bash
# One-time setup for a fresh clone: git hooks (secrets scan, conventional commits, branch guard).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
if command -v pre-commit >/dev/null; then PC=(pre-commit); else PC=(uvx pre-commit); fi
"${PC[@]}" install --install-hooks
echo "hooks installed. Commit on a branch: git switch -c feat/<thing>"
