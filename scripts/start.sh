#!/usr/bin/env bash
# One process on :8000 serves the board, /api and /ws.
#   scripts/start.sh           build frontend/out if it is missing, then start the server
#   scripts/start.sh --build   rebuild the board first
# Extra arguments go to uvicorn, e.g. scripts/start.sh --reload
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

build=0
if [[ "${1:-}" == "--build" ]]; then
  build=1
  shift
fi

if [[ $build == 1 || ! -f "$ROOT/frontend/out/index.html" ]]; then
  echo "Building the board into frontend/out ..."
  cd "$ROOT/frontend"
  pnpm install --frozen-lockfile
  # An empty value beats any .env.local, so the build talks to whichever host serves it.
  NEXT_PUBLIC_API_URL= pnpm build
fi

cd "$ROOT/backend"
uv sync
echo "Board, API and WebSocket on http://0.0.0.0:8000 (open http://<this laptop's IP>:8000)"
exec uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 "$@"
