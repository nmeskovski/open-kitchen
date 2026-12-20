#!/usr/bin/env bash
# Renders a film with real motion blur: four times slower at 60 fps, then three of every four frames averaged.
# Two browsers at once by default, because each one needs a lot of memory; set WORKERS to change it.
# The film must take its length from the "move" and "endHold" variables. Usage: promo/render-blur.sh promo/film
set -euo pipefail
src="${1:?usage: promo/render-blur.sh <film folder>}"
tmp="$(mktemp -d)"
trap 'rm -r "$tmp"' EXIT
mkdir "$tmp/film"
cp -R "$src/index.html" "$src/assets" "$src/vendor" "$tmp/film/"
node - "$tmp/film/index.html" <<'JS'
const fs = require("node:fs"), file = process.argv[2];
const html = fs.readFileSync(file, "utf8").replace(/("id":"(?:move|endHold)".*?"default":)([\d.]+)/g, (_, a, n) => a + n * 4);
fs.writeFileSync(file, html);
JS
npx --yes huashu-motion@0.6.1 render "$tmp/film" --fps 60 --workers "${WORKERS:-2}" --silent
mkdir -p "$src/out"
out="$src/out/final.mp4"
ffmpeg -v error -y -i "$(ls "$tmp"/film/out/*.mp4)" -vf "tmix=frames=3,select='eq(mod(n\\,4)\\,2)',setpts=N/60/TB" \
  -r 60 -c:v libx264 -crf 14 -preset slow -pix_fmt yuv420p -movflags +faststart -an "$out"
echo "wrote $out"
