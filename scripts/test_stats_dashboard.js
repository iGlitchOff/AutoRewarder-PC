"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

async function main() {
  const html = fs.readFileSync(path.join(__dirname, "../gui/dashboard.html"), "utf8");
  const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
  const listeners = {};
  const status = { hidden: true, textContent: "" };
  const timestamp = { textContent: "last verified time" };
  const btn = {
    addEventListener: (name, fn) => { listeners[name] = fn; },
    querySelector: () => null,
    classList: { toggle() {} },
  };
  const cache = { derived: { is_estimate: true } };
  let visible = null;
  let liveRefreshes = 0;
  const api = {
    get_current_account: async () => null,
    get_all_stats: async () => [],
    get_stats: async () => cache,
    refresh_balance: async () => { liveRefreshes++; return { ok: false, error: "busy" }; },
  };
  const context = {
    console,
    t: key => key,
    pywebview: { api },
    window: { pywebview: { api }, addEventListener: (name, fn) => { listeners[name] = fn; } },
    document: {
      addEventListener() {},
      getElementById(id) {
        return { refresh_btn: btn, refresh_status: status, total_sub: timestamp }[id] || null;
      },
    },
  };
  vm.createContext(context);
  vm.runInContext(script, context);
  context.render_current_stats = stats => { visible = stats; };
  context.render_accounts = () => {};
  listeners.pywebviewready();
  await new Promise(setImmediate);
  assert.equal(visible, cache);
  assert.equal(liveRefreshes, 0, "dashboard load must not open Edge");
  await listeners.click();
  assert.equal(liveRefreshes, 1);
  assert.equal(status.textContent, "refresh_error_busy");
  assert.equal(timestamp.textContent, "last verified time");
  assert.equal(visible, cache);
  console.log("Dashboard opens from cache; busy refresh preserves the timestamp.");
}

main().catch(err => { console.error(err); process.exitCode = 1; });
