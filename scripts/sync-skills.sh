#!/usr/bin/env bash
# Re-vendor every skill/agent pinned in .claude/skills.lock into .claude/.
# Idempotent: each run converges .claude/skills/<dest> to the pinned upstream copy plus local patches.
# Bump a pin: edit the sha in .claude/skills.lock, run this, review `git diff .claude/`, commit as
#   chore(skills): bump <repo> to <short-sha>
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
LOCK="$ROOT/.claude/skills.lock"
CACHE="${TMPDIR:-/tmp}/skills-vendor-cache"
mkdir -p "$CACHE"

fetch() { # $1=owner/repo $2=sha -> prints checkout dir
  local dir="$CACHE/${1//\//__}@$2"
  if [ ! -d "$dir/.git" ]; then
    rm -rf "$dir" && mkdir -p "$dir"
    git -C "$dir" init -q
    git -C "$dir" remote add origin "https://github.com/$1.git"
    git -C "$dir" fetch -q --depth 1 origin "$2"
    git -C "$dir" checkout -q FETCH_HEAD
  fi
  echo "$dir"
}

place() { # $1=src path $2=dest relative to .claude
  local dest="$ROOT/.claude/$2"
  rm -rf "$dest"
  mkdir -p "$(dirname "$dest")"
  cp -R "$1" "$dest"
}

count=0
while read -r repo sha src dest; do
  case "$repo" in ''|\#*) continue ;; esac
  dir="$(fetch "$repo" "$sha")"
  if [ "$dest" = "*" ]; then            # glob entry: each match keeps its own name
    for m in "$dir"/$src; do place "$m" "skills/$(basename "$m")"; count=$((count+1)); done
  elif [[ "$dest" == agents/* ]]; then
    place "$dir/$src" "$dest"; count=$((count+1))
  else
    place "$dir/$src" "skills/$dest"; count=$((count+1))
  fi
done < "$LOCK"

# --- Local patches (keep each one small and explained) ---
# pstack's poteto-agent targets Cursor: its model slug is Cursor-only and it searches ~/.cursor for poteto-mode.
pa="$ROOT/.claude/agents/poteto-agent.md"
if [ -f "$pa" ]; then
  sed -e 's/^model: .*/model: opus/' -e '/^is_background:/d' \
    -e 's#search `~/.cursor/plugins/` for a file whose path ends in `skills/poteto-mode/SKILL.md`#read `.claude/skills/poteto-mode/SKILL.md` from the repo root#' \
    "$pa" > "$pa.tmp" && mv "$pa.tmp" "$pa"
fi

echo "synced $count entries from $LOCK"
