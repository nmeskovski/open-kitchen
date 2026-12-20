# Handoff

## Goal

Publish this repo, then make a 45-second promo video for LinkedIn. After that, rename the product and keep building.

## Now

- The repo is private until Nikola has reviewed it.
- Video plan: `promo/PLAN.md`.

## Next

1. Review, then switch the repo to public and turn on the hosted preview.
2. Delete the old `software-factory-board` preview repo once the new preview works.
3. Watch the promo videos (`promo/out/`, made by `promo/render.sh`) and comment.
4. Choose the new product name. "Imploa Factory" is temporary.

## Known gaps

- `no-env-access` in `factory/guardrails.yaml` also blocks `.env.example`.
- Guardrails block Claude Code only. Codex can be steered but has no pre-tool hook.
- There is no login. Run the server on a trusted network.
