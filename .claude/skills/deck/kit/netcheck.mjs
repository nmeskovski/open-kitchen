// Counts the requests the PAGE makes (DevTools Network domain, page target only; Chrome's own background
// traffic is not counted) while stepping through the whole deck with the → key. Expect 1: the HTML itself.
// usage: node netcheck.mjs <url> [presses=30]      (Node >= 22: built-in fetch and WebSocket)
// Chrome path: $CHROME, default the macOS app bundle.
import { spawn } from 'node:child_process';
const CH = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const [url, presses = '30'] = process.argv.slice(2);
if (!url) { console.error('usage: node netcheck.mjs <url> [presses=30]'); process.exit(2); }
const ch = spawn(CH, ['--headless=new', '--disable-gpu', '--no-first-run', '--remote-debugging-port=9333',
  '--user-data-dir=/tmp/deck-net-prof', '--window-size=1920,1080', 'about:blank'], { stdio: 'ignore' });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let targets;
for (let i = 0; i < 50; i++) { try { targets = await (await fetch('http://127.0.0.1:9333/json')).json(); break; } catch { await sleep(200); } }
if (!targets) { console.error('Chrome did not start; set $CHROME'); ch.kill(); process.exit(1); }
const ws = new WebSocket(targets.find(t => t.type === 'page').webSocketDebuggerUrl);
await new Promise(r => ws.onopen = r);
let id = 0; const pend = new Map(); const reqs = [];
ws.onmessage = m => { const d = JSON.parse(m.data);
  if (d.id && pend.has(d.id)) { pend.get(d.id)(d.result); pend.delete(d.id); }
  if (d.method === 'Network.requestWillBeSent') reqs.push(d.params.request.url); };
const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
await send('Network.enable'); await send('Page.enable'); await send('Runtime.enable');
await send('Page.navigate', { url }); await sleep(2500);
for (let k = 0; k < +presses; k++) {
  for (const type of ['keyDown', 'keyUp']) await send('Input.dispatchKeyEvent', { type, key: 'ArrowRight', code: 'ArrowRight', windowsVirtualKeyCode: 39 });
  await sleep(300);
}
const h = await send('Runtime.evaluate', { expression: 'location.hash' });
console.log(`final hash after ${presses} x →:`, h.result.value);
console.log('page requests:', reqs.length); reqs.forEach(u => console.log('  ' + u));
ws.close(); ch.kill(); process.exit(0);
