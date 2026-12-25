// Link rules of the phone app, against small local servers that stand in for PCs.
const assert = require("assert");
const crypto = require("crypto");
const fs = require("fs");
const http = require("http");
const path = require("path");
const vm = require("vm");

const GUI = path.join(__dirname, "..", "gui");
const hmac = (key, text) => crypto.createHmac("sha256", key).update(text).digest("hex");
const wait = (ms) => new Promise((done) => setTimeout(done, ms));

/** A PC: `answer(path, body, base)` gives [status, json]. Records tokens it sees. */
async function pc(answer) {
  const seen = { tokens: [], paths: [] };
  const server = http.createServer((req, res) => {
    let raw = "";
    req.on("data", (part) => (raw += part));
    req.on("end", () => {
      const auth = req.headers.authorization;
      if (auth) seen.tokens.push(auth.slice(7));
      seen.paths.push(req.url.split("?")[0]);
      const [status, body] = answer(req.url, raw ? JSON.parse(raw) : null, seen.base);
      res.writeHead(status, { "Content-Type": "application/json" });
      res.end(JSON.stringify(body));
    });
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  seen.base = "http://127.0.0.1:" + server.address().port;
  seen.close = () => server.close();
  return seen;
}

function realPc(token) {
  return (url, body, base) => {
    const parsed = new URL(url, base);
    if (parsed.pathname === "/verify") {
      if (parsed.searchParams.get("id") !== hmac(token, "id").slice(0, 16)) {
        return [401, { ok: false, error: "auth" }];
      }
      return [200, { ok: true, proofs: [hmac(token, parsed.searchParams.get("nonce") + "|" + base)] }];
    }
    return [200, { ok: true, account: "A" }];
  };
}

/** Run phone.js with a stub page and the Android calls it needs. */
function phone(saved) {
  const elements = {};
  const element = (id) =>
    (elements[id] = elements[id] || {
      value: "", textContent: "", hidden: false, style: {}, dataset: {},
      options: [], childNodes: [], children: [], attributes: [],
      classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
      addEventListener(name, fn) { this["on_" + name] = fn; },
      setAttribute() {}, getAttribute: () => null, removeAttribute() {}, querySelectorAll: () => [],
      appendChild() {}, closest: () => null,
    });
  const box = {
    console: { log() {}, warn() {}, error() {} }, URL, AbortController, crypto: crypto.webcrypto,
    setTimeout, clearTimeout, setInterval: () => 0, clearInterval() {},
    navigator: { language: "es" }, localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    document: {
      getElementById: element, querySelector: () => null, querySelectorAll: () => [],
      createElement: () => element("new"), addEventListener() {}, body: element("body"),
      documentElement: element("html"), head: element("head"),
    },
  };
  box.window = box;
  box.Node = { ELEMENT_NODE: 1, TEXT_NODE: 3 };
  box.addEventListener = () => {};
  box.saved = saved ? JSON.stringify(saved) : "";
  box.Android = {
    hmacSha256: hmac,
    loadPairing: () => box.saved,
    savePairing: (raw) => { box.saved = raw; },
    clearPairing: () => { box.saved = ""; },
    httpAsync(id, method, url, body, token) {
      const req = http.request(url, { method, headers: token ? { Authorization: "Bearer " + token } : {} }, (res) => {
        let raw = "";
        res.on("data", (part) => (raw += part));
        res.on("end", () => box.__onHttpAsync(id, JSON.stringify({ status: res.statusCode, ...JSON.parse(raw) })));
      });
      req.on("error", (error) => box.__onHttpAsync(id, JSON.stringify({ ok: false, error: error.message })));
      req.end(body || undefined);
    },
  };
  vm.createContext(box);
  for (const name of ["i18n.js", "phone.js"]) {
    vm.runInContext(fs.readFileSync(path.join(GUI, name), "utf8"), box, { filename: name });
  }
  box.get = (code) => vm.runInContext(code, box);
  box.element = element;
  return box;
}

const TOKEN = "a1".repeat(32);
const linked = (base, extra) => ({ base, lan: "", token: TOKEN, account: "A", ...extra });
const announce = (url) => `AR2|${url}|-|reconnect|0`;

async function impostorNeverGetsTheToken() {
  const home = await pc(realPc(TOKEN));
  // Relays the real PC's own proof, which covers another address.
  const thief = await pc((url) => {
    if (!url.startsWith("/verify")) return [200, { ok: true }];
    return realPc(TOKEN)(url, null, home.base);
  });
  const old = await pc(() => [404, { ok: false }]);
  const app = phone(linked(home.base));
  await wait(150);
  assert.ok(home.tokens.includes(TOKEN), "the real PC gets the token");
  assert.strictEqual(JSON.parse(app.saved).verifiesPc, true);
  app.onBeaconRaw(announce(thief.base));
  app.onBeaconRaw(announce(old.base));
  await wait(200);
  assert.ok(thief.paths.includes("/verify"));
  assert.deepStrictEqual([thief.tokens, old.tokens], [[], []]);
  assert.strictEqual(app.get("state.base"), home.base);

  const moved = await pc(realPc(TOKEN));
  app.onBeaconRaw(announce(moved.base));
  await wait(200);
  assert.strictEqual(app.get("state.base"), moved.base, "follows its own PC to a new address");
  [home, thief, old, moved].forEach((server) => server.close());
}

async function olderPcStillWorksUntilOneProvesItself() {
  const old = await pc((url) => (url.startsWith("/verify") ? [404, { ok: false }] : [200, { ok: true, account: "A" }]));
  const app = phone(linked(old.base));
  await wait(150);
  assert.ok(old.tokens.includes(TOKEN));
  const stranger = await pc(() => [404, { ok: false }]);
  app.onBeaconRaw(announce(stranger.base));
  app.onBeaconRaw(`AR1|127.0.0.1|${new URL(stranger.base).port}|-`);
  await wait(150);
  assert.deepStrictEqual(stranger.tokens, [], "an announced address always needs proof");
  assert.strictEqual(app.get("state.base"), old.base);
  stranger.close();
  old.tokens.length = 0;
  phone(linked(old.base, { verifiesPc: true }));
  await wait(150);
  assert.deepStrictEqual(old.tokens, []);
  old.close();
}

async function anotherAccountOnThePcKeepsTheLink() {
  const home = await pc((url, body, base) =>
    url.startsWith("/verify") ? realPc(TOKEN)(url, body, base) : [409, { ok: false, error: "other_account" }]);
  const app = phone(linked(home.base));
  await wait(200);
  assert.strictEqual(app.get("state.token"), TOKEN);
  assert.notStrictEqual(app.saved, "");
  home.close();

  const gone = await pc(() => [401, { ok: false, error: "auth" }]);
  const unlinked = phone(linked(gone.base));
  await wait(200);
  assert.strictEqual(unlinked.get("state.token"), "");
  gone.close();
}

async function refusedCodeSaysWhyAndStaysOnScreen() {
  const asked = [];
  const home = await pc((url, body) => {
    if (url !== "/pair") return [200, { ok: true }];
    asked.push(body);
    return [400, { ok: false, error: "bad_code" }];
  });
  const app = phone();
  app.onBeaconRaw(announce(home.base));
  app.element("pair_code").value = "123456";
  await app.get("doPair()");
  const status = () => app.element("pair_status").textContent;
  assert.match(status(), /no coincide/);
  app.onBeaconRaw(announce(home.base));
  assert.match(status(), /no coincide/, "the PC's announcement must not hide the reason");
  app.element("pair_code").on_input();
  app.onBeaconRaw(announce(home.base));
  assert.doesNotMatch(status(), /no coincide/);
  // A signature scanned for another code is not sent with a typed one.
  app.onBeaconRaw(`AR2|${home.base}|654321|${"f".repeat(16)}|${Math.floor(Date.now() / 1000) + 500}`);
  app.element("pair_code").value = "111111";
  await app.get("doPair()");

  assert.strictEqual(asked[1].sig, "");
  home.close();
}

(async () => {
  for (const check of [
    impostorNeverGetsTheToken, olderPcStillWorksUntilOneProvesItself,
    anotherAccountOnThePcKeepsTheLink, refusedCodeSaysWhyAndStaysOnScreen,
  ]) {
    await check();
    console.log("ok", check.name);
  }
  process.exit(0);
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
