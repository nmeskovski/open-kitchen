#!/bin/bash
# In-page layout check (check.mjs) in headless Chrome at 1920x1080 and 1280x720.
# usage: runcheck.sh <repo-root> <deck.html, repo-relative> [port=8772]
# Needs a local server in <repo-root>: python3 -I -B -m http.server 8772 --bind 127.0.0.1
# Chrome path: $CHROME, default the macOS app bundle.
set -e
cd "$1"; DECK="$2"; PORT="${3:-8772}"
KIT=".claude/skills/deck/kit"; DIR="$(dirname "$DECK")"; TMP="$DIR/.check-$(basename "$DECK")"
trap 'rm -f "$TMP" "$DIR/.check.mjs"' EXIT
cp "$KIT/check.mjs" "$DIR/.check.mjs"
sed 's|</body>|<script type="module">import check from "./.check.mjs"; check().then(r=>{const p=document.createElement("pre");p.id="checkout";p.textContent=r;document.body.appendChild(p);});</script></body>|' "$DECK" > "$TMP"
CH="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
for sz in 1920,1080 1280,720; do
  echo "== $sz"
  "$CH" --headless=new --disable-gpu --no-first-run --user-data-dir=/tmp/deck-check-prof --window-size=$sz \
    --virtual-time-budget=60000 --dump-dom "http://127.0.0.1:$PORT/$TMP" 2>/dev/null \
    | python3 -I -B -c 'import sys,re,html; m=re.search(r"<pre id=\"checkout\">(.*?)</pre>",sys.stdin.read(),re.S); print(html.unescape(m.group(1)) if m else "NO RESULT")'
done
