---
name: deck
description: Build or revise a slide deck as offline HTML slides plus a one-page-per-slide PDF. Use when the user asks for a deck, slides, a presentation, a pitch deck, demo-day or hackathon slides, a status or update presentation, or wants to change an existing deck. Holds the content, design and number rules and the build-and-check routine. For the spoken pitch script, use startup-pitch.
argument-hint: "Which presentation, for whom, how long, and where is the brief or source text?"
---

# deck: HTML slide decks

Build pipeline, kit and checks: [BUILD.md](BUILD.md). Read it before writing any HTML. To see a finished deck, open
the most recent one under `docs/deliverables/`; if there is none, `kit/starter/` is a five-slide example to copy.

## Before you start

1. **Full tool output.** If a proxy or plugin that compresses tool output is on (for example caveman), turn it off:
   it elides long output. Print 300 numbered lines and check all arrive before editing HTML.
2. **Inputs.** A slide source (what each slide says, usually `deck.md`) and a source for every number (a research
   note in `docs/research/`, a data file, a measurement). No slide source: write one first from the starter's
   `deck.md` and get the user's OK on the slide list.
3. **Outputs** go to `docs/deliverables/YYYY-MM-DD/`: the HTML, the PDF (one page per slide, every step shown),
   `deck.md`, and a `build/` folder with the sources (`pre.html`, `slides.html`, `tail.html`, `gen.py`,
   `numcheck-map.json`).

## Audience

- **Whoever the deck is for: judges, users, investors, teammates.** They know the problem, not this repo. No folder
  names, file names, script names, seeds, ids or tool internals on a slide. Library names only if the audience asks
  for them (a technical jury, say).
- Use the project's terms as defined in `GLOSSARY.md` and `CLAUDE.md`. Explain an abbreviation once or drop it.

## Content: what goes on a slide

- **Slide count is the user's call.** For a short demo or hackathon pitch, suggest four presented slides: problem,
  solution and demo, how it works, what's next. Add backup slides as needed; they say "Backup" in the eyebrow and
  are not presented. The starter follows this order.
- **Each slide has four parts:** an eyebrow (the section; slide 1 carries the project name, presenter and date), a
  headline that states the slide's conclusion in one line (about 50 characters at 44 px), a body, and a source line.
- **One visual per slide where the data allows,** drawn by `gen.py` from the source values. A big number is a stat
  tile, not a chart.
- **Works, proposed, open.** Mark the status of every claim that is not plain fact with a tag: `works` (shown
  running, even on test data), `proposed` (our plan or reading, not yet tested), `open` (a question we cannot answer
  yet). Say what is real and what is mocked in a demo. Next steps carry a date.
- **Short.** About 40–70 words of body text per slide. If a slide needs smaller type to fit, cut or split it.

## Wording

- Full, natural sentences that read well aloud; short, not clipped. Main point first.
- Apply the `unslop` rules (`.claude/skills/unslop/SKILL.md`) to every slide. Deck exceptions: en dashes inside
  number ranges (10–32), typographic quotes.
- One spelling variety per deck. Keep every fact and number; add no claim while editing.

## Numbers and sources

- Every number on a slide is in a source section named in `build/numcheck-map.json` (`numcheck.py`). Numbers computed
  by `gen.py` are asserted there against the source file and listed as exceptions with a note.
- **Source line** (14 px, one line): "Sources: <publisher> <title or short name>, <date> · …". Name the publisher and
  the year, never a repo path or an id. Test or made-up data says so: "Synthetic data made for this prototype".
- Prices, rates, thresholds and deadlines carry their year and a primary source.
- Shares from a small or non-representative sample say so in the text or the source line.

## Design

- **Palette** (in `kit/pre.html`): white paper, ink greys, one neutral data slate `--data #6f86a6`, and **one accent
  `--miss #d24a12` that means "missing"**: something not there yet, such as a gap in the data, a part not built, or
  an answer we do not have (the `open` tag). Never use the accent for emphasis or decoration. Validated with the
  dataviz script against white (CVD ΔE 18.1).
- Iowan serif headlines, system sans body, 1200 × 675 stage; offline, no network requests, no web fonts.
- **Type (px, fixed):** headline 44, lead 26, body 24, labels 22, **floor 20** for everything except the **14 px
  source line**. Big numbers 64, stat values 36.
- Space over size: at least 16 px between blocks; text never past the 56 px side margins.

## Finish

1. Run every check in [BUILD.md](BUILD.md): layout 0 issues at both sizes, screenshots of every step (look at each),
   network = 1 request, number trace, PDF page count = slide count.
2. Show the user the screenshots or the PDF before closing.
3. Record deviations from the slide source and the checks run in the build record at the end of `deck.md`. Commit
   only when asked, with explicit paths.
