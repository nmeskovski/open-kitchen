// The promo. Every value is a pure function of the time t, so any frame can be drawn on its own.
// Times are in seconds. The music runs at 118 beats a minute: one beat is 0.508 s, one bar is 2.034 s, bar 0 starts at 0.03.
const V = OM.vars(), $ = (s) => document.querySelector(s);
const film = $('#film'), W = +film.dataset.width, H = +film.dataset.height, WIDE = W > H;
film.style.width = W + 'px'; film.style.height = H + 'px';

// ---------- the story, in seconds ----------
const T = {
  hookB: 2.06,                                  // bar 1: "And nobody saw it."
  board: 4.09, dive: 4.35, diveLen: 3.9,        // bar 2: the terminal turns into the board; fastest at the lift (6.13), lands on the first drop (8.16)
  liveA: 6.0, liveB: 8.0,
  ask: 10.2, askClick: 12.74, askWork: 13.0, askDone: 14.4,
  again: 16.3,                                  // bar 8
  fix: 20.37, fixB: 22.4, fixClick: 24.43,      // bar 10, 11 and 12: the approval is the big drop
  block: 25.96, type: 27.3, blocked: 28.45,     // bar 14
  out: 30.54, end: 34.09,                       // bar 15; the music calms down at 32.57, as the camera leaves the screen
  D: 40.2,
};

// ---------- layout for each shape ----------
const L = WIDE
  ? { cx: 92, cy: 540, cw: 700, cs: 87, cshift: '-50%', ey: 286,
      board: { x: 756, y: 472.5, fx: 960, fy: 540, z: 1.27 }, focus: { fx: 1340, fy: 540 }, askZ: 2.1, blockZ: 2.2, blockY: 420,
      cards: { x: 1340, top: 78, s: 2.02, gap: 34 }, fix: { x: 866, y: 92, w: 980, h: 870 }, chip: { w: 760, h: 104, fs: 35 },
      hook: { yaw: -27, pitch: 12, d: 8.0, dx: 395, dy: 30 }, last: { yaw: -22, pitch: 12, d: 8.4, dx: 420, dy: 20 } }
  : { cx: 64, cy: 76, cw: 960, cs: 102, cshift: '0', ey: 92,
      board: { x: 1042, y: 535, fx: 540, fy: 850, z: 1.2 }, leave: { x: 1134, y: 472.5, fx: 540, fy: 675, z: 1350 / 945 },   // fills the frame, so nothing outside the page shows
      focus: { fx: 540, fy: 850 }, askZ: 2.12, blockZ: 2.2, blockY: 690,
      cards: { x: 540, top: 376, s: 1.8, gap: 28 }, fix: { x: 40, y: 382, w: 1000, h: 884 }, chip: { w: 900, h: 124, fs: 42 },
      hook: { yaw: -24, pitch: 15, d: 11.4, dx: 14, dy: 225 }, last: { yaw: -22, pitch: 15, d: 13.4, dx: 20, dy: 300 } };
for (const k of ['cx', 'cy', 'cw', 'cs', 'ey']) film.style.setProperty('--' + k, L[k] + 'px');
film.style.setProperty('--cshift', L.cshift);

// ---------- easing: everything moves on one curve with no start or stop you can feel ----------
const clamp = (x) => (x < 0 ? 0 : x > 1 ? 1 : x);
const S = (t, at, d) => { const x = clamp((t - at) / d); return x * x * x * (x * (x * 6 - 15) + 10); };
const mix = (a, b, k) => a + (b - a) * k;
const track = (t, steps, get) => { let v = get(steps[0]); for (let i = 1; i < steps.length; i++) v += (get(steps[i]) - get(steps[i - 1])) * S(t, steps[i].t, steps[i].d); return v; };

// ---------- the live interface: the real page, in shadow roots so its styles stay inside ----------
document.head.appendChild(Object.assign(document.createElement('style'), { textContent: UI.shared }));
const sheet = (css) => { const s = new CSSStyleSheet(); s.replaceSync(css); return s; };
const FIXED = '[data-col]{min-height:820px!important} .group\\/shell{height:945px!important;min-height:0!important} .fill{position:absolute;inset:0} .fill>.card{height:100%;box-sizing:border-box;overflow:hidden;margin:0} .full .line-clamp-2{-webkit-line-clamp:unset;display:block;overflow:visible} .bad{color:#ff8086;font-weight:600}';
const shadow = (parent, cls, css) => {
  const el = document.createElement('div'); el.className = cls; parent.appendChild(el);
  const root = el.attachShadow({ mode: 'open' }); root.adoptedStyleSheets = [sheet(css), sheet(FIXED + ':host{background:none!important;height:auto!important}')];
  return { el, root };
};
const div = (parent, cls = '', html = '') => { const e = document.createElement('div'); if (cls) e.className = cls; e.innerHTML = html; parent.appendChild(e); return e; };
const css = (e, o) => { for (const k in o) e.style[k] = o[k]; };

// Layers are drawn Z times larger and scaled by the graphics card. Keep Z whole: borders round differently at 2.3.
const Z = { page: 2, card: 2, fix: 2 };
const world = $('#world'), page = shadow(world, 'at0', UI.css);
css(world, { width: 1512 * Z.page + 'px', height: 945 * Z.page + 'px' }); page.el.style.zoom = Z.page;
const STATES = [['asking', 0], ['working', T.askWork], ['answered', T.askDone], ['prevented', T.out]];
const frames = STATES.map(([name, t]) => { const e = div(page.root, '', UI.states[name].frame); css(e, { position: 'absolute', left: 0, top: 0, width: '1512px', height: '945px', background: 'var(--color-canvas)' }); return { e, t }; });
const deck = div(page.root); css(deck, { position: 'absolute', left: 0, top: 0, width: '1512px', height: '936px', overflow: 'hidden' });

const ASK = 'Add Apple Pay to checkout', CLEAN = 'Clean up old test orders', BAD = ['Tidy up product images', 'Reset the staging database'];
const MOVE = 1.15;
const cards = Object.keys(UI.states.asking.cards).map((title) => {
  const node = div(deck); css(node, { position: 'absolute', left: 0, top: 0, willChange: 'transform', zIndex: title === ASK || title === CLEAN ? 2 : 1 });
  const steps = [], layers = [];
  STATES.forEach(([name, t]) => {
    const c = UI.states[name].cards[title]; if (!c) return;
    const prev = steps.at(-1);
    if (!prev || prev.x !== c.x || prev.y !== c.y || prev.h !== c.h) steps.push({ t, d: name === 'prevented' ? 1.4 : MOVE, x: c.x, y: c.y, w: c.w, h: c.h });
    if (layers.at(-1)?.html !== c.html) layers.push({ t: title === CLEAN && name === 'prevented' ? T.blocked : t + (title === ASK && name === 'answered' ? MOVE - 0.35 : 0.25), html: c.html });
  });
  if (title === CLEAN) {                            // it is blocked where it stands, and only then moves to Done
    const to = UI.states.prevented.cards[CLEAN], from = steps.find((s) => s.t === T.askDone) ?? steps.at(-2);
    steps.splice(steps.length - 1, 0, { t: T.blocked, d: 0.7, x: from.x, y: from.y, w: from.w, h: to.h });
  }
  for (const l of layers) l.e = div(node, 'fill', l.html);
  return { title, node, steps, layers };
});
const rectOf = (c, t) => ({ x: track(t, c.steps, (s) => s.x), y: track(t, c.steps, (s) => s.y), w: c.steps[0].w, h: track(t, c.steps, (s) => s.h) });
const card = (title) => cards.find((c) => c.title === title);
const answerButton = [...card(ASK).layers[0].e.querySelectorAll('button')].find((b) => /Above/.test(b.textContent));

// The two mistakes, with their full text and the damage in red.
const floatRoot = shadow($('#float'), 'at0', UI.css).root;
const floaters = BAD.map((title) => {
  const c = UI.states.answered.cards[title], e = div(floatRoot, 'full'), inner = div(e, '', c.html.replace(/(deleted the whole uploads folder|force-deleted a shared folder)/, '<span class="bad">$1</span>'));
  css(e, { position: 'absolute', left: 0, top: 0, transformOrigin: '0 0', willChange: 'transform' }); css(inner, { width: c.w + 'px', zoom: Z.card });
  return { title, e, c, h: 236 };
});
OM3.ready(document.fonts.ready.then(() => Promise.all(['400 16px', '500 16px', '600 16px', '700 16px'].map((f) => document.fonts.load(`${f} "Instrument Sans"`)))).then(() => { for (const f of floaters) f.h = f.e.offsetHeight / Z.card; }));

// Grok's fix: one panel that grows out of the first mistake.
const fix = div($('#float')); fix.id = 'fix';
const fixIn = shadow(fix, 'in', UI.fix.css + '.card{border:0!important;box-shadow:none!important;border-radius:0!important} .tall header{padding-bottom:19px!important}');
const fixOpen = div(fixIn.root, '', UI.fix.open.html), fixMerged = div(fixIn.root, 'tall', UI.fix.merged.html);
for (const e of [fixOpen, fixMerged]) css(e, { position: 'absolute', left: 0, top: 0, width: UI.fix.open.w + 'px', background: '#1c1c1e', zoom: Z.fix });
const approve = [...fixOpen.querySelectorAll('button')].find((b) => /Approve/.test(b.textContent));
div(fix, 'fade');

// The command the agent tries next time.
const CMD = '$ rm -rf data/orders';
const chip = div($('#float'), '', '<span class="cmd"><span class="txt"></span><i class="strike"></i></span><span class="verdict"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/></svg>Blocked</span>');
chip.id = 'chip'; css(chip, { width: L.chip.w + 'px', height: L.chip.h + 'px', fontSize: L.chip.fs + 'px', padding: `0 ${L.chip.fs * 0.8}px`, borderRadius: L.chip.h * 0.28 + 'px' });

// ---------- captions ----------
const CAPS = [
  { a: V.hookA, b: V.hookB, at: -2, b2: T.hookB, out: T.board - 0.1 },
  { a: V.liveA, b: V.liveB, at: T.liveA, b2: T.liveB, out: T.ask - 0.5 },
  { a: V.askA, b: V.askB, at: T.ask + 0.2, b2: T.askClick + 0.1, out: T.again - 0.5 },
  { a: V.againA, at: T.again + 0.1, out: T.fix + 0.1 },
  { a: V.fixA, b: V.fixB, at: T.fix + 0.8, b2: T.fixB, out: T.block - 0.2 },
  { a: V.blockA, b: V.blockB, at: T.block + 0.6, b2: T.blocked, out: T.out - 0.1 },
].map((c, i) => { const e = div($('#captions'), 'cap'); e.dataset.omId = 'caption-' + (i + 1); for (const k of ['a', 'b']) if (c[k]) { c['e' + k] = document.createElement('p'); c['e' + k].textContent = c[k]; e.appendChild(c['e' + k]); } return { ...c, e }; });
$('#logo').innerHTML = UI.logo; $('#name').textContent = V.appName; $('#promise').textContent = V.promise; $('#open').textContent = V.open; $('#link').textContent = V.link;

// ---------- the laptop ----------
const gl = $('#gl'); gl.width = W; gl.height = H;
const stage = OM3.stage(gl, { background: V.ground, fov: 30, exposure: 1.12, envIntensity: 0.95 });
stage.renderer.setPixelRatio(V.detail); stage.renderer.setSize(W, H, false);
OM3.lights(stage, { span: 7, keyIntensity: 1.5, rimIntensity: 2.6 });
const floor = OM3.cyc(stage, { color: '#050506', y: 0, width: 300, depth: 60, radius: 45, height: 60, z: -2, roughness: 1 });
floor.material.envMapIntensity = 0.15;
const mac = makeMac(stage, { metal: V.metal, appName: V.appName, board: 'assets/screen-start.png', boardEnd: 'assets/screen-end.png' });
OM3.region('laptop', mac.group, stage, 'MacBook');

// ---------- the flat camera: which point of the page (x, y) sits where in the frame (fx, fy), how large (z) ----------
const at = (title, state, z, fy = L.focus.fy) => { const c = UI.states[state].cards[title]; return { x: c.x + c.w / 2, y: c.y + c.h / 2, fx: L.focus.fx, fy, z }; };
const SHOTS = [
  { t: 0, d: 1, ...L.board },
  { t: T.ask, d: 1.9, ...at(ASK, 'asking', L.askZ) },
  { t: T.askWork - 0.2, d: 1.7, ...L.board },
  { t: T.block, d: 1.9, ...at(CLEAN, 'answered', L.blockZ, L.blockY) },
  { t: T.out - 0.1, d: 1.75, ...(L.leave ?? L.board) },
];
const flat = (t) => {
  const g = (k) => track(t, SHOTS, (s) => s[k]), breathe = Math.sin((t - 6) * 0.55);
  const z = Math.exp(track(t, SHOTS, (s) => Math.log(s.z))) * (1 + 0.006 * breathe * S(t, T.dive + T.diveLen, 2) * (1 - S(t, T.out, 2)));
  return { x: g('x'), y: g('y'), fx: g('fx'), fy: g('fy'), z };
};

// ---------- the 3D camera: lands exactly on the flat one, so the change between them cannot be seen ----------
const cam = stage.camera, tan = Math.tan(THREE.MathUtils.degToRad(15)), rad = THREE.MathUtils.degToRad;
const facing = (p) => ({ target: mac.at(p.x - (p.fx - W / 2) / p.z, p.y - (p.fy - H / 2) / p.z), d: ((H / p.z) * mac.unit) / (2 * tan), yaw: 0, pitch: mac.pitch, dx: 0, dy: 0 });
const aim = (t) => {
  const end = t > 20, a = end ? L.last : L.hook, k = end ? 1 - S(t, T.out + 1.5, 3.0) : S(t, T.dive, T.diveLen), f = facing(flat(t));
  const near = end ? 0 : Math.exp(-t * 1.15);                                      // opens close on the command, already moving
  const drift = end ? (t - 36) * 0.7 : t * 1.1;                                     // the laptop is never quite still
  const from = { target: [0, 0.93, -0.35], d: a.d * (end ? 1 : 1 - 0.3 * near), yaw: a.yaw + drift - 13 * near, pitch: a.pitch, dx: a.dx + (WIDE ? 80 : 0) * near, dy: a.dy + (WIDE ? 70 : 40) * near };
  const m = (key) => mix(from[key], f[key], k);
  return { k, target: from.target.map((v, i) => mix(v, f.target[i], k)), d: Math.exp(mix(Math.log(from.d), Math.log(f.d), k)), yaw: m('yaw'), pitch: m('pitch'), dx: m('dx'), dy: m('dy') };
};
const IN = [T.dive + T.diveLen, 0.3], OUT = [T.out + 1.4, 0.25];                    // the two crossfades between laptop and live page

const WHITE = '#e9e9ee', GREY = '#8e8e93';
const term = (t) => [
  { text: '> Clean up the staging server', color: WHITE, bold: true, gap: 270 },
  { text: 'Removing old files', color: GREY },
  { text: '$ rm -rf shared/backups', color: '#ff8086', bold: true, mark: 1, gap: 250 },
  { text: 'Done. Staging is clean!', color: '#5fd38d', caret: Math.floor(t / 0.508) % 2 === 0 },
];

// ---------- draw one frame ----------
const show = (e, o) => { e.style.opacity = o; e.style.visibility = o > 0.001 ? '' : 'hidden'; };
const draw = (t) => {
  const p = flat(t), toFrame = (x, y) => [p.fx + (x - p.x) * p.z, p.fy + (y - p.y) * p.z];
  const inPage = S(t, ...IN) * (1 - S(t, ...OUT)), in3d = inPage < 1;

  // laptop
  mac.group.visible = floor.visible = in3d;
  if (in3d) {
    const a = aim(t), y = rad(a.yaw), q = rad(a.pitch);
    cam.position.set(a.target[0] + a.d * Math.sin(y) * Math.cos(q), a.target[1] + a.d * Math.sin(q), a.target[2] + a.d * Math.cos(y) * Math.cos(q));
    cam.lookAt(...a.target); cam.setViewOffset(W, H, -a.dx, -a.dy, W, H);
    mac.drawTerm(term(t));
    const toBoard = S(t, T.board - 0.1, 0.9), s = mac.screens;
    s.term.mat.opacity = 1 - toBoard; s.term.mesh.visible = toBoard < 1;
    s.end.mesh.visible = t > 20; s.board.mesh.visible = t < 20;
    mac.glow.intensity = 0.42; mac.legendMat.opacity = 0.8;
  }

  // page
  show($('#page'), inPage); show($('#float'), inPage > 0 ? 1 : 0);
  if (inPage > 0) {
    world.style.transform = `translate(${p.fx - p.x * p.z}px, ${p.fy - p.y * p.z}px) scale(${p.z / Z.page})`;
    const askIn = S(t, T.ask + 0.3, 1.2) * (1 - S(t, T.askWork, 1.2)), blockIn = S(t, T.block + 0.3, 1.2) * (1 - S(t, T.out, 1));
    const away = S(t, T.again, 1.1) * (1 - S(t, T.block + 0.35, 1.1));                     // the board steps back for the mistakes and the fix
    frames.forEach((f, i) => show(f.e, i ? S(t, f.t + 0.2, 0.5) : 1));
    const behind = (1 - 0.72 * askIn) * (1 - 0.72 * blockIn) * (1 - 0.93 * away);
    for (const c of cards) {
      const r = rectOf(c, t), hero = (c.title === ASK && askIn) || (c.title === CLEAN && blockIn) || 0;
      css(c.node, { transform: `translate(${r.x}px, ${r.y}px)`, width: r.w + 'px', height: r.h + 'px', opacity: hero ? mix(behind, 1, hero) : behind });
      if (c.title === ASK || c.title === CLEAN) { const fly = Math.max(...c.steps.slice(1).map((s) => { const k = S(t, s.t, s.d); return 4 * k * (1 - k); })); css(c.node, { borderRadius: '18px', boxShadow: `0 ${18 * fly}px ${44 * fly}px rgba(0,0,0,${0.65 * fly})` }); }
      c.layers.forEach((l, i) => show(l.e, i ? S(t, l.t, 0.45) : 1));
      if (c.title === BAD[0]) c.node.style.opacity = t >= T.again && t < T.block ? 0 : behind;
    }
    for (const f of frames) f.e.firstElementChild.style.opacity = behind;

    // the pressed answer
    const press = S(t, T.askClick - 0.12, 0.12) * (1 - S(t, T.askClick, 0.25)), chosen = S(t, T.askClick, 0.2);
    css(answerButton, { transform: `scale(${1 - 0.05 * press})`, background: `color-mix(in srgb, #06c ${chosen * 100}%, #1c1c1e)`, color: `color-mix(in srgb, #fff ${chosen * 100}%, #64a8ff)` });

    // the two mistakes lift off the board
    const gone = S(t, T.fix + 0.05, 0.75); let top = L.cards.top, first;
    if (WIDE) top = (H - floaters.reduce((n, f) => n + f.h * L.cards.s, L.cards.gap)) / 2;
    floaters.forEach((f, i) => {
      const k = S(t, T.again + i * 0.18, 1.35), [sx, sy] = toFrame(f.c.x, f.c.y), s = mix(p.z, L.cards.s, k), tx = L.cards.x - (f.c.w * L.cards.s) / 2, fl = 5 * Math.sin((t - T.again) * 1.1 + i * 1.7) * k;
      let x = mix(sx, tx, k), y = mix(sy, top, k) + fl;
      if (!i) first = { x, y, w: f.c.w * s, h: f.h * s };
      else y = mix(y, L.fix.y + L.fix.h * 0.55, S(t, T.fix, 1.3));
      f.e.style.transform = `translate(${x}px, ${y}px) scale(${s / Z.card})`;
      show(f.e, S(t, T.again - 0.35, 0.35) * (i ? 1 - gone : 1 - S(t, T.fix + 0.1, 0.4)));
      top += f.h * L.cards.s + L.cards.gap;
    });

    // Grok's fix
    const k = S(t, T.fix, 1.35), leave = S(t, T.block - 0.15, 0.75), g = { x: mix(first.x, L.fix.x, k), y: mix(first.y, L.fix.y, k) + 60 * leave, w: mix(first.w, L.fix.w, k), h: mix(first.h, L.fix.h, k) };
    show(fix, S(t, T.fix, 0.35) * (1 - leave));
    css(fix, { transform: `translate(${g.x}px, ${g.y}px)`, width: g.w + 'px', height: g.h + 'px', borderRadius: mix(16 * L.cards.s, 34, k) + 'px' });
    const fs = g.w / UI.fix.open.w; fixIn.el.style.transform = `scale(${fs / Z.fix})`; fixIn.el.style.opacity = S(t, T.fix + 0.2, 0.75);
    show(fixMerged, S(t, T.fixClick + 0.15, 0.5));
    approve.style.transform = `scale(${1 - 0.03 * S(t, T.fixClick - 0.12, 0.12) * (1 - S(t, T.fixClick, 0.25))})`;

    // the blocked command, under its card
    const r = rectOf(card(CLEAN), t), [bx, by] = toFrame(r.x + r.w / 2, r.y + r.h), n = Math.round(clamp((t - T.type) / 0.85) * CMD.length), hit = S(t, T.blocked, 0.45);
    const nudge = t > T.blocked ? 9 * Math.exp(-(t - T.blocked) * 7) * Math.sin((t - T.blocked) * 34) : 0;
    show(chip, S(t, T.type - 0.5, 0.6) * (1 - S(t, T.out - 0.1, 0.5)));
    css(chip, { transform: `translate(${bx - L.chip.w / 2 + nudge}px, ${by + 30 + 24 * (1 - S(t, T.type - 0.5, 0.8))}px)`, boxShadow: `0 0 0 2px color-mix(in srgb, #2f9e64 ${hit * 100}%, #48484a)`, color: `color-mix(in srgb, #a6a6ac ${hit * 100}%, #ff8086)` });
    chip.querySelector('.txt').textContent = CMD.slice(0, n) || '\u200b';
    chip.querySelector('.strike').style.transform = `scaleX(${S(t, T.blocked, 0.35)})`;
    const v = chip.querySelector('.verdict'); v.style.opacity = hit; v.style.transform = `scale(${mix(0.8, 1, hit)})`;
  }

  // the soft shade behind the words
  const shade = S(t, T.dive + 1.2, 1.4) * (1 - S(t, T.out + 0.2, 1.3));
  $('#scrim').style.opacity = shade;

  // captions
  for (const c of CAPS) {
    const out = S(t, c.out, 0.45); let any = 0;
    for (const [e, from] of [[c.ea, c.at], [c.eb, c.b2]]) {
      if (!e) continue;
      const k = S(t, from, 0.75), o = k * (1 - out); any = Math.max(any, o);
      css(e, { opacity: o * (e === c.ea && c.eb ? mix(1, 0.5, S(t, c.b2, 0.7)) : 1), transform: `translateY(${(1 - k) * 34 - out * 18}px)` });
    }
    c.e.style.visibility = any > 0.001 ? 'visible' : 'hidden';
  }
  $('#endcard').style.visibility = t < T.end ? 'hidden' : 'visible';
  [['.brand', 0], ['#promise', 0.3], ['#open', 0.55], ['#cta', 0.9], ['#sample', 1.2]].forEach(([s, d]) => { const k = S(t, T.end + d, 0.9), e = $(s); show(e, k); e.style.transform = `translateY(${(1 - k) * 30}px)`; });

  // cursor: two visits, each ends in one press
  const sz = L.cs * 0.5, b = UI.answer, [ax, ay] = toFrame(b.x + b.w * 0.62, b.y + b.h * 0.62), bf = UI.fix.button, q = L.fix.w / UI.fix.open.w;
  const visits = [[T.askClick, ax, ay], [T.fixClick, L.fix.x + (bf.x + bf.w * 0.6) * q, L.fix.y + (bf.y + bf.h * 0.62) * q]];
  let cx = 0, cy = 0, co = 0, ring = [0, 0, 0, 0];
  for (const [c, x, y] of visits) if (t > c - 2 && t < c + 1.5) {
    const k = S(t, c - 1.35, 1.15), off = S(t, c + 0.35, 0.9);
    cx = x + (1 - k) * W * 0.16 + off * 40; cy = y + (1 - k) * H * 0.34 + off * 70; co = S(t, c - 1.35, 0.35) * (1 - S(t, c + 0.35, 0.5));
    const press = S(t, c - 0.12, 0.12) * (1 - S(t, c, 0.22)); $('#cursor').style.transform = `translate(${cx}px, ${cy}px) scale(${1 - 0.14 * press})`;
    ring = [x, y, S(t, c - 0.02, 0.7), 1];
  }
  show($('#cursor'), co);
  const rr = ring[2] * L.cs * 0.95; show($('#ripple'), ring[3] * Math.min(1, ring[2] * 8) * (1 - ring[2]) * 0.7);
  css($('#ripple'), { width: rr * 2 + 'px', height: rr * 2 + 'px', transform: `translate(${ring[0] - rr}px, ${ring[1] - rr}px)`, boxShadow: 'inset 0 0 0 4px #fff' });
};
$('#scrim').style.background = WIDE
  ? 'linear-gradient(90deg, #0b0b0d 0%, #0b0b0df5 26%, #0b0b0dd0 35%, #0b0b0d70 42%, #0b0b0d20 48%, #0b0b0d00 53%)'
  : 'linear-gradient(180deg, #0b0b0d 0%, #0b0b0d 22%, #0b0b0dd8 25%, #0b0b0d60 28%, #0b0b0d00 31%)';

// ---------- timeline, scenes and sound ----------
const tl = gsap.timeline({ paused: true });
for (const [name, t] of [['hook', 0], ['live', T.dive], ['question', T.ask], ['again', T.again], ['fix', T.fix], ['blocked', T.block], ['end', T.out]]) tl.addLabel('scene:' + name, t);
OM3.film(stage, tl, T.D, null, draw);
OM.music({ src: 'assets/music/film-cut.wav', start: 0, bpm: 118, arrange: 'off', fade: 1.5, sfx: -8 });   // already cut to the film by music.sh
OM.sfx('click', T.askClick, { gain: 0.6 });
OM.sfx('click', T.fixClick, { gain: 0.6 });
OM.sfx('type', T.type, { dur: 0.85, gain: 0.35 });
OM.sfx('thud', T.blocked, { gain: 0.5 });
window.__timelines = window.__timelines || {}; window.__timelines['film'] = tl;
