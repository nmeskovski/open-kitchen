# Promo video

A 40-second film of the product, made in code, so every word, time and colour can be changed and rendered again. It comes in two shapes:

| File | Size | For |
| --- | --- | --- |
| `out/open-kitchen-4x5.mp4` | 1080 x 1350, 60 fps | LinkedIn feed |
| `out/open-kitchen-16x9.mp4` | 1920 x 1080, 60 fps | README, YouTube |

Git ignores `out/`. Finished videos belong in a GitHub Release.

## Make a change

You need Node.js 22, Google Chrome and FFmpeg. You also need the music file, which cannot be shared through git: save your copy as `film/assets/music/monume-showreel.mp3`.

```bash
cd promo && npm install
npm run studio          # preview in the browser; press C and click a frame to leave a comment
./render.sh             # both videos, about 3 minutes on a 16 GB Mac
./render.sh feed        # only the LinkedIn one ("wide" for the other)
```

| To change | Edit |
| --- | --- |
| The words | The fields in the studio, or the list at the top of `film/index.html` |
| When things happen | `T` at the top of `film/film.js`, in seconds |
| Where things sit, per shape | `L` in `film/film.js` |
| The laptop | `film/macbook.js` |
| The music | `music.sh` cuts the track to the film. Set `EFFECTS=-12` to make the clicks quieter. |

`./sheet.sh film sheet.png 3 0,3,7.4` puts stills from those seconds on one picture, which is faster than rendering.

## When the interface changes

The film uses the real interface, not a drawing of it. Build the preview, then capture it again:

```bash
cd frontend && NEXT_PUBLIC_API_URL=fixtures NEXT_PUBLIC_BASE_PATH=/open-kitchen pnpm build
cd ../promo && npx playwright install chromium && npm run capture
```

## How it works

- `capture.mjs` clicks through the preview and saves each state of the board as HTML, plus two sharp screenshots for the laptop screen.
- `film/film.js` draws any moment from its time alone. Cards glide between positions measured in the real page.
- The 3D camera lands exactly where the flat one starts, so the change from laptop to live page is invisible.
- Scenes start on the music's bars, and the approval lands on its big drop. With another track, move the times in `T` to fit it.
- Moving text sits on its own layer, drawn at twice the size. Without that, Chrome snaps it to whole pixels and slow moves stutter.

The story and the claims to keep true are in [`PLAN.md`](PLAN.md). Sources and licences are in [`film/materials.md`](film/materials.md).
