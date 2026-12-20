// Takes the real interface out of the live preview as editable HTML, one fragment per story beat, plus
// sharp screenshots for the laptop screen. Build the preview first:
//   cd frontend && NEXT_PUBLIC_API_URL=fixtures NEXT_PUBLIC_BASE_PATH=/open-kitchen pnpm build
// Then: cd promo && npm install && npx playwright install chromium && npm run capture
import { chromium } from "playwright";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const SITE = path.join(here, "../frontend/out");
const DEST = path.join(here, "film/assets");
const BASE = "/open-kitchen";
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".woff2": "font/woff2" };

const server = http.createServer((req, res) => {
  let file = path.join(SITE, new URL(req.url, "http://x").pathname.slice(BASE.length));
  if (fs.existsSync(file) && fs.statSync(file).isDirectory()) file = path.join(file, "index.html");
  if (!fs.existsSync(file)) return res.writeHead(404).end();
  res.writeHead(200, { "content-type": TYPES[path.extname(file)] ?? "application/octet-stream" }).end(fs.readFileSync(file));
});
await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
const url = (p) => `http://127.0.0.1:${server.address().port}${BASE}${p}`;

/** Runs in the page: the CSS that applies at this window size, flattened and rewritten for a shadow root. */
const readCss = () => {
  const own = [], shared = [];
  const walk = (rules, out) => {
    for (const r of rules) {
      if (r instanceof CSSMediaRule) { if (!/reduced-motion|hover/.test(r.conditionText) && matchMedia(r.conditionText).matches) walk(r.cssRules, out); }
      else if (r instanceof CSSSupportsRule) { if (CSS.supports(r.conditionText)) walk(r.cssRules, out); }
      else if (r instanceof CSSLayerBlockRule) { const inner = []; walk(r.cssRules, inner); out.push(`@layer ${r.name}{${inner.join("\n")}}`); }
      else if (r instanceof CSSKeyframesRule) continue;
      else if (r instanceof CSSFontFaceRule) continue;
      else if (r.cssText.startsWith("@property")) shared.push(r.cssText);
      else out.push(r.cssText);
    }
  };
  for (const sheet of document.styleSheets) walk(sheet.cssRules, own);
  const css = own.join("\n").replace(/html\[data-theme="?dark"?\]/g, ":host").replace(/:root/g, ":host").replace(/(^|[\s,}])(html|body)(?=[\s,{])/g, "$1:host");
  return { css, shared: shared.join("\n") };
};
const html = (el) => el.outerHTML.replace(/\s(href|id|tabindex|draggable|title)="[^"]*"/g, "");

const browser = await chromium.launch();
const open = async (p, viewport, scale = 1) => {
  const page = await browser.newPage({ viewport, deviceScaleFactor: scale });
  await page.goto(url(p));
  await page.locator("main h1").first().waitFor();
  await page.evaluate(() => document.fonts.ready);
  await page.addStyleTag({ content: "*,*::before,*::after{animation:none!important;transition:none!important}" });
  return page;
};
const toHtml = `(${html.toString()})`;

// ---------- the board, in each state of the story ----------
const DESK = { width: 1512, height: 945 };
const board = await open("/", DESK, 3);
const cards = () => board.evaluate((src) => {
  const html = eval(src), out = {};
  for (const col of document.querySelectorAll("[data-col]"))
    for (const card of col.querySelectorAll(":scope > .card")) {
      const b = card.getBoundingClientRect();
      out[card.querySelector("h3").textContent] = { col: col.dataset.col, x: b.x, y: b.y, w: b.width, h: b.height, html: html(card) };
    }
  return out;
}, toHtml);
const shot = (name) => board.screenshot({ path: path.join(DEST, name), type: "png" });

// The page without its cards: sidebar, header and empty columns.
const frame = () => board.evaluate((src) => {
  const html = eval(src), root = document.querySelector(".group\\/shell").cloneNode(true);
  for (const card of root.querySelectorAll("[data-col] > .card")) card.remove();
  return html(root);
}, toHtml);
const rect = (loc, from) => loc.evaluate((el, sel) => { const b = el.getBoundingClientRect(), o = sel ? el.closest(sel).getBoundingClientRect() : { x: 0, y: 0 }; return { x: b.x - o.x, y: b.y - o.y, w: b.width, h: b.height }; }, from);

const states = {};
const keep = async (name) => { states[name] = { cards: await cards(), frame: await frame() }; };
fs.mkdirSync(DEST, { recursive: true });
await keep("asking");
const answer = await rect(board.getByRole("button", { name: "Above card payment" }));
await shot("screen-start.png");
const css = await board.evaluate(readCss);
const logo = await board.evaluate(() => document.querySelector('#main-nav svg[viewBox="0 0 52 102"]').outerHTML);
await board.getByRole("button", { name: "Above card payment" }).click();
await board.locator('[data-col="in_progress"] h3', { hasText: "Add Apple Pay" }).waitFor();
await keep("working");
await board.locator('[data-col="done"] h3', { hasText: "Add Apple Pay" }).waitFor();
await keep("answered");

// ---------- approve the fix, so the board shows the mistake being blocked ----------
const approve = async (page) => {
  await page.getByRole("button", { name: "Approve & Merge Fix" }).click();
  await page.getByRole("button", { name: "Merged", exact: true }).click();
  await page.getByText("Approved and merged").waitFor();
};
await board.locator("#main-nav nav").getByRole("link", { name: "Auto-Fixes" }).click();
await approve(board);
await board.locator("#main-nav nav").getByRole("link", { name: "Board" }).click();
await board.locator('[data-col="done"] h3', { hasText: "Clean up old test orders" }).waitFor();
await board.getByText("The new safety rule is live").waitFor({ state: "detached" });
await keep("prevented");
await shot("screen-end.png");

// ---------- Grok's fix at phone width, where the text is large ----------
const narrow = await open("/self-improvement/", { width: 600, height: 1200 });
const article = () => narrow.locator("article").evaluate((el, src) => { const b = el.getBoundingClientRect(); return { w: b.width, h: b.height, html: eval(src)(el) }; }, toHtml);
const fix = { css: (await narrow.evaluate(readCss)).css, open: await article(), button: await rect(narrow.getByRole("button", { name: "Approve & Merge Fix" }), "article") };
await approve(narrow);
fix.merged = await article();

await browser.close();
server.close();
fs.writeFileSync(path.join(DEST, "ui.js"), `// Made by capture.mjs from the live preview. Do not edit by hand.\nwindow.UI = ${JSON.stringify({ size: DESK, css: css.css, shared: css.shared, logo, answer, states, fix })};\n`);
const fonts = path.join(here, "../frontend/node_modules/@fontsource/instrument-sans/files");
fs.mkdirSync(path.join(DEST, "fonts"), { recursive: true });
for (const w of [400, 500, 600, 700]) fs.copyFileSync(path.join(fonts, `instrument-sans-latin-${w}-normal.woff2`), path.join(DEST, `fonts/instrument-sans-${w}.woff2`));
for (const w of [500, 700]) fs.copyFileSync(path.join(here, `node_modules/@fontsource/jetbrains-mono/files/jetbrains-mono-latin-${w}-normal.woff2`), path.join(DEST, `fonts/jetbrains-mono-${w}.woff2`));
console.log(Object.keys(states).map((k) => `${k}: ${Object.keys(states[k].cards).length} cards`).join(", "), "| answer", answer, "| fix", fix.open.w, fix.open.h, fix.merged.h, fix.button);
