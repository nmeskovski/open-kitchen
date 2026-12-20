# Promo video

The plan is in [`PLAN.md`](PLAN.md). The film project is in [`film/`](film): one `index.html` with its assets.

You need Node.js 22, Google Chrome and FFmpeg.

```bash
npx huashu-motion@0.6.1 studio promo/film     # preview; press C and click a frame to leave a comment
npx huashu-motion@0.6.1 check promo/film      # find mistakes before rendering
npx huashu-motion@0.6.1 render promo/film --fps 60 --silent
promo/render-blur.sh promo/film               # final quality, with motion blur
```

To let a coding agent edit the film, install the skill once with `npx skills add alchaincyf/huashu-motion`.

Titles, colours and timing are fields in the studio. Rendered videos land in `promo/film/out/`, which git ignores.
