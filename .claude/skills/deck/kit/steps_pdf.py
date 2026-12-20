"""Optional: prints a deck as a PDF with one page per step (the build-up as presented), next to the
one-page-per-slide PDF. A slide with N steps becomes N + 1 pages; on page k the elements with data-step > k are
hidden with visibility:hidden, so the layout matches the live deck. Every page keeps its slide number ("1 / 5").
usage: python3 -I -B steps_pdf.py <deck.html> <out.pdf>        Chrome path: $CHROME, default the macOS app bundle.
"""
import os
import pathlib
import re
import subprocess
import sys
import tempfile

SRC, OUT = pathlib.Path(sys.argv[1]).resolve(), pathlib.Path(sys.argv[2]).resolve()
CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

html = SRC.read_text()
slides = re.findall(r'<section class="slide".*?</section>', html, re.S)
assert slides, "no slides found"


def at_step(section: str, k: int, label: str) -> str:
    out = re.sub(r'data-step="(\d+)"', lambda m: 'data-hide=""' if int(m.group(1)) > k else "", section)
    return out.replace('<section class="slide"', f'<section class="slide" data-label="{label}"', 1)


pages = []
for i, s in enumerate(slides, 1):
    steps = max([int(n) for n in re.findall(r'data-step="(\d+)"', s)] or [0])
    pages += [at_step(s, k, f"{i} / {len(slides)}") for k in range(steps + 1)]

first, last = html.index(slides[0]), html.index(slides[-1]) + len(slides[-1])
css = "<style>[data-hide]{visibility:hidden!important}@media print{.slide::after{content:attr(data-label)!important}}</style>"
expanded = (html[:first] + "\n".join(pages) + html[last:]).replace("</head>", css + "</head>", 1)

with tempfile.TemporaryDirectory() as tmp:
    page = pathlib.Path(tmp) / "steps.html"
    page.write_text(expanded)
    subprocess.run(
        [CHROME, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp}/prof",
         "--no-pdf-header-footer", "--virtual-time-budget=5000", f"--print-to-pdf={OUT}", page.as_uri()],
        check=True, capture_output=True,
    )
print("wrote", OUT.name, "with", len(pages), "pages")
