"use strict";

// A linked phone must never hand its credential to another device that
// announces itself on the network as the PC.

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const PC = "http://192.168.1.20:38471";
const STRANGER = "http://192.168.1.66:38471";

async function openPhone(pairing) {
  const requests = [];
  const element = () => ({ style: {}, classList: { add() {}, remove() {}, toggle() {} } });
  const window = {
    Android: {
      loadPairing: () => pairing,
      savePairing: saved => { pairing = saved; },
      httpAsync(id, method, url, body, token) {
        requests.push({ url, token });
        window.__onHttpAsync(id, JSON.stringify({ ok: true, protocol: 2 }));
      },
    },
  };
  const context = vm.createContext({
    window,
    console,
    URL,
    navigator: { language: "es" },
    t: key => key,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    document: { getElementById: element, querySelector: () => null, querySelectorAll: () => [], createElement: element },
    setInterval() {},
    setTimeout() {},
    clearTimeout() {},
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../gui/phone.js"), "utf8"), context);
  await new Promise(setImmediate);
  return { requests, state: vm.runInContext("state", context), announce: window.onBeaconRaw };
}

async function main() {
  const linked = await openPhone(JSON.stringify({ base: PC, lan: PC, token: "secret" }));
  assert.ok(linked.requests.some(sent => sent.url === PC + "/me" && sent.token === "secret"));
  linked.announce(`AR2|${STRANGER}|-|reconnect|0`);
  linked.announce(`AR1|192.168.1.66|38471|-`);
  await new Promise(setImmediate);
  assert.deepEqual(linked.requests.filter(sent => !sent.url.startsWith(PC)), []);
  assert.equal(linked.state.base, PC);

  const unlinked = await openPhone("");
  unlinked.announce(`AR2|${PC}|-|reconnect|0`);
  assert.equal(unlinked.state.found.url, PC, "a new phone still finds the PC");
  assert.ok(unlinked.requests.every(sent => !sent.token));
  console.log("A linked phone only talks to its own PC.");
}

main().catch(err => { console.error(err); process.exitCode = 1; });
