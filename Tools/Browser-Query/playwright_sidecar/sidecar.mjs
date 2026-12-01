#!/usr/bin/env node
/**
 * Shadow tab bridge — Playwright over CDP, one JSON object per stdin line.
 *
 * Doctrine (owner, 2026-09-23):
 *   - Playwright (playwright-core, Apache-2.0, Node import) drives BROWSER
 *     tasks only — tab inventory, surgical tab close, screenshots, open.
 *   - It attaches to the SHADOW browser ONLY (dedicated --user-data-dir +
 *     --remote-debugging-port). Since Chrome 136 Google ignores the debug
 *     port on the default profile, so the user's personal browser is
 *     unreachable BY DESIGN — exactly the ownership line we want.
 *   - This sidecar NEVER calls an LLM. It produces facts (tab lists,
 *     JPEG screenshots). The Python side decides: deterministic answer,
 *     or ONE direct vision call with no tools.
 *
 * Protocol: stdin line = {"id":N,"op":"status|tabs|close|screenshot|open|navigate",...}
 *           stdout line = {"id":N,"ok":true,"data":{...}} | {"id":N,"ok":false,"error":"..."}
 * Logs go to stderr only.
 */
import { chromium } from "playwright-core";
import readline from "node:readline";
import process from "node:process";

const CDP_URL = process.env.CDP_URL || "http://127.0.0.1:9222";
let browser = null;          // playwright Browser over CDP
let connecting = null;       // in-flight connect promise

async function getBrowser() {
  if (browser && browser.isConnected()) return browser;
  if (connecting) return connecting;
  connecting = chromium
    .connectOverCDP(CDP_URL, { timeout: 4000 })
    .then((b) => { browser = b; connecting = null; return b; })
    .catch((err) => { connecting = null; throw err; });
  return connecting;
}

function context() {
  const ctxs = browser.contexts();
  return ctxs.length ? ctxs[0] : null;
}

function pages() {
  const ctx = context();
  return ctx ? ctx.pages() : [];
}

/** Best-effort "active" page: the visible one, else the last opened. */
function activeRef(list) {
  for (let i = list.length - 1; i >= 0; i -= 1) {
    try {
      if (list[i].evaluate(() => document.visibilityState === "visible")) return i;
    } catch { /* detached page — keep scanning */ }
  }
  return list.length ? list.length - 1 : -1;
}

const handlers = {
  async status() {
    const list = pages();
    return { bridge: true, tabs: list.length, cdp: CDP_URL };
  },

  async tabs() {
    const list = pages();
    const active = activeRef(list);
    const out = [];
    for (let i = 0; i < list.length; i += 1) {
      const page = list[i];
      let title = "";
      try { title = await page.title(); } catch { title = ""; }
      out.push({ ref: i, title: title.slice(0, 120), url: page.url(), active: i === active });
    }
    return { tabs: out, active };
  },

  async close({ ref }) {
    const list = pages();
    const page = list[Number(ref)];
    if (!page) return { closed: false, reason: "no_such_tab" };
    await page.close({ runBeforeUnload: false }); // graceful CDP close, no force
    return { closed: true };
  },

  async screenshot({ ref, quality = 55 } = {}) {
    const list = pages();
    const idx = ref === undefined || ref === null ? activeRef(list) : Number(ref);
    const page = list[idx];
    if (!page) return { error: "no_such_tab" };
    const buf = await page.screenshot({ type: "jpeg", quality: Math.min(quality, 80) });
    let title = "";
    try { title = await page.title(); } catch { /* keep empty */ }
    return { b64: buf.toString("base64"), url: page.url(), title: title.slice(0, 120), ref: idx };
  },

  async open({ url }) {
    const ctx = context();
    if (!ctx) return { error: "no_context" };
    const page = await ctx.newPage();
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 20000 }).catch(() => {});
    return { ref: pages().indexOf(page), url: page.url() };
  },

  async navigate({ ref, url }) {
    const page = pages()[Number(ref)];
    if (!page) return { error: "no_such_tab" };
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 20000 }).catch(() => {});
    return { ref: Number(ref), url: page.url() };
  },
};

const rl = readline.createInterface({ input: process.stdin, terminal: false });
rl.on("line", async (line) => {
  const text = line.trim();
  if (!text) return;
  let req;
  try { req = JSON.parse(text); } catch { return; }
  const { id, op, ...args } = req || {};
  const handler = handlers[op];
  if (!handler || id === undefined) {
    emit({ id, ok: false, error: "bad_op" });
    return;
  }
  try {
    await getBrowser();
    const data = await handler(args);
    if (data && data.error) emit({ id, ok: false, error: data.error });
    else emit({ id, ok: true, data });
  } catch (err) {
    emit({ id, ok: false, error: err && err.message ? String(err.message).slice(0, 200) : "bridge_error" });
  }
});
rl.on("close", () => { process.exit(0); });

function emit(obj) {
  try { process.stdout.write(JSON.stringify(obj) + "\n"); } catch { /* pipe gone */ }
}
process.stderr.write(`shadow-tab-bridge up, cdp=${CDP_URL}\n`);
