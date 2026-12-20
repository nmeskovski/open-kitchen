#!/bin/bash
# Screenshot every step of every slide at 1920x1080 and 1280x720.
# usage: shots.sh <repo-root> <deck.html, repo-relative> <outdir> "<steps per slide, e.g. 1 0 2 2 0>" [port=8772]
# Needs the same local server as runcheck.sh. Chrome path: $CHROME, default the macOS app bundle.
cd "$1" || exit 1
DECK="$2"; OUT="$3"; read -r -a STEPS <<< "$4"; PORT="${5:-8772}"; mkdir -p "$OUT"
CH="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"; n=0
for i in $(seq 1 ${#STEPS[@]}); do
  for k in $(seq 0 ${STEPS[$((i-1))]}); do
    for sz in 1920,1080 1280,720; do
      "$CH" --headless=new --disable-gpu --hide-scrollbars --no-first-run --user-data-dir=/tmp/deck-shots-prof \
        --window-size=$sz --virtual-time-budget=2500 --screenshot="$OUT/s$(printf %02d $i)-step$k-${sz%,*}.png" \
        "http://127.0.0.1:$PORT/$DECK#$i.$k" >/dev/null 2>&1; n=$((n+1))
    done
  done
done
echo "$n shots in $OUT"
