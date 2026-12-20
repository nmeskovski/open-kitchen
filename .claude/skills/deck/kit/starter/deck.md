# [Deck title], [date]: slide source

What each slide says, in plain text. The HTML is built from `build/` and must match this file; record deviations in
the build record at the bottom.

- **Audience:** [judges / users / investors / teammates]. They know the problem, not this repo.
- **Length:** [N] minutes, [N] presented slides plus [N] backup.
- **Presenter:** [name].

---

## Slide 1: Problem

**Headline:** [Who] loses [what] every time they [do X]
**Body:** [Two sentences on the problem.] Who feels it first: [the first users].
**Big number:** 1,200 [what it counts]. Example value, replace it.

## Slide 2: Solution and demo

**Headline:** [Product] turns [old way] into [new way]
**Body:** [What the product does.] Minutes per task: 42 today, 6 with the product, over 12 test runs (example values).
**Demo:** [what you show live] (works). Fallback: [a recording on the laptop].

## Slide 3: How it works

**Headline:** [Input] goes in, [result] comes out
**Body:** Input (works), core (works), output (proposed). Real today: [...]. Mocked: [...].

## Slide 4: What's next

**Headline:** Next, prove [riskiest assumption] with real users
**Open:** [question]. **Next steps:** [step, by date]; [step, by date]. **Ask:** [one clear ask].

## Backup: How we measured

**Method:** [...]. **Limits:** [...] (open).

---

## Source notes

Not on slides. One line per number: value, publisher, title, date, and where in the repo the evidence sits
(for example `docs/research/YYYY-MM-DD-topic.md`).

- 1,200 [what]: [Publisher], [title], [year]. Example value.
- 42 and 6 minutes per task, 12 runs: own measurements, `assets/numbers.json`. Example values.

---

## Build record

- **Output:** `deck.html` and `deck.pdf` in this folder; sources in `build/`; rebuild with `python3 -I -B build/gen.py`.
- **Deviations from this source:** none yet.
- **Checks run:** [layout, screenshots, network, numbers, PDF pages, with results].
