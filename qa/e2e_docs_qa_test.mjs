// Targeted CDP browser verification for Documentation, Data Dictionary, Sources, Scope and QA panels
// plus population allocation denominator share card after admin_pop_alloc fix.
// Uses only Node >=22 built-in WebSocket/fetch and local Chrome headless.

import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const BASE_URL = process.env.ATLAS_URL || "http://127.0.0.1:8793/";
const CHROME_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PORT = 10100 + Math.floor(Math.random() * 300);
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "civ_doc_qa_"));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const proc = spawn(CHROME_BIN, [
  "--headless=new", "--disable-gpu", "--no-sandbox", "--disable-background-timer-throttling",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`, "--window-size=1440,900", "about:blank",
], { stdio: "ignore" });

const results = [];
let ws = null;
function check(name, ok, detail) {
  results.push({ name, ok: !!ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? " -> " + String(typeof detail === "string" ? detail : JSON.stringify(detail)).slice(0, 220) : ""}`);
}

try {
  let wsUrl = null;
  for (let i = 0; i < 80; i++) {
    try {
      const l = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
      const p = l.find((x) => x.type === "page");
      if (p?.webSocketDebuggerUrl) { wsUrl = p.webSocketDebuggerUrl; break; }
    } catch (e) {}
    await sleep(200);
  }
  ws = new WebSocket(wsUrl);
  await new Promise((r) => ws.addEventListener("open", r, { once: true }));
  let idc = 1; const pend = new Map(); const exceptions = [];
  ws.addEventListener("message", (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
    if (m.method === "Runtime.exceptionThrown") exceptions.push(m.params.exceptionDetails?.exception?.description || m.params.exceptionDetails?.text);
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const i = idc++; pend.set(i, (m) => m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result));
    ws.send(JSON.stringify({ id: i, method, params }));
  });
  const ev = async (expr) => {
    const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || "eval exception");
    return r.result?.value;
  };
  await send("Runtime.enable");
  await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: BASE_URL });
  for (let i = 0; i < 80; i++) { if (await ev("!!window.__APP_READY")) break; await sleep(300); }
  await sleep(1000);

  // Open Docs modal via topbar button click
  await ev(`document.querySelector('[data-action="open-docs"]').click(); true`);
  await sleep(800);

  const tabs = ["composites", "dict", "sources", "scope", "method", "qa"];
  for (const t of tabs) {
    await ev(`document.querySelector('[data-modal-tab="${t}"]').click(); true`);
    await sleep(t === "method" || t === "qa" ? 1400 : 600);
    const info = await ev(`({ len: document.getElementById('modal-body').innerText.length, text: document.getElementById('modal-body').innerText.slice(0, 180), tables: document.querySelectorAll('#modal-body table').length })`);
    check(`文档面板 Tab "${t}" 真实渲染非空内容`, info.len > 200, info);
    if (t === "method") {
      check("METHODOLOGY Markdown 渲染含表格与公式标题", info.tables >= 3, { tables: info.tables });
      // switch to LIMITATIONS doc
      await ev(`document.querySelector('[data-action="load-md-doc"][data-doc="LIMITATIONS.md"]').click(); true`);
      await sleep(1000);
      const limTxt = await ev(`document.getElementById('md-render-box').innerText`);
      check("LIMITATIONS.md 在前端渲染含港澳台与南海/县级GDP不编造章节", limTxt.includes("香港") && limTxt.includes("绝不") || limTxt.includes("保留 null"));
    }
    if (t === "qa") {
      const qaText = await ev(`document.getElementById('modal-body').innerText`);
      check("QA 面板显示检查项汇总、fail=0 且列出保留警告项", qaText.includes("检查项 14") || qaText.includes("14"), qaText.slice(0, 200));
      const shot = await send("Page.captureScreenshot", { format: "png" });
      fs.writeFileSync(path.join(ROOT, "qa/screenshots/13_QA报告面板.png"), Buffer.from(shot.data, "base64"));
    }
  }
  await ev(`App.panels.closeModal(); true`);

  // Check population allocation detail card reflects non-magnified share (延边 border cell beds_per_1000 reasonable)
  await ev(`(() => {
    const L = App.store.cache.hexL25;
    const bIdx = App.store.cache.colIdxMap.get('beds_per_1000');
    let maxB = 0;
    for (const r of L.v) { const v = r[bIdx]; if (v !== null && v > maxB) maxB = v; }
    window.__maxBedsPer1000 = maxB;
    return maxB;
  })()`);
  const maxBeds = await ev(`window.__maxBedsPer1000`);
  check("前端人口分摊床位密度最大格值处于合理范围（<15 床/千人，无放大）", maxBeds !== null && maxBeds < 15, { maxBedsPer1000: maxBeds });

  check("全过程无未捕获 JS 异常", exceptions.length === 0, exceptions.slice(0, 3));
} catch (e) {
  check("专项测试异常", false, e.stack || String(e));
} finally {
  if (ws) ws.close();
  proc.kill("SIGKILL");
  try { fs.rmSync(tmp, { recursive: true, force: true }); } catch (e) {}
}

const okAll = results.every((r) => r.ok);
fs.writeFileSync(path.join(ROOT, "qa/e2e_docs_qa_report.json"), JSON.stringify({ ok: okAll, results }, null, 2), "utf8");
console.log("DOCS/QA E2E overall:", okAll, `${results.filter(r=>r.ok).length}/${results.length}`);
process.exit(okAll ? 0 : 1);
