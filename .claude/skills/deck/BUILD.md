# Deck build pipeline and checks

Everything below runs from the repo root, with `K=.claude/skills/deck/kit`, `D=docs/deliverables/YYYY-MM-DD` and
`CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"` (set `CHROME` off macOS; the
kit scripts read it too). Needs Python 3, Chrome, Node 22 or later for the network check, and `pdfinfo`/`pdftoppm`
(poppler) for the PDF check.

## Kit

| File | What it is |
|---|---|
| `pre.html` | Head, CSS (stage, palette, type scale, tags, shared blocks, steps, print) and the stage opening. Slide CSS goes in its marked block. |
| `tail.html` | Navigation script: keys, click, swipe, URL hash `#3` / `#3.2`, step dots, fit-to-window, full screen (F). |
| `check.mjs`, `runcheck.sh` | In-page layout check in headless Chrome at 1920×1080 and 1280×720. |
| `shots.sh` | Screenshot of every step of every slide at both sizes. |
| `netcheck.mjs` | Counts the page's network requests while stepping through the deck. |
| `numcheck.py` | Checks that every number on a slide appears in its named source sections. |
| `steps_pdf.py` | Optional second PDF with one page per step, for decks with build-ups. |
| `starter/` | A five-slide placeholder deck: `deck.md` (slide source), `assets/numbers.json`, `build/{gen.py,slides.html,numcheck-map.json}`. |

## Build

1. Start from the most recent deck (`ls -d docs/deliverables/*/build | tail -1`) if one exists and fits; otherwise
   from the starter: `mkdir -p $D && cp -Rn $K/starter/. $D/`. Then `cp -n $K/pre.html $K/tail.html $D/build/`.
2. Edit the header comment in `pre.html` (audience, date, presenter, slide source, number sources) and the `<title>`.
   Add slide CSS in the marked block; use the shared blocks (`.cols`, `.stack`, `.card`, `.stat`, `.next`, `.panel`,
   `.big`) before writing new ones. Do not change the palette, the type scale or the print block without updating
   `SKILL.md`.
3. Write the slides in `slides.html`: one `<section class="slide">` per slide with `.eyebrow`, `<h2>`, `.body` and a
   `<p class="src">` source line. Steps: `data-step="1"`, `"2"`, … on elements revealed by → (step 0 shows on entry).
   Charts and data-driven text: a `{{KEY}}` placeholder, filled by `gen.py` from the source files (assert totals
   against the source, put each value in a `<title>` for hover). Set `OUT` in `gen.py` to the deck's file name.
4. Build: `python3 -I -B $D/build/gen.py`. Edit the sources, never the output HTML.

## Checks (all of them, after every change)

Start a local server once from the repo root: `python3 -I -B -m http.server 8772 --bind 127.0.0.1` (background; stop
it at the end: `kill $(lsof -ti tcp:8772 -sTCP:LISTEN)`).

| Check | Command | Pass |
|---|---|---|
| Layout (overlaps, overflow, text < 20 px except the 14 px source line, text past the margins) | `$K/runcheck.sh "$PWD" $D/<deck>.html` | `0 issues` at both sizes |
| Screenshots of every step | `$K/shots.sh "$PWD" $D/<deck>.html /tmp/deck-shots "<steps per slide>"` | look at every image: crowding, awkward wraps, widows, labels touching marks |
| Network | `node $K/netcheck.mjs http://127.0.0.1:8772/$D/<deck>.html <presses>` | `page requests: 1` and the final hash is the last slide (presses = slides − 1 + all steps) |
| Numbers | `python3 -I -B $K/numcheck.py "$PWD" $D/<deck>.html $D/build/numcheck-map.json` | `TOTAL missing: 0`; every allowed exception has a note in the map |
| PDF | `"$CHROME" --headless=new --no-pdf-header-footer --virtual-time-budget=5000 --print-to-pdf=$D/<deck>.pdf http://127.0.0.1:8772/$D/<deck>.html` | `pdfinfo` page count = slide count, page 900 × 506 pt; render with `pdftoppm -r 60 -png` and look: every step visible |
| Step PDF (optional) | `python3 -I -B $K/steps_pdf.py $D/<deck>.html $D/<deck>_steps.pdf` | page count = slides + all steps |
| Text | `grep -c "—" $D/build/slides.html` | 0 |

Screenshots and rendered PDF pages go to `/tmp`, never into the repo.

## Lessons

- `check.mjs` treats only `.src` as allowed below 20 px; keep it that way.
- A flex container puts a gap between every child, including bare text and `<b>`: wrap mixed text in one `<span>`,
  and scope flex rules with `>` so nested spans do not inherit them.
- `p,li{text-wrap:pretty}` avoids one-word last lines; join pairs like "31&nbsp;Dec" with `&nbsp;`.
- Long headlines wrap to two lines and eat a row of space; shorten instead of shrinking.
- Source lines must fit one line at 14 px (about 150 characters): name publishers, not full titles.
- `numcheck.py` matches numbers as written: if the slide says 1,200, the source must say 1,200, not 1200.
- Give each kind of box one look (outlined for statements, panel grey for context and asks, accent edge only for
  open questions) so the audience can tell them apart without reading.
