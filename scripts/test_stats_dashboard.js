"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

async function main() {
  const html = fs.readFileSync(path.join(__dirname, "../gui/dashboard.html"), "utf8");
  const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
  const listeners = {};
  const chart = { clientWidth: 640, replaceChildren(...columns) { this.columns = columns; } };
  const empty = {};
  const status = { hidden: true, textContent: "" };
  const timestamp = { textContent: "last verified time" };
  const btn = {
    addEventListener: (name, fn) => { listeners[name] = fn; },
    querySelector: () => null,
    classList: { toggle() {} },
  };
  const cache = { account: { id: "a", first_setup_done: true }, derived: { is_estimate: true } };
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
      createElement: () => ({ style: {}, append(...children) { this.children = children; } }),
      getElementById(id) {
        return { runs_chart: chart, runs_empty: empty, refresh_btn: btn, refresh_status: status, total_sub: timestamp }[id] || null;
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
  api.refresh_balance = async () => ({ ok: false, error: "sign_in" });
  await listeners.click();
  assert.equal(status.textContent, "refresh_error_sign_in");
  assert.equal(timestamp.textContent, "last verified time");
  assert.equal(visible, cache);
  context.render_runs_chart({
    "2026-12-01": { pc: 10, points_estimate: 30 },
    "2026-12-02": { pc: 10, verified_points: 0 },
    "2026-12-03": { pc: 10, verified_points: 3 },
  });
  assert.deepEqual(chart.columns.map(col => col.children[0].textContent), ["—", "0", "3"]);
  assert.equal(chart.columns[1].children[1].style.height, "0px");
  console.log("Cached dashboard, manual refresh and verified chart totals passed.");
}

main().catch(err => { console.error(err); process.exitCode = 1; });
