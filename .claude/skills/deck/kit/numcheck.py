"""Every number on a slide must appear in the source sections named for that slide.
usage: python3 -I -B numcheck.py <repo-root> <deck.html> <map.json>
map.json: {"sections": {"S1": ["docs/research/x.md", "## 1.", "## 2."], ...},   # file, start text, next start or null
           "slides": {"1": ["S1", "S2"], ...},
           "allow": {"3": ["50", "100"]},                                  # optional per-slide exceptions (axis ticks)
           "notes": {"3": "why each allowed number is fine"}}
File paths are repo-relative, or relative to the map's folder if that is where they exist (the starter uses ../deck.md).
Years (19xx/20xx) are always allowed. Numbers inside <title> (hover text) and the source line are skipped.
Report the remaining misses as exceptions (rounded or computed figures, with a note) or fix them."""
import re, sys, html, json, pathlib
root, deck, mapfile = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
mp = json.loads((root / mapfile).read_text())


def resolve(f):
    p = root / f
    return p if p.exists() else (root / mapfile).parent / f


text = {}
for key, (f, start, stop) in mp["sections"].items():
    md = resolve(f).read_text(); a = md.index(start); text[key] = md[a: md.index(stop, a + 1) if stop else len(md)]
slides = re.findall(r'<section class="slide".*?</section>', (root / deck).read_text(), re.S)
total = 0
for i, s in enumerate(slides, 1):
    body = re.sub(r'<p class="src">.*?</p>|<title>.*?</title>', "", s, flags=re.S)
    txt = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", body)))
    src = " ".join(text[k] for k in mp["slides"].get(str(i), []))
    allow = set(mp.get("allow", {}).get(str(i), []))
    miss = [n for n in sorted({m.rstrip(".,") for m in re.findall(r"\d[\d,.]*\d|\d", txt)})
            if not re.fullmatch(r"(19|20)\d\d", n) and n not in allow
            and not re.search(r"(?<![\d,.])" + re.escape(n) + r"(?![\d,]\d)", src)]
    print(f"slide {i}: missing in {mp['slides'].get(str(i), [])}: {miss}"); total += len(miss)
print("TOTAL missing:", total)
