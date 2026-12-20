// The MacBook, modelled in code: milled body, keyboard with legends, trackpad. Units: 1 = 10 cm.
// makeMac(stage, { metal, appName, board, boardEnd }) returns the parts the film moves.
window.makeMac = function (stage, V) {
  const rad = THREE.MathUtils.degToRad, aniso = stage.renderer.capabilities.getMaxAnisotropy();
  // ---------- helpers ----------
  const rr = (w, h, r, S = THREE.Shape) => {
    const s = new S(), x = -w / 2, y = -h / 2;
    s.moveTo(x + r, y); s.lineTo(x + w - r, y); s.absarc(x + w - r, y + r, r, -Math.PI / 2, 0); s.lineTo(x + w, y + h - r);
    s.absarc(x + w - r, y + h - r, r, 0, Math.PI / 2); s.lineTo(x + r, y + h); s.absarc(x + r, y + h - r, r, Math.PI / 2, Math.PI);
    s.lineTo(x, y + r); s.absarc(x + r, y + r, r, Math.PI, Math.PI * 1.5); return s;
  };
  const slab = (w, h, t, r, bevel) => {          // a milled plate in XY, centred, thickness t in Z
    const g = new THREE.ExtrudeGeometry(rr(w - 2 * bevel, h - 2 * bevel, r - bevel), { depth: t - 2 * bevel, bevelEnabled: true, bevelThickness: bevel, bevelSize: bevel, bevelSegments: 8, curveSegments: 32 });
    g.translate(0, 0, -(t - 2 * bevel) / 2); return g;
  };
  const face = (w, h, r) => {                     // a flat rounded rectangle with 0–1 UVs
    const g = new THREE.ShapeGeometry(rr(w, h, r), 24), p = g.attributes.position, uv = g.attributes.uv;
    for (let i = 0; i < p.count; i++) uv.setXY(i, p.getX(i) / w + 0.5, p.getY(i) / h + 0.5);
    return g;
  };
  const paint = (w, h, draw) => {
    const c = document.createElement('canvas'); c.width = w; c.height = h; draw(c.getContext('2d'), w, h);
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = aniso; return t;
  };
  const metal = new THREE.MeshPhysicalMaterial({ color: V.metal, metalness: 0.92, roughness: 0.42, clearcoat: 0.12, clearcoatRoughness: 0.6 });
  const black = new THREE.MeshStandardMaterial({ color: '#070708', roughness: 0.5 });
  const add = (parent, geo, mat, x, y, z, shadow = true) => { const m = new THREE.Mesh(geo, mat); m.position.set(x, y, z); m.castShadow = shadow; m.receiveShadow = true; parent.add(m); return m; };

  // ---------- base ----------
  const W = 3.126, L = 2.212, BT = 0.108, LT = 0.042, TOP = BT + 0.012;
  const mac = new THREE.Group(); stage.add(mac);
  const base = new THREE.Group(); base.rotation.x = -Math.PI / 2; base.position.y = TOP - BT / 2; mac.add(base);   // XY here is the deck: +y is away from the user
  add(base, slab(W, L, BT, 0.105, 0.016), metal, 0, 0, 0);
  const deck = BT / 2 + 0.0008;
  for (const [x, y] of [[-1.3, -0.85], [1.3, -0.85], [-1.3, 0.85], [1.3, 0.85]]) add(base, new THREE.CylinderGeometry(0.1, 0.1, 0.014, 40).rotateX(Math.PI / 2), black, x, y, -BT / 2 - 0.005);
  add(base, face(0.42, 0.016, 0.0078), black, 0, -L / 2 + 0.012, deck, false);                                      // finger scoop at the front edge

  // keyboard: well, keys, legends
  const KW = 2.745, PITCH = (KW - 0.03) / 14.5, KH = PITCH, WELL = 6 * KH + 0.03, KY = 0.40;
  add(base, face(KW, WELL, 0.045), new THREE.MeshStandardMaterial({ color: '#050506', roughness: 0.75 }), 0, KY, deck, false);
  const ROWS = [
    [['esc', 1.5], '', '', '', '', '', '', '', '', '', '', '', '', ''],
    ['`', '1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '-', '=', ['delete', 1.5]],
    [['tab', 1.5], 'Q', 'W', 'E', 'R', 'T', 'Y', 'U', 'I', 'O', 'P', '[', ']', '\\'],
    [['caps lock', 1.75], 'A', 'S', 'D', 'F', 'G', 'H', 'J', 'K', 'L', ';', "'", ['return', 1.75]],
    [['shift', 2.25], 'Z', 'X', 'C', 'V', 'B', 'N', 'M', ',', '.', '/', ['shift', 2.25]],
    ['fn', 'control', 'option', ['command', 1.25], ['', 5], ['command', 1.25], 'option', '‹', '⌃', '›'],
  ];
  const keyMat = new THREE.MeshPhysicalMaterial({ color: '#121214', roughness: 0.62, metalness: 0, clearcoat: 0.08, clearcoatRoughness: 0.7 });
  const keyGeo = new Map(), labels = [];
  const GAP = 0.021, KT = 0.016;
  ROWS.forEach((row, r) => {
    let x = -KW / 2 + 0.015;
    for (const k of row) {
      const [text, units] = Array.isArray(k) ? k : [k, 1], w = units * PITCH - GAP, h = KH - GAP, id = units;
      if (!keyGeo.has(id)) keyGeo.set(id, slab(w, h, KT, 0.026, 0.004));
      const cx = x + (units * PITCH) / 2, cy = KY + WELL / 2 - 0.015 - KH * (r + 0.5);
      add(base, keyGeo.get(id), keyMat, cx, cy, deck + KT / 2, false);
      if (text) labels.push([text, cx, cy, w]);
      x += units * PITCH;
    }
  });
  const legends = paint(4096, Math.round((4096 * WELL) / KW), () => {});
  OM3.ready(document.fonts.load('500 40px "Inter"').then(() => {
    const c = legends.image, g = c.getContext('2d'), s = c.width / KW;
    g.fillStyle = '#e9e9ee'; g.textAlign = 'center'; g.textBaseline = 'middle';
    for (const [text, cx, cy, w] of labels) {
      const long = text.length > 1; g.font = `500 ${long ? 44 : 88}px "Inter"`;
      g.fillText(text, (cx + KW / 2) * s, (WELL / 2 - (cy - KY)) * s + (long ? 48 : 4), w * s * 0.9);
    }
    legends.needsUpdate = true;
  }));
  const legendMat = new THREE.MeshBasicMaterial({ map: legends, transparent: true, toneMapped: false, opacity: 0.8 });
  add(base, face(KW, WELL, 0.045), legendMat, 0, KY, deck + KT + 0.0012, false);

  // trackpad and speaker grilles
  const padEdge = new THREE.MeshStandardMaterial({ color: '#0d0d0f', roughness: 0.6, metalness: 0.4 });
  add(base, face(1.316, 0.816, 0.047), padEdge, 0, -0.66, deck, false);
  add(base, face(1.305, 0.805, 0.042), new THREE.MeshPhysicalMaterial({ color: V.metal, metalness: 0.75, roughness: 0.36, clearcoat: 0.25, clearcoatRoughness: 0.4 }), 0, -0.66, deck + 0.0009, false);
  const dots = paint(256, 2560, (g, w, h) => { g.fillStyle = '#000'; for (let y = 10; y < h; y += 20) for (let x = 10 + ((y / 20) % 2 ? 10 : 0); x < w; x += 20) { g.beginPath(); g.arc(x, y, 5.2, 0, 7); g.fill(); } });
  for (const sx of [-1, 1]) add(base, new THREE.PlaneGeometry(0.112, 1.12), new THREE.MeshStandardMaterial({ map: dots, transparent: true, roughness: 0.9 }), sx * (W / 2 - 0.1), KY, deck, false);

  // ---------- lid: stands in XY with the screen towards +z, turns about its bottom edge ----------
  const HZ = -L / 2 + 0.05, HY = TOP + 0.012;
  add(mac, new THREE.CylinderGeometry(0.034, 0.034, 2.62, 48).rotateZ(Math.PI / 2), black, 0, TOP - 0.006, HZ - 0.004);
  const lid = new THREE.Group(); lid.position.set(0, HY, HZ); mac.add(lid);
  const LH = 2.112, SW = 3.024, SH = SW / (3024 / 1964), SY = 0.085 + SH / 2;
  add(lid, slab(W, LH, LT, 0.105, 0.012), metal, 0, LH / 2, -LT / 2);
  add(lid, face(W - 0.028, LH - 0.028, 0.094), new THREE.MeshPhysicalMaterial({ color: '#020203', roughness: 0.3, specularIntensity: 0.25, clearcoat: 0.12, clearcoatRoughness: 0.1 }), 0, LH / 2, 0.0012, false);

  // Fine light edges: one round the lid, one round the screen, so the black bezel between them reads clearly.
  const outline = (w, h, r, t, color, y, z) => {
    const shape = rr(w + 2 * t, h + 2 * t, r + t); shape.holes.push(rr(w, h, r, THREE.Path));
    const m = add(lid, new THREE.ShapeGeometry(shape, 24), new THREE.MeshBasicMaterial({ color, toneMapped: false, polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -4 }), 0, y, z, false); m.receiveShadow = false;
  };
  outline(W - 0.028, LH - 0.028, 0.094, 0.0075, '#85878e', LH / 2, 0.0016);
  outline(SW, SH, 0.035, 0.0045, '#47484e', SY, 0.0022);

  // ---------- the display: a desktop with the app, and a terminal in front of it ----------
  const PW = 4536, PH = 2946, K = PW / 3024, BAR = 74;      // canvas pixels; the capture is 1512 CSS px wide at 3x
  const bar = (g, name) => {
    g.save(); g.scale(K, K);
    g.fillStyle = '#17171a'; g.fillRect(0, 0, 3024, BAR);
    g.fillStyle = '#f2f2f5'; g.textBaseline = 'middle'; g.font = '700 27px "Inter"'; g.fillText(name, 52, BAR / 2 + 1);
    let x = 52 + g.measureText(name).width + 40; g.font = '500 27px "Inter"';
    for (const m of ['File', 'Edit', 'View', 'Window', 'Help']) { g.fillText(m, x, BAR / 2 + 1); x += g.measureText(m).width + 40; }
    g.textAlign = 'right'; g.fillText('Mon 21 Dec  9:41', 3024 - 52, BAR / 2 + 1); g.textAlign = 'left';
    g.restore();
  };
  const image = (url) => new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = no; i.src = url; });
  const fonts = Promise.all(['500 27px "Inter"', '600 27px "Inter"', '700 27px "Inter"', '500 70px "JetBrains Mono"', '700 70px "JetBrains Mono"'].map((f) => document.fonts.load(f)));
  const screens = {};
  const panel = (name, w, h, z) => {
    const map = paint(w, h, (g) => { g.fillStyle = '#0a0a0c'; g.fillRect(0, 0, w, h); });
    const mat = new THREE.MeshBasicMaterial({ map, toneMapped: false, transparent: true });
    const m = add(lid, face(SW, SH, 0.035), mat, 0, SY, 0.0026, false); m.receiveShadow = false; m.renderOrder = z;
    mat.polygonOffset = true; mat.polygonOffsetFactor = -z; mat.polygonOffsetUnits = -z * 4;
    return (screens[name] = { map, mat, mesh: m, g: map.image.getContext('2d') });
  };
  const board = panel('board', PW, PH, 1), end = panel('end', PW, PH, 2), term = panel('term', 3024, 1964, 3);
  for (const [s, url] of [[board, V.board], [end, V.boardEnd]])
    OM3.ready(Promise.all([image(url), fonts]).then(([i]) => { s.g.drawImage(i, 0, BAR * K, PW, PW / 1.6); bar(s.g, V.appName); s.map.needsUpdate = true; }));

  // The terminal is drawn again only when its text changes.
  let shown = null, fontsIn = false;
  const drawTerm = (lines) => {
    const key = JSON.stringify(lines); if (key === shown || !fontsIn) return; shown = key;
    const g = term.g; g.save(); g.fillStyle = '#0c0c0f'; g.fillRect(0, 0, 3024, 1964); g.save(); g.scale(1 / K, 1 / K); bar(g, 'Terminal'); g.restore();
    g.textBaseline = 'alphabetic'; let y = 350;
    for (const l of lines) {
      g.font = `${l.bold ? 700 : 500} 92px "JetBrains Mono"`;
      const w = g.measureText(l.text).width;
      if (l.mark) { g.globalAlpha = l.mark; g.fillStyle = '#4a1418'; g.beginPath(); g.roundRect(128, y - 112, w + 104, 164, 26); g.fill(); g.strokeStyle = '#e5484d'; g.lineWidth = 5; g.stroke(); g.globalAlpha = 1; }
      g.fillStyle = l.color; g.fillText(l.text, 180, y);
      if (l.caret) { g.fillStyle = '#e9e9ee'; g.fillRect(180 + w + 12, y - 78, 48, 100); }
      y += l.gap ?? 190;
    }
    g.restore(); term.map.needsUpdate = true;
  };
  OM3.ready(fonts.then(() => { fontsIn = true; }));
  const glow = new THREE.PointLight('#b9c8f5', 0, 6, 1.2); glow.position.set(0, SY + 0.55, 0.5); lid.add(glow);

  const OPEN = 108, back = rad(OPEN - 90); lid.rotation.x = -back;
  // A point of the app (CSS pixels of the 1512x945 page) as a point on the open lid.
  const at = (x, y) => {
    const lx = (x / 1512 - 0.5) * SW, ly = SY + SH / 2 - ((BAR + 2 * y) / 1964) * SH, n = 0.0026;
    return [lx, HY + ly * Math.cos(back) + n * Math.sin(back), HZ - ly * Math.sin(back) + n * Math.cos(back)];
  };
  return { group: mac, screens, glow, legendMat, drawTerm, at, pitch: OPEN - 90, unit: SW / 1512 };
};
