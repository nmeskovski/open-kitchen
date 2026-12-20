# Imploa Factory board (frontend)

A Next.js static export. In production the FastAPI server on `:8000` serves it next to `/api` and `/ws`.

## Run

| Goal | Command |
|---|---|
| Try it with sample data, no server | `NEXT_PUBLIC_API_URL=fixtures pnpm dev` |
| Work on the UI against a local server on `:8000` | `pnpm dev` |
| Serve everything from one process | `scripts/start.sh --build` from the repo root |

Check: `pnpm tsc --noEmit && pnpm lint && pnpm build`

Without `NEXT_PUBLIC_API_URL` the board never falls back to sample data. If the server is down, it says so.

## Where things are

- `src/lib/useFactory.tsx`: the one store. It opens the WebSocket, applies every update by id and holds all REST calls.
- `src/lib/contract.ts`: hand-written mirror of `backend/app/schemas.py`.
- `src/lib/fixtures.ts`: the sample data, and the scripts that play what an agent would do next.
- `src/app/`: one folder per screen.
- `src/components/`: the shell, task and question cards, step list, diff view and sticky notes.

There is no login. The switcher at the bottom of the sidebar picks who you are and remembers it in this browser.
