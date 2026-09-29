"""G15.3 — the Nest Capture extension (1.2.0), exercised for real under node.

The extension's JS runs in a node ``vm`` context with stubbed ``chrome`` / ``fetch`` / DOM, so a
regression in what it sends or shows fails the suite instead of surfacing only by hand:
- background.js sends the saved token (trimmed) as X-Nest-Token, and none when no token is saved;
  a 401 or 429 comes back with auth:true (so content.js shows a toast), other errors do not; a saved
  token that no header can carry never reaches fetch() and is reported as a token problem.
- options.js confirms an endpoint save, strips invisible zero-width characters from a pasted token,
  and refuses one with a character a header can't carry.
- content.js shows the auth toast once, and saving a token re-captures the page the user is on.
- The manifest lets the extension reach a local Nest on any port.
Skipped when node is not installed (like the inline-JS parse check in test_g15_2).
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

EXT = Path(__file__).resolve().parent.parent / "extension"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node not available to run the extension JS")


def _run(tmp_path, script):
    p = tmp_path / "harness.js"
    p.write_text(script, encoding="utf-8")
    out = subprocess.run([NODE, str(p)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


BACKGROUND = r"""
const fs = require('fs'), vm = require('vm');
const src = fs.readFileSync(%(src)s, 'utf8');
function load(local, respond) {
  const calls = [];
  let listener = null;
  const ctx = {
    chrome: {
      storage: {
        sync: { get: (d, cb) => cb(Object.assign({}, d)) },
        local: { get: (d, cb) => cb(Object.assign({}, d, local)) },
      },
      runtime: { onMessage: { addListener: (fn) => { listener = fn; } } },
      webNavigation: { onHistoryStateUpdated: { addListener: () => {} } },
      tabs: { sendMessage: () => {} },
    },
    fetch: (url, opts) => { calls.push({ url: url, headers: opts.headers }); return respond(); },
    console: console, Promise: Promise, JSON: JSON, String: String, Object: Object,
  };
  vm.createContext(ctx);
  vm.runInContext(src, ctx);
  return new Promise((resolve) => {
    const returned = listener({ type: 'nest-capture', payload: { url: 'u' } }, {}, (reply) =>
      resolve({ reply: reply, calls: calls, returned: returned }));
  });
}
const reply = (status, body) => () => Promise.resolve({ ok: status < 300, status: status,
  json: () => Promise.resolve(body) });
const zw = 'tok' + String.fromCharCode(0x200B);
(async () => {
  const out = {};
  out.ok = await load({ accessToken: '  tok  ' }, reply(200, { ok: true, added: 1, total: 5 }));
  out.none401 = await load({}, reply(401, { ok: false, error: 'SERVER-401-TEXT' }));
  out.bad401 = await load({ accessToken: 'bad' }, reply(401, { ok: false, error: 'x' }));
  out.e500 = await load({ accessToken: 'tok' }, reply(500, { ok: false, error: 'boom' }));
  out.e429 = await load({ accessToken: 'bad' }, reply(429, { ok: false, error: 'too many' }));
  out.zw = await load({ accessToken: zw }, reply(200, { ok: true }));
  out.down = await load({ accessToken: 'tok' }, () => Promise.reject(new Error('refused')));
  console.log(JSON.stringify(out));
})();
"""


@needs_node
def test_background_sends_the_token_and_flags_every_token_problem(tmp_path):
    r = _run(tmp_path, BACKGROUND % {"src": json.dumps(str(EXT / "background.js"))})
    ok = r["ok"]
    assert ok["returned"] is True                                      # the channel stays open
    assert ok["calls"][0]["headers"]["X-Nest-Token"] == "tok"           # trimmed
    assert ok["reply"] == {"ok": True, "added": 1, "total": 5}
    none = r["none401"]
    assert "X-Nest-Token" not in none["calls"][0]["headers"]
    assert none["reply"] == {"ok": False, "auth": True, "error": "SERVER-401-TEXT"}
    assert r["bad401"]["reply"]["auth"] is True and "rejected the saved access token" in r["bad401"]["reply"]["error"]
    assert "auth" not in r["e500"]["reply"] and r["e500"]["reply"]["error"] == "server HTTP 500: boom"
    assert r["e429"]["reply"]["auth"] is True and "too many" in r["e429"]["reply"]["error"]
    assert r["zw"]["calls"] == [] and r["zw"]["reply"]["auth"] is True       # never sent, and said why
    assert "characters a token can't have" in r["zw"]["reply"]["error"]
    assert "auth" not in r["down"]["reply"] and r["down"]["reply"]["error"].startswith("server unreachable")


OPTIONS = r"""
const fs = require('fs'), vm = require('vm');
const src = fs.readFileSync(%(src)s, 'utf8');
const els = {};
const el = (id) => els[id] || (els[id] = { id: id, value: '', placeholder: '', textContent: '', handlers: {},
  addEventListener: function (t, fn) { this.handlers[t] = fn; } });
const store = { sync: {}, local: {} };
const area = (name) => ({
  get: (d, cb) => cb(Object.assign({}, d, store[name])),
  set: (v, cb) => { Object.assign(store[name], v); cb && cb(); },
  remove: (k, cb) => { delete store[name][k]; cb && cb(); },
});
const ctx = { document: { getElementById: el }, chrome: { storage: { sync: area('sync'), local: area('local') } },
  setTimeout: () => 0, String: String, RegExp: RegExp };
vm.createContext(ctx);
vm.runInContext(src, ctx);
const out = {};
el('ep').value = 'http://127.0.0.1:8964/capture';
el('save').handlers.click();
out.endpoint = store.sync.captureEndpoint;
out.saved = el('status').textContent;
el('tok').value = String.fromCharCode(0x200B) + ' abc-DEF_123 ' + String.fromCharCode(0xFEFF);
el('saveTok').handlers.click();
out.token = store.local.accessToken;
delete store.local.accessToken;
el('tok').value = 'abc' + String.fromCharCode(0x2014) + 'def';
el('saveTok').handlers.click();
out.smart = store.local.accessToken === undefined ? null : store.local.accessToken;
out.smartMsg = el('tokStatus').textContent;
console.log(JSON.stringify(out));
"""


@needs_node
def test_options_confirms_saves_and_refuses_an_unsendable_token(tmp_path):
    src = (EXT / "options.js").read_text(encoding="utf-8")
    # a top-level `var status` IS window.status (a string) in a browser: the confirmation vanished
    assert not re.search(r"^\s*var\s+status\b", src, re.M)
    r = _run(tmp_path, OPTIONS % {"src": json.dumps(str(EXT / "options.js"))})
    assert r["endpoint"] == "http://127.0.0.1:8964/capture" and r["saved"] == "Saved."
    assert r["token"] == "abc-DEF_123"                                # zero-width characters stripped
    assert r["smart"] is None and "characters a Nest token can't have" in r["smartMsg"]


CONTENT = r"""
const fs = require('fs'), vm = require('vm');
const src = fs.readFileSync(%(src)s, 'utf8');
const sent = [], toasts = [];
let storageListener = null;
const replies = [{ ok: false, auth: true, error: 'Nest needs your access token' },
                 { ok: true, added: 1, total: 2 }];
const node = () => ({ style: {}, remove() {}, set textContent(t) { toasts.push(t); } });
const ctx = {
  window: { addEventListener: () => {}, dispatchEvent: () => {} },
  document: {
    querySelector: (sel) => (sel.indexOf('listing-card') >= 0 ? {} : null),
    getElementById: () => null, createElement: node, body: {},
    documentElement: { outerHTML: '<html></html>', appendChild: () => {} },
    title: 't',
  },
  location: { href: 'https://streeteasy.com/for-rent/nyc', pathname: '/for-rent/nyc' },
  chrome: {
    runtime: {
      sendMessage: (msg, cb) => { sent.push(msg.payload.url); cb(replies.shift() || { ok: true }); },
      onMessage: { addListener: () => {} },
      lastError: undefined,
    },
    storage: { onChanged: { addListener: (fn) => { storageListener = fn; } } },
  },
  setTimeout: (fn) => setTimeout(fn, 0), clearTimeout: clearTimeout,
  Set: Set, Event: function () {}, console: { debug: () => {} },
};
ctx.window.window = ctx.window;
vm.createContext(ctx);
vm.runInContext(src, ctx);
const tick = () => new Promise((r) => setTimeout(r, 50));
(async () => {
  await tick();
  const afterFirst = sent.length;
  storageListener({ accessToken: { newValue: 'tok' } }, 'local');   // the user saved a token
  await tick();
  storageListener({ accessToken: { newValue: 'tok2' } }, 'local');  // already captured: no resend
  await tick();
  console.log(JSON.stringify({ afterFirst: afterFirst, sent: sent, toasts: toasts,
                               hasListener: storageListener !== null }));
})();
"""


@needs_node
def test_saving_a_token_recaptures_the_page_the_user_is_on(tmp_path):
    r = _run(tmp_path, CONTENT % {"src": json.dumps(str(EXT / "content.js"))})
    assert r["hasListener"] is True
    assert r["afterFirst"] == 1                                      # refused: the auth toast
    assert r["sent"] == ["https://streeteasy.com/for-rent/nyc"] * 2   # re-sent once, after the token
    assert r["toasts"][0] == "Nest needs your access token"
    assert r["toasts"][1].startswith("Nest captured")


def test_the_manifest_reaches_a_local_nest_on_any_port():
    m = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    hosts = m["host_permissions"]
    assert "http://127.0.0.1/*" in hosts and "http://localhost/*" in hosts   # a pattern without a port
    assert not any(re.search(r"(127\.0\.0\.1|localhost):\d+", h) for h in hosts)
    assert "https://*.up.railway.app/*" in hosts
