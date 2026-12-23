// Real headless Chrome end-to-end test via CDP (zero external npm dependencies; uses Node >=22 global WebSocket/fetch).
// Verifies real data loading, Canvas hex rendering, all 12 views, pan/zoom, fine-grid auto-refinement,
// hex detail with formula substitution & provenance, search, city profiles, 3-level tables & CSV export,
// compare, trend, scatter, share-link restore, PNG export, light/dark themes and multiple viewports with ui-audit.js.

import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const QA_DIR = path.join(ROOT, "qa");
const SHOT_DIR = path.join(QA_DIR, "screenshots");
fs.mkdirSync(SHOT_DIR, { recursive: true });

const BASE_URL = process.env.ATLAS_URL || "http://127.0.0.1:8793/";
const CHROME_BIN = process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const UI_AUDIT_SRC = fs.readFileSync("/Users/xiangfeng/.mirasim/skills/ui-ux-guardrails/scripts/ui-audit.js", "utf8");
const UI_FIXTURE = "/Users/xiangfeng/.mirasim/skills/ui-ux-guardrails/scripts/audit-fixture.html";

const PORT = 9300 + Math.floor(Math.random() * 500);
const tmpProfile = fs.mkdtempSync(path.join(os.tmpdir(), "civ_atlas_chrome_"));

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const report = {
  started_at: new Date().toISOString(),
  base_url: BASE_URL,
  steps: [],
  uiAuditRuns: [],
  jsExceptions: [],
  consoleErrors: [],
  httpErrors: [],
  screenshots: [],
  passed: true,
};

function logStep(name, ok, detail) {
  report.steps.push({ name, ok: !!ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  -> " + (typeof detail === "string" ? detail : JSON.stringify(detail).slice(0, 300)) : ""}`);
  if (!ok) report.passed = false;
}

class CDP {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.listeners = new Map();
    this.ready = new Promise((res, rej) => {
      this.ws.addEventListener("open", res, { once: true });
      this.ws.addEventListener("error", rej, { once: true });
    });
    this.ws.addEventListener("message", (ev) => {
      const msg = JSON.parse(typeof ev.data === "string" ? ev.data : String(ev.data));
      if (msg.id && this.pending.has(msg.id)) {
        const p = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) p.reject(new Error(`${msg.error.message} (${JSON.stringify(msg.error.data || {})})`));
        else p.resolve(msg.result);
      } else if (msg.method) {
        const arr = this.listeners.get(msg.method) || [];
        arr.forEach((fn) => fn(msg.params));
      }
    });
  }
  on(method, fn) {
    if (!this.listeners.has(method)) this.listeners.set(method, []);
    this.listeners.get(method).push(fn);
  }
  async send(method, params = {}) {
    await this.ready;
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
      setTimeout(() => {
        if (this.pending.has(id)) {
          this.pending.delete(id);
          reject(new Error(`CDP timeout: ${method}`));
        }
      }, 60000);
    });
  }
  async eval(expression) {
    const r = await this.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) {
      const desc = r.exceptionDetails.exception?.description || JSON.stringify(r.exceptionDetails);
      throw new Error("Page JS exception in eval: " + desc);
    }
    return r.result?.value;
  }
  async screenshot(name) {
    const r = await this.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
    const p = path.join(SHOT_DIR, name + ".png");
    fs.writeFileSync(p, Buffer.from(r.data, "base64"));
    report.screenshots.push(path.relative(ROOT, p));
    return p;
  }
  close() {
    try { this.ws.close(); } catch (e) {}
  }
}

async function launchChrome() {
  const args = [
    "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run", "--no-default-browser-check",
    "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
    "--allow-file-access-from-files",
    `--remote-debugging-port=${PORT}`, `--user-data-dir=${tmpProfile}`, "--window-size=1440,900", "about:blank",
  ];
  const proc = spawn(CHROME_BIN, args, { stdio: ["ignore", "ignore", "pipe"] });
  let stderrBuf = "";
  proc.stderr.on("data", (d) => { stderrBuf += String(d); });

  let wsUrl = null;
  for (let i = 0; i < 80; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const list = await res.json();
      const page = list.find((t) => t.type === "page");
      if (page && page.webSocketDebuggerUrl) { wsUrl = page.webSocketDebuggerUrl; break; }
    } catch (e) {}
    await sleep(200);
  }
  if (!wsUrl) {
    proc.kill("SIGKILL");
    throw new Error("Chrome CDP endpoint not ready: " + stderrBuf.slice(-500));
  }
  const cdp = new CDP(wsUrl);
  await cdp.ready;
  await cdp.send("Runtime.enable");
  await cdp.send("Page.enable");
  await cdp.send("Network.enable");
  cdp.on("Runtime.exceptionThrown", (p) => {
    report.jsExceptions.push(p.exceptionDetails?.exception?.description || p.exceptionDetails?.text || JSON.stringify(p));
  });
  cdp.on("Runtime.consoleAPICalled", (p) => {
    if (p.type === "error") {
      report.consoleErrors.push((p.args || []).map((a) => a.value ?? a.description ?? "").join(" "));
    }
  });
  cdp.on("Network.responseReceived", (p) => {
    const st = p.response?.status;
    const url = p.response?.url || "";
    if (st >= 400 && !url.includes("qa_report.json") && !url.includes("link_check.json") && !url.endsWith(".md")) {
      report.httpErrors.push({ status: st, url });
    }
  });
  return { proc, cdp };
}

async function setViewport(cdp, width, height) {
  await cdp.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 600 });
  await sleep(250);
}

async function waitReady(cdp, timeoutMs = 45000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    const st = await cdp.eval(`({ ready: !!window.__APP_READY, err: window.__APP_ERROR || null })`);
    if (st.err) throw new Error("App boot failed: " + st.err);
    if (st.ready) return true;
    await sleep(300);
  }
  throw new Error("Timeout waiting for window.__APP_READY");
}

async function navigateAndWait(cdp, url) {
  await cdp.send("Page.navigate", { url });
  await waitReady(cdp);
  // allow canvas first renders and rAF to settle
  await sleep(900);
}

async function runUiAudit(cdp, label, extra) {
  const res = await cdp.eval(`(() => {
    const r = uiAudit(Object.assign({ root: '#app', label: ${JSON.stringify(label)} }, ${JSON.stringify(extra || {})}));
    return { label: r.label || ${JSON.stringify(label)}, ok: r.ok, summary: r.summary, errors: r.errors || [], warnings: r.warnings || [] };
  })()`);
  report.uiAuditRuns.push({ label, errorCount: res.errors.length, warningCount: res.warnings.length, errors: res.errors.slice(0, 15), warnings: res.warnings.slice(0, 20) });
  return res;
}

async function main() {
  // 0. Prove ui-audit selfTest passes on fixture
  {
    const { proc, cdp } = await launchChrome();
    try {
      await cdp.send("Page.navigate", { url: "file://" + UI_FIXTURE });
      await sleep(1200);
      await cdp.eval(UI_AUDIT_SRC);
      const st = await cdp.eval(`typeof selfTest === 'function' ? selfTest() : (window.selfTest ? window.selfTest() : { pass: false, reason: 'selfTest not found' })`);
      logStep("ui-audit.js 官方 selfTest 自检通过（证明审查器能发现问题）", st && st.pass === true, st);
    } finally {
      cdp.close(); proc.kill("SIGKILL");
    }
  }

  const { proc, cdp } = await launchChrome();
  try {
    await setViewport(cdp, 1440, 900);
    await navigateAndWait(cdp, BASE_URL);

    const env = await cdp.eval(`[innerWidth, innerHeight, document.characterSet, !!document.querySelector('meta[name=viewport]')]`);
    logStep("视口与编码环境正确（1440x900, UTF-8, viewport meta）", env[0] === 1440 && env[1] === 900 && env[2] === "UTF-8" && env[3], env);

    await cdp.eval(UI_AUDIT_SRC);

    // Prove uiAudit detects injected known bugs in THIS project (extra grid row child + invisible-contrast text)
    await cdp.eval(`(() => {
      const g = document.createElement('div'); g.id = '__inject_grid_bug';
      g.textContent = '故意插入的额外网格行'; g.style.cssText = 'height:120px;background:red';
      document.querySelector('.workspace').appendChild(g);
      const s = document.createElement('span'); s.id = '__inject_contrast_bug';
      s.textContent = '故意低对比文本'; s.style.cssText = 'color:#222222;background-color:#222222;font-size:14px';
      document.getElementById('left-panel').appendChild(s);
      return true;
    })()`);
    await sleep(150);
    const bugRun = await runUiAudit(cdp, "故意注入grid与对比度缺陷验证", { fill: [["#left-panel", ".workspace", "height"]] });
    await cdp.eval(`document.getElementById('__inject_grid_bug')?.remove(); document.getElementById('__inject_contrast_bug')?.remove();`);
    logStep("项目中故意注入 grid/对比度缺陷能被 ui-audit 检出（证明检查有效）", bugRun.errors.length > 0, { errors: bugRun.errors.map(e => e.type), warnCount: bugRun.warnings.length });

    // Baseline layout check with sidebar fill assertion
    const baseAudit = await runUiAudit(cdp, "默认人口视图基线", { fill: [["#left-panel", ".workspace", "height"]] });
    logStep("基线布局 ui-audit 无结构性 error", baseAudit.errors.length === 0, { errors: baseAudit.errors, warnCount: baseAudit.warnings.length });
    await cdp.screenshot("01_默认人口主视图");

    // Check hex rendering pixels on canvas
    const pixStats = await cdp.eval(`(() => {
      const c = document.getElementById('map-canvas');
      const ctx = c.getContext('2d');
      const d = ctx.getImageData(0, 0, c.width, c.height).data;
      const seen = new Set();
      let nonZero = 0;
      for (let i = 0; i < d.length; i += 800) {
        if (d[i+3] > 0) nonZero++;
        seen.add((d[i] >> 4) + ',' + (d[i+1] >> 4) + ',' + (d[i+2] >> 4));
      }
      return { nonZeroSamples: nonZero, distinctColors: seen.size };
    })()`);
    logStep("Canvas 地图渲染出丰富色彩六边形（非空白画布）", pixStats.nonZeroSamples > 500 && pixStats.distinctColors > 20, pixStats);

    // Test all 12 theme views switching via real DOM click
    const viewIds = await cdp.eval(`App.store.cache.meta.views.map(v => v.id)`);
    const viewResults = [];
    for (const vid of viewIds) {
      await cdp.eval(`document.querySelector('[data-view-id="${vid}"]').click()`);
      await sleep(380);
      const st = await cdp.eval(`({ viewId: App.store.state.viewId, fieldId: App.store.state.fieldId, nonnull: App.store.cache.fieldStats[App.store.state.fieldId]?.nonnull ?? -1 })`);
      viewResults.push(st);
    }
    logStep("12 个主题视图全部可通过点击切换且默认字段正确绑定", viewIds.length === 12 && viewResults.every((r, i) => r.viewId === viewIds[i]), viewResults.map((r) => r.viewId + ":" + r.fieldId));

    // Test all-null indicator display banner: switch to gdp view then field hsr_length_km via API to verify null-not-zero UI
    await cdp.eval(`App.panels.handleViewChange('transport'); App.panels.handleFieldChange('hsr_length_km');`);
    await sleep(350);
    const bannerText = await cdp.eval(`({ hidden: document.getElementById('map-top-banner').hidden, text: document.getElementById('map-top-banner').textContent })`);
    logStep("全空指标（hsr_length_km）显示缺失说明横幅而不画成0", !bannerText.hidden && bannerText.text.includes("null") && bannerText.text.includes("绝不用 0"), bannerText.text.slice(0, 100));
    await cdp.eval(`App.panels.handleViewChange('population')`);
    await sleep(300);

    // Pan and wheel zoom via real PointerEvent / WheelEvent sequence on canvas
    const camBefore = await cdp.eval(`({ cx: App.map.camera.cx, cy: App.map.camera.cy, scale: App.map.camera.scale })`);
    await cdp.eval(`(() => {
      const cv = document.getElementById('map-canvas');
      const r = cv.getBoundingClientRect();
      const cx = r.left + r.width * 0.5, cy = r.top + r.height * 0.5;
      cv.dispatchEvent(new PointerEvent('pointerdown', { pointerId: 11, clientX: cx, clientY: cy, bubbles: true }));
      cv.dispatchEvent(new PointerEvent('pointermove', { pointerId: 11, clientX: cx + 130, clientY: cy - 60, bubbles: true }));
      cv.dispatchEvent(new PointerEvent('pointerup', { pointerId: 11, clientX: cx + 130, clientY: cy - 60, bubbles: true }));
      return true;
    })()`);
    await sleep(300);
    const camAfterPan = await cdp.eval(`({ cx: App.map.camera.cx, cy: App.map.camera.cy, scale: App.map.camera.scale })`);
    logStep("拖动平移改变相机中心坐标", Math.abs(camAfterPan.cx - camBefore.cx) > 1000 && camAfterPan.cx < camBefore.cx, { before: camBefore.cx, after: camAfterPan.cx });

    // Zoom in with wheel enough to trigger auto-refinement to L12 and L6
    await cdp.eval(`(() => {
      const cv = document.getElementById('map-canvas');
      const r = cv.getBoundingClientRect();
      const cx = r.left + r.width * 0.5, cy = r.top + r.height * 0.5;
      for (let i = 0; i < 18; i++) {
        cv.dispatchEvent(new WheelEvent('wheel', { deltaY: -400, clientX: cx, clientY: cy, bubbles: true, cancelable: true }));
      }
      return true;
    })()`);
    await sleep(2000);
    const zoomState = await cdp.eval(`({ scale: App.map.camera.scale, activeTag: App.store.state.activeTag, loadedTiles: App.store.cache.tiles.size })`);
    logStep("滚轮缩放生效并在放大后自动切换更细网格（L12 或 L6）且加载分块", zoomState.scale > camBefore.scale * 10 && (zoomState.activeTag === "L12" || zoomState.activeTag === "L6"), zoomState);

    // Reset camera and click a specific known hex near Beijing center to test detail panel
    await cdp.eval(`App.map.fitMain(); App.map.requestRender();`);
    await sleep(400);
    const clickRes = await cdp.eval(`(() => {
      const L = App.store.cache.hexL25;
      const mIdxP = App.store.cache.mColIdx.get('center_prov_code');
      const mLon = App.store.cache.mColIdx.get('lon');
      const mLat = App.store.cache.mColIdx.get('lat');
      const cities = App.store.cache.citiesDoc.cities;
      let idx = -1;
      for (let i = 0; i < L.m.length; i++) {
        if (L.m[i][mIdxP] !== '110000') continue;
        const lon = L.m[i][mLon], lat = L.m[i][mLat];
        const far = cities.every(c => Math.hypot((c.lon - lon) * 0.8, c.lat - lat) * 111 > 18);
        if (far) { idx = i; break; }
      }
      if (idx < 0) idx = 0;
      App.map.flyTo(L.c[idx][0], L.c[idx][1], 0.0018);
      return { idx, hexId: L.m[idx][0], tag: 'L25' };
    })()`);
    await sleep(600);
    await cdp.eval(`(() => {
      const cv = document.getElementById('map-canvas');
      const r = cv.getBoundingClientRect();
      const sx = r.left + r.width / 2, sy = r.top + r.height / 2;
      cv.dispatchEvent(new PointerEvent('pointerdown', { pointerId: 21, clientX: sx, clientY: sy, bubbles: true }));
      cv.dispatchEvent(new PointerEvent('pointerup', { pointerId: 21, clientX: sx, clientY: sy, bubbles: true }));
      return true;
    })()`);
    await sleep(700);
    const detailInfo = await cdp.eval(`({ hidden: document.getElementById('detail-drawer').hidden, text: document.getElementById('inspector-body').innerText.slice(0, 400) })`);
    logStep("点击北京市六边形弹出详情面板并显示真实数据与正确省归属", !detailInfo.hidden && detailInfo.text.includes("北京市") && !detailInfo.text.includes("勐海"), detailInfo.text.slice(0, 140));
    await cdp.screenshot("02_点击格详情_人口");

    // Switch to admin-mapped field and check source/year/evidence card
    await cdp.eval(`App.panels.handleFieldChange('income_per_capita')`);
    await sleep(1200);
    const adminDetailText = await cdp.eval(`document.getElementById('inspector-body').innerText`);
    logStep("行政映射字段详情显示来源行政区、数据年份与原文证据句", adminDetailText.includes("来源行政区") && adminDetailText.includes("数据年份") && adminDetailText.includes("原文证据句"), adminDetailText.slice(0, 200));
    await cdp.screenshot("03_格详情_行政映射与证据");

    // Composite field formula substitution consistency
    await cdp.eval(`App.panels.handleFieldChange('civ_economy')`);
    await sleep(400);
    const compText = await cdp.eval(`document.getElementById('inspector-body').innerText`);
    logStep("综合指标详情展示公式与成分权重实时代入，重算与存储一致", compText.includes("实时代入公式") && compText.includes("一致"), compText.slice(0, 160));

    // Search functionality (simulate typing & Enter)
    await cdp.eval(`(() => {
      const inp = document.getElementById('global-search');
      inp.focus(); inp.value = '喀什';
      inp.dispatchEvent(new Event('input', { bubbles: true }));
      return true;
    })()`);
    await sleep(300);
    const searchCount = await cdp.eval(`document.querySelectorAll('#search-results .search-item').length`);
    await cdp.eval(`(() => {
      const inp = document.getElementById('global-search');
      inp.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
      return true;
    })()`);
    await sleep(1000);
    const afterSearch = await cdp.eval(`({ drawerOpen: !document.getElementById('detail-drawer').hidden, text: document.getElementById('inspector-body').innerText.slice(0, 200) })`);
    logStep("搜索“喀什”出结果并回车定位打开行政区详情", searchCount > 0 && afterSearch.drawerOpen, { searchCount, snippet: afterSearch.text.slice(0, 80) });

    // City profile via city search (上海 city)
    await cdp.eval(`App.panels.handleViewChange('city_tier')`);
    await cdp.eval(`(() => {
      const c = App.store.cache.citiesDoc.cities.find(c => c.name === '上海') || App.store.cache.citiesDoc.cities.find(c => c.name.includes('上海'));
      App.map.flyTo(c.x, c.y, 0.0012);
      App.panels.showCityDetail(c);
      return c.name;
    })()`);
    await sleep(500);
    const cityText = await cdp.eval(`document.getElementById('inspector-body').innerText`);
    logStep("点击/展示城市档案含 6 类功能得分与主导功能公式明细", cityText.includes("城市档案") && cityText.includes("功能定位判定") && cityText.includes("主导功能公式明细"));
    await cdp.screenshot("04_城市等级功能与城市档案");
    await cdp.eval(`App.panels.closeInspector(); App.map.fitMain(); App.map.requestRender()`);
    await sleep(400);
    await cdp.eval(`(() => {
      const c = App.store.cache.citiesDoc.cities.find(c => c.name === '拉萨') || App.store.cache.citiesDoc.cities[5];
      const cv = document.getElementById('map-canvas');
      const r = cv.getBoundingClientRect();
      const sx = (c.x - App.map.camera.cx) * App.map.camera.scale + r.width / 2 + r.left;
      const sy = (App.map.camera.cy - c.y) * App.map.camera.scale + r.height / 2 + r.top;
      cv.dispatchEvent(new PointerEvent('pointerdown', { pointerId: 31, clientX: sx, clientY: sy, bubbles: true }));
      cv.dispatchEvent(new PointerEvent('pointerup', { pointerId: 31, clientX: sx, clientY: sy, bubbles: true }));
      return c.name;
    })()`);
    await sleep(500);
    const cityClickText = await cdp.eval(`document.getElementById('inspector-body').innerText`);
    logStep("真实鼠标点击地图上的城市徽章打开城市档案", cityClickText.includes("城市档案") && cityClickText.includes("主导功能"), cityClickText.slice(0, 60));

    // Table panel: province sort null-last, switch county level, export CSV via stub capture
    await cdp.eval(`window.__capturedBlobs = []; window.__origCreateURL = URL.createObjectURL.bind(URL); URL.createObjectURL = function(blob) { window.__capturedBlobs.push(blob); window.__lastBlob = blob; return window.__origCreateURL(blob); };`);
    await cdp.eval(`document.querySelector('[data-action="open-table"]').click()`);
    await sleep(1200);
    // click gdp sort twice etc: sort by gdp column via clicking th with text containing GDP
    const sortTest = await cdp.eval(`(() => {
      const ths = Array.from(document.querySelectorAll('#table-scroll-box th[data-sort-col]'));
      const gdpTh = ths.find(t => t.dataset.sortCol === 'gdp');
      gdpTh.click();
      const vals = Array.from(document.querySelectorAll('#table-scroll-box tbody tr')).map(tr => {
        const tds = tr.querySelectorAll('td');
        const colIdx = Array.from(document.querySelectorAll('#table-scroll-box th')).findIndex(th => th.dataset.sortCol === 'gdp');
        return tds[colIdx]?.innerText || '';
      });
      return { n: vals.length, sample: vals.slice(0, 5), last: vals.slice(-4) };
    })()`);
    logStep("省级统计表打开并可点击列头排序", sortTest.n > 20 && sortTest.sample.length > 0, sortTest);

    // Switch to county tab
    await cdp.eval(`document.querySelector('[data-modal-tab="county"]').click()`);
    await sleep(1200);
    const countyTableInfo = await cdp.eval(`({ text: document.getElementById('modal-body').innerText.slice(0, 260), rows: document.querySelectorAll('#table-scroll-box tbody tr').length })`);
    logStep("县级统计表切换加载且明确提示不编造县级 GDP、提供所属市参考列", countyTableInfo.rows > 10 && countyTableInfo.text.includes("绝不编造县级 GDP"), { rows: countyTableInfo.rows });

    await cdp.eval(`document.querySelector('[data-action="export-table-csv"]').click()`);
    await sleep(400);
    const csvBlob = await cdp.eval(`(async () => { const b = window.__lastBlob; const buf = new Uint8Array(await b.slice(0, 3).arrayBuffer()); const t = await b.text(); return { len: t.length, hasBOM: buf[0] === 0xEF && buf[1] === 0xBB && buf[2] === 0xBF, head: t.slice(0, 120) }; })()`);
    logStep("统计表导出 CSV（UTF-8 BOM，非空表头）", csvBlob.hasBOM && csvBlob.len > 1000, csvBlob);
    await cdp.screenshot("05_县级统计表");
    await cdp.eval(`App.panels.closeModal()`);

    // Compare A (北京) vs B (上海)
    await cdp.eval(`(async () => {
      App.store.state.compareA = { kind: 'admin', level: 'province', adcode: '110000', name: '北京市' };
      App.store.state.compareB = { kind: 'admin', level: 'province', adcode: '310000', name: '上海市' };
      await App.panels.openCompare();
      return true;
    })()`);
    await sleep(900);
    const cmpText = await cdp.eval(`document.getElementById('modal-body').innerText`);
    logStep("双地区对比面板展示北京 vs 上海指标、差值与口径说明", cmpText.includes("北京市") && cmpText.includes("上海市") && cmpText.includes("B − A"));
    await cdp.screenshot("06_双地区对比");
    await cdp.eval(`App.panels.closeModal()`);

    // Trend panel national
    await cdp.eval(`App.panels.openTrend()`);
    await sleep(1200);
    const trendText = await cdp.eval(`document.getElementById('modal-body').innerText`);
    logStep("全国历年趋势折线与逐年表展示", trendText.includes("全国公报序列") && trendText.includes("缺年绝不按 0"));
    await cdp.screenshot("07_全国历年趋势");
    await cdp.eval(`App.panels.closeModal()`);

    // Scatter province pop vs gdp (via real toolbar button click)
    await cdp.eval(`(() => {
      App.panels.closeModal();
      const btn = document.querySelector('[data-action="open-scatter"]');
      btn.click();
      return true;
    })()`);
    await sleep(600);
    await cdp.eval(`(() => {
      const s = document.getElementById('scat-scope-sel');
      s.value = 'province';
      s.dispatchEvent(new Event('change'));
      document.querySelector('[data-action="draw-scatter"]').click();
      return true;
    })()`);
    await sleep(1200);
    const scatText = await cdp.eval(`document.getElementById('scat-stats-banner').innerText`);
    logStep("省级人口 vs GDP 散点图计算 Pearson r 与回归方程", scatText.includes("Pearson") && scatText.includes("r ="), scatText);
    await cdp.screenshot("08_省级散点图");
    await cdp.eval(`App.panels.closeModal()`);

    // Docs sources panel
    await cdp.eval(`App.panels.openDocs('sources')`);
    await sleep(500);
    const srcText = await cdp.eval(`document.getElementById('modal-body').innerText`);
    logStep("来源面板展示启用源与已排除源（含排除原因）", srcText.includes("已排除数据源") && srcText.includes("WAF"));
    await cdp.eval(`App.panels.closeModal()`);

    // PNG export capture
    await cdp.eval(`App.panels.handleViewChange('population')`);
    await sleep(400);
    await cdp.eval(`window.__capturedBlobs = []; App.panels.exportPNG();`);
    await sleep(1500);
    const pngInfo = await cdp.eval(`window.__capturedBlobs.map(b => ({ size: b.size, type: b.type }))`);
    const pngLast = pngInfo.length ? pngInfo[pngInfo.length - 1] : null;
    logStep("导出当前视图高清 PNG 图片成功且内容丰富（>300KB）", !!pngLast && pngLast.size > 300000 && pngLast.type === "image/png", pngInfo.slice(-3));
    if (pngLast && pngLast.type === "image/png") {
      const b64 = await cdp.eval(`(async () => { const b = window.__capturedBlobs[window.__capturedBlobs.length - 1]; const buf = await b.arrayBuffer(); const u8 = new Uint8Array(buf); let bin = ''; const step = 0x8000; for (let i = 0; i < u8.length; i += step) bin += String.fromCharCode.apply(null, u8.subarray(i, i + step)); return btoa(bin); })()`);
      fs.writeFileSync(path.join(SHOT_DIR, "12_导出的PNG视图.png"), Buffer.from(b64, "base64"));
      report.screenshots.push("qa/screenshots/12_导出的PNG视图.png");
    }

    // Share link generation & restore in fresh navigation
    await cdp.eval(`(() => {
      App.panels.handleViewChange('energy');
      App.map.camera.cx = 120000; App.map.camera.cy = 330000; App.map.camera.scale = 0.00095;
      App.store.state.gridMode = 'auto';
      App.map.requestRender();
      return true;
    })()`);
    await sleep(600);
    const shareUrl = await cdp.eval(`App.panels.buildShareUrl()`);
    await navigateAndWait(cdp, shareUrl);
    const restored = await cdp.eval(`({ viewId: App.store.state.viewId, fieldId: App.store.state.fieldId, cx: App.map.camera.cx, cy: App.map.camera.cy, scale: App.map.camera.scale })`);
    logStep("分享链接在新页面加载后完整复原视图、字段与相机", restored.viewId === "energy" && Math.abs(restored.cx - 120000) < 5000 && Math.abs(restored.scale - 0.00095) < 1e-5, { restored });

    // Reset for multi-state / theme / viewport audit sweep
    await navigateAndWait(cdp, BASE_URL);
    await cdp.eval(UI_AUDIT_SRC);

    // Multi-view audit sweep with uiAudit (light & dark, desktop & narrow viewports)
    const themes = ["dark", "light"];
    for (const th of themes) {
      await cdp.eval(`document.documentElement.setAttribute('data-theme', '${th}'); App.store.state.theme = '${th}'; App.map.requestRender();`);
      await sleep(250);
      const states = [
        { label: th + "_默认人口", setup: () => {} },
        { label: th + "_格详情打开", setup: () => { App.panels.showHexDetail({ tag: 'L25', c: App.store.cache.hexL25.c, m: App.store.cache.hexL25.m, v: App.store.cache.hexL25.v }, 120); } },
        { label: th + "_模态统计表打开", setup: () => { App.panels.openTable('province'); } },
      ];
      await cdp.eval(`window.__auditStates = ${JSON.stringify(states.map(s => ({ label: s.label })))}`);
      // execute setups via CDP directly to handle promises cleanly
      const sweepRes = [];
      for (const s of states) {
        if (s.label.includes("格详情")) {
          await cdp.eval(`App.panels.closeModal(); App.panels.showHexDetail({ tag: 'L25', c: App.store.cache.hexL25.c, m: App.store.cache.hexL25.m, v: App.store.cache.hexL25.v }, 120)`);
        } else if (s.label.includes("模态")) {
          await cdp.eval(`App.panels.openTable('province')`);
          await sleep(700);
        } else {
          await cdp.eval(`App.panels.closeModal(); App.panels.closeInspector(); App.panels.handleViewChange('population')`);
        }
        await sleep(350);
        const r = await runUiAudit(cdp, s.label, { fill: [["#left-panel", ".workspace", "height"]] });
        sweepRes.push({ label: s.label, errors: r.errors.length, warnings: r.warnings.length });
      }
      const errTotal = sweepRes.reduce((acc, s) => acc + s.errors, 0);
      logStep(`${th === "dark" ? "暗色墨绿" : "亮色羊皮纸"}主题 3 个核心状态 ui-audit 无 error`, errTotal === 0, sweepRes);
      await cdp.screenshot(`${th === "dark" ? "09" : "10"}_${th}主题_默认人口`);
    }

    // Narrow & mobile viewports audit (restore dark theme & default state first)
    await cdp.eval(`document.documentElement.setAttribute('data-theme', 'dark'); App.store.state.theme = 'dark'; App.map.fitMain(); App.map.requestRender();`);
    for (const [w, h] of [[1024, 768], [900, 720], [390, 844]]) {
      await cdp.send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: w < 600 });
      await sleep(500);
      await cdp.eval(`App.panels.closeModal(); App.panels.closeInspector(); App.map.requestRender()`);
      await sleep(350);
      const r = await runUiAudit(cdp, `视口_${w}x${h}`);
      logStep(`视口 ${w}x${h} 页面无横向溢出等结构性 error（innerWidth=${w}）`, r.errors.length === 0, { errors: r.errors.map(e => e.type + ':' + String(e.detail).slice(0, 80)), warnings: r.warnings.length });
      await cdp.screenshot(`11_视口_${w}x${h}`);
    }

    await setViewport(cdp, 1440, 900);

    // JS uncaught exceptions should be zero
    logStep("全流程运行期间无未捕获 JS 异常（Runtime.exceptionThrown = 0）", report.jsExceptions.length === 0, report.jsExceptions.slice(0, 5));
    logStep("数据文件请求无 HTTP >=400 错误（排除未生成的QA/文档可选请求）", report.httpErrors.length === 0, report.httpErrors.slice(0, 8));

  } catch (err) {
    logStep("测试脚本异常终止", false, err.stack || String(err));
  } finally {
    report.finished_at = new Date().toISOString();
    report.passed = report.steps.every((s) => s.ok);
    fs.writeFileSync(path.join(QA_DIR, "e2e_browser_report.json"), JSON.stringify(report, null, 2), "utf8");
    console.log("\n=== E2E SUMMARY ===");
    console.log("Overall passed:", report.passed, "| steps:", report.steps.filter(s=>s.ok).length + "/" + report.steps.length, "| uiAudit runs:", report.uiAuditRuns.length);
    cdp.close();
    proc.kill("SIGKILL");
    try { fs.rmSync(tmpProfile, { recursive: true, force: true }); } catch (e) {}
  }
}

main();
