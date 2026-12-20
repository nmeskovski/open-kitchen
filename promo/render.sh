#!/bin/sh
# Renders the finished films: out/open-kitchen-16x9.mp4 (README) and out/open-kitchen-4x5.mp4 (LinkedIn).
# Usage: ./render.sh [wide|feed]. Two browsers at once by default; on 32 GB of memory or more try WORKERS=4.
set -eu
cd "$(dirname "$0")"
mkdir -p out
track=film/assets/music/calm-tech.mp3
if [ ! -f "$track" ]; then                       # the music is free to use but too large for git
  npx --no-install om music build calm-tech
  mkdir -p film/assets/music && cp "$HOME/.cache/huashu-motion/music/tracks/calm-tech.mp3" "$track"
fi
one() { npx --no-install om render "$1" --fps 60 --workers "${WORKERS:-2}" --crf 14 --out "$PWD/out/open-kitchen-$2.mp4"; }
case "${1:-both}" in wide|both) one film 16x9 ;; esac
case "${1:-both}" in feed|both) ./shape.sh; one .feed 4x5 ;; esac
