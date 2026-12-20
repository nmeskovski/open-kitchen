#!/bin/sh
# Cuts the music to the film and mixes the soundtrack. Runs before every preview, check and render.
# The track cannot be shared through git: put your own copy at film/assets/music/monume-showreel.mp3.
set -eu
cd "$(dirname "$0")"
dir=film/assets/music
track=$dir/monume-showreel.mp3
[ -f "$track" ] || { echo "Missing $track. See film/materials.md for where to get it." >&2; exit 1; }
effects=${EFFECTS:--8}
# The mix is reused only if it was made from this track with this EFFECTS value, after the last film change.
key="effects=$effects track=$(cksum < "$track")"
if [ -f "$dir/mix.wav" ] && [ -f film/assets/sound.wav ] && [ "$(cat "$dir/mix.key" 2>/dev/null)" = "$key" ] \
  && [ "$dir/mix.wav" -nt music.sh ] && [ "$dir/mix.wav" -nt film/film.js ] && [ "$dir/mix.wav" -nt film/index.html ]; then exit 0; fi
rm -f "$dir/mix.key"

# 118 beats a minute, one bar is 2.034 s. Play bars 0-15 (intro, build, first half of the chorus), then jump to
# bar 30 for the calm ending. Both sides of the join are the same chord, and it sits just before a bar line.
ffmpeg -loglevel error -y -i "$track" -filter_complex \
  "[0:a]atrim=0:32.575,asetpts=PTS-STARTPTS[a];[0:a]atrim=start=61.028,asetpts=PTS-STARTPTS[b];[a][b]acrossfade=d=0.03:c1=qsin:c2=qsin" \
  -ar 48000 "$dir/film-cut.tmp.wav"
mv "$dir/film-cut.tmp.wav" "$dir/film-cut.wav"

# The tool's own mix evens out loud and quiet parts, which flattens the build-up. So the finished videos use a
# mix made here: the track at one constant volume, with the click and typing sounds on top.
npx --no-install om sound film --music off
mv film/assets/sound.wav "$dir/effects.wav"
npx --no-install om sound film                    # the tool's mix, for the preview only
ffmpeg -loglevel error -y -i "$dir/film-cut.wav" -i "$dir/effects.wav" -filter_complex \
  "[0:a]volume=2.5dB[m];[1:a]volume=${effects}dB[e];[m][e]amix=inputs=2:normalize=0:duration=longest,atrim=0:40.2,afade=t=out:st=38.6:d=1.6,alimiter=limit=0.84:level=false:attack=3:release=60:latency=true" \
  -ar 48000 "$dir/mix.tmp.wav"
mv "$dir/mix.tmp.wav" "$dir/mix.wav"
echo "$key" > "$dir/mix.key"
