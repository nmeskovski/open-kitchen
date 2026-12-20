#!/bin/sh
# Makes the 4:5 LinkedIn copy of the film in .feed/ (generated, not committed).
set -eu
cd "$(dirname "$0")"
mkdir -p .feed
rsync -a --delete --exclude out --exclude .om --exclude 'index-*.png' film/ .feed/
sed -i.bak 's/data-width="1920" data-height="1080"/data-width="1080" data-height="1350"/' .feed/index.html && rm .feed/index.html.bak
