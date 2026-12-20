#!/bin/sh
# Stills of the film tiled on one picture. Usage: ./sheet.sh <film dir> <out.png> <columns> 0.5,3,7.4
set -eu
rm -f "$1"/index-*.png
npx --no-install om still "$1" --at "$4" >/dev/null 2>&1
tmp=$(mktemp -d); i=0
for at in $(echo "$4" | tr ',' ' '); do i=$((i+1)); cp "$1/index-$(printf '%.2f' "$at")s.png" "$tmp/$(printf '%03d' $i).png"; done
ffmpeg -loglevel error -y -framerate 1 -i "$tmp/%03d.png" -vf "scale=960:-2,tile=$3x$(( (i + $3 - 1) / $3 )):padding=8" -frames:v 1 "$2"
rm -f "$1"/index-*.png; rm -r "$tmp"
