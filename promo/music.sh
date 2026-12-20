#!/bin/sh
# Downloads the film's music and mixes the soundtrack, once. The track is free to use but too large for git.
set -eu
cd "$(dirname "$0")"
track=film/assets/music/calm-tech.mp3
if [ ! -f "$track" ]; then
  npx --no-install om music build calm-tech
  mkdir -p film/assets/music
  cp "$HOME/.cache/huashu-motion/music/tracks/calm-tech.mp3" "$track"
fi
[ -f film/assets/sound.wav ] || npx --no-install om sound film
