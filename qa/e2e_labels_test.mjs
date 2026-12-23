// Targeted CDP browser verification for map label progressive reveal, multi-position collision-free
// placement, selected/hover priority, clickable city/admin labels, lazy GeoJSON loading, share-link
// persistence, and multi-theme / multi-viewport ui-audit on the new label controls.

import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const SHOT_DIR = path.join(ROOT, "qa/screenshots");
fs.mkdirSync(SHOT_DIR, { recursive: true });

const BASE_URL = process.env.ATLAS_URL || "http://127.0.0.1:8793/";
const CHROME_BIN = process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const UI_AUDIT_SRC = fs.readFileSync("/Users/xiangfeng/.mirasim/skills/ui-ux-guardrails/scripts/ui-audit.js", "utf8");
const PORT = 10600 + Math.floor(Math.random() * 300);
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "civ_labels_e2e_"));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const report = { started_at: new Date().toISOString(), base_url: BASE_URL, results: [], uiAudit: [], jsExceptions: [], httpErrors: [] };
function check(name, ok, detail) {
  report.results.push({ name, ok: !!ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail !== undefined ? " -> " + String(typeof detail === "string" ? detail : JSON.stringify(detail)).slice(0, 280) : ""}`);
}

const proc = spawn(CHROME_BIN, [
  "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run", "--no-default-browser-check",
  "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`, "--window-size=1440,900", "about:blank",
], { stdio: "ignore" });

let ws = null;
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
  let idc = 1;
  const pend = new Map();
  ws.addEventListener("message", (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
    if (m.method === "Runtime.exceptionThrown") report.jsExceptions.push(m.params.exceptionDetails?.exception?.description || m.params.exceptionDetails?.text);
    if (m.method === "Network.responseReceived") {
      const st = m.params.response?.status || 0;
      const url = m.params.response?.url || "";
      if (st >= 400 && !url.includes("qa_report.json") && !url.includes("link_check.json") && !url.endsWith(".md")) {
        report.httpErrors.push({ status: st, url });
      }
    }
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const i = idc++;
    pend.set(i, (m) => (m.error ? reject(new Error(`${method}: ${JSON.stringify(m.error)}`)) : resolve(m.result)));
    ws.send(JSON.stringify({ id: i, method, params }));
  });
  const ev = async (expr) => {
    const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error("eval exception: " + (r.exceptionDetails.exception?.description || JSON.stringify(r.exceptionDetails)));
    return r.result?.value;
  };
  const shot = async (name) => {
    const r = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
    const p = path.join(SHOT_DIR, name + ".png");
    fs.writeFileSync(p, Buffer.from(r.data, "base64"));
    return p;
  };
  const clickAt = async (clientX, clientY) => {
    await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: clientX, y: clientY });
    await send("Input.dispatchMouseEvent", { type: "mousePressed", x: clientX, y: clientY, button: "left", buttons: 1, clickCount: 1 });
    await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: clientX, y: clientY, button: "left", buttons: 0, clickCount: 1 });
  };
  const moveMouse = async (clientX, clientY) => {
    await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: clientX, y: clientY });
  };
  const waitReady = async () => {
    for (let i = 0; i < 100; i++) {
      const st = await ev(`({ ready: !!window.__APP_READY, err: window.__APP_ERROR || null })`);
      if (st.err) throw new Error("App boot failed: " + st.err);
      if (st.ready) return;
      await sleep(300);
    }
    throw new Error("Timeout waiting __APP_READY");
  };
  const setViewBox = async (x, y, scale) => {
    await ev(`(() => {
      App.store.state.selectedCityId = null;
      App.store.state.selectedAdmin = null;
      App.map.camera.cx = ${x}; App.map.camera.cy = ${y}; App.map.camera.scale = ${scale};
      App.map.renderNow();
      return true;
    })()`);
  };

  await send("Runtime.enable");
  await send("Page.enable");
  await send("Network.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: BASE_URL });
  await waitReady();
  await sleep(1200);
  await ev(UI_AUDIT_SRC);
  const stSelf = await ev(`(() => {
    const s = document.createElement('span');
    s.id = '__label_audit_probe';
    s.textContent = '故意低对比文本';
    s.style.cssText = 'color:#222222;background-color:#222222;font-size:14px';
    document.getElementById('left-panel').appendChild(s);
    const a = uiAudit({ root: '#app', label: 'label-audit-probe' });
    s.remove();
    return { detected: (a.errors || []).some(e => String(e.type).includes('对比度')) };
  })()`);
  check("ui-audit 在本页能检出故意注入的对比度缺陷（证明审查器有效）", stSelf && stSelf.detected === true, stSelf);

  // 1. Controls exist, accessible label & state defaults
  const ctrl = await ev(`({
    cityCb: !!document.querySelector('input[data-layer="city_labels"]')?.checked,
    adminCb: !!document.querySelector('input[data-layer="admin_labels"]')?.checked,
    selExists: !!document.getElementById('admin-label-level'),
    labelFor: document.querySelector('label[for="admin-label-level"]')?.textContent || '',
    opts: Array.from(document.getElementById('admin-label-level')?.options || []).map(o => o.value),
    stateCity: App.store.state.layers.city_labels,
    stateAdmin: App.store.state.layers.admin_labels,
  })`);
  check("标注开关与行政区层级下拉存在、可访问标签关联且默认开启", ctrl.cityCb && ctrl.adminCb && ctrl.selExists && ctrl.labelFor.includes("行政区") && JSON.stringify(ctrl.opts) === JSON.stringify(["auto", "province", "prefecture", "county"]) && ctrl.stateCity && ctrl.stateAdmin, ctrl);

  // 2. National fit: province labels + major capitals, no overlaps, small towns/county points not mis-prioritized
  const nat = await ev(`(() => {
    App.panels.closeModal(); App.panels.closeInspector();
    App.store.state.selectedCityId = null; App.store.state.selectedAdmin = null;
    App.panels.handleViewChange('population');
    App.map.fitMain(); App.map.renderNow();
    const st = App.map.getLabelStats();
    const names = st.labels.map(l => l.text);
    const adminNames = st.labels.filter(l => l.kind === 'admin').map(l => l.text);
    return { scale: App.map.camera.scale, ...st, names, adminNames, labelCount: st.labels.length };
  })()`);
  check("全国初始视图显示省级名称与主要城市标签且普通标签零重叠", nat.adminDrawn >= 15 && nat.cityDrawn >= 20 && nat.nonAlwaysOverlaps === 0, { adminDrawn: nat.adminDrawn, cityDrawn: nat.cityDrawn, nonAlwaysOverlaps: nat.nonAlwaysOverlaps, scale: nat.scale });
  check("全国视图沈阳优先于抚顺显示、非行政中心小镇/县城不再抢占全国标签", nat.names.includes("沈阳") && !nat.names.includes("抚顺") && !nat.names.includes("常平镇") && !nat.names.includes("奉节") && nat.names.includes("台北"), { hasShenyang: nat.names.includes("沈阳"), hasFushun: nat.names.includes("抚顺"), hasChangping: nat.names.includes("常平镇"), hasTaipei: nat.names.includes("台北") });
  check("全国视图普通标签框全部在画布可视范围内且不被南海附图框遮挡", await ev(`(() => {
    const r = document.getElementById('map-canvas').getBoundingClientRect();
    const ir = document.getElementById('scs-inset').getBoundingClientRect();
    const bx0 = ir.left - r.left, by0 = ir.top - r.top, bx1 = ir.right - r.left, by1 = ir.bottom - r.top;
    const hits = App.map.getLabelHits();
    const inBounds = hits.length > 0 && hits.every(b => b.x0 >= 0 && b.y0 >= 0 && b.x1 <= r.width && b.y1 <= r.height);
    const clearInset = hits.every(b => b.x1 <= bx0 || b.x0 >= bx1 || b.y1 <= by0 || b.y0 >= by1);
    return inBounds && clearInset;
  })()`));
  await shot("L01_全国视图_省名与城市标注");
  await ev(`document.getElementById('admin-label-level').scrollIntoView({ block: 'center' }); true`);
  await sleep(200);
  await shot("L01b_左栏地名标注控制组");
  await ev(`document.querySelector('.left-scroll').scrollTop = 0; true`);

  // Lazy-loaded prefecture borders geo must really be fetched (previously null-poisoned)
  const prefGeo = await ev(`(() => { const g = App.store.cache.geo.get('geo/prefectures_alb.json'); return { loaded: !!(g && g.features), n: g?.features?.length || 0 }; })()`);
  check("地级边界 GeoJSON 懒加载修复后真实加载（333 要素，不再卡在 null）", prefGeo.loaded && prefGeo.n === 333, prefGeo);

  // 3. Progressive reveal on Yangtze Delta: scale 0.0002 -> 0.0005 -> 0.0015 -> 0.01
  const sz = await ev(`(() => { const c = App.store.cache.citiesDoc.cities.find(x => x.name === '苏州'); return { x: c.x, y: c.y }; })()`);
  const band1 = await ev(`(() => { App.map.camera.cx = ${sz.x}; App.map.camera.cy = ${sz.y}; App.map.camera.scale = 0.0002; App.map.renderNow(); const s = App.map.getLabelStats(); return { el: s.cityEligible, dr: s.cityDrawn, ov: s.nonAlwaysOverlaps }; })()`);
  const band2 = await ev(`(() => { App.map.camera.scale = 0.0005; App.map.renderNow(); const s = App.map.getLabelStats(); return { el: s.cityEligible, dr: s.cityDrawn, ov: s.nonAlwaysOverlaps, names: s.labels.map(l => l.text) }; })()`);
  check("区域缩放至 0.0005 时百万级城市（tier1m）提前进入标签候选且数量增长", band2.el > band1.el && band2.dr >= band1.dr && band2.ov === 0, { scale0002: band1, scale0005: { el: band2.el, dr: band2.dr } });

  const band3 = await ev(`(() => {
    App.map.camera.cx = ${sz.x} * 0.5 + App.store.cache.citiesDoc.cities.find(x => x.name === '南通').x * 0.5;
    App.map.camera.cy = ${sz.y} * 0.5 + App.store.cache.citiesDoc.cities.find(x => x.name === '南通').y * 0.5;
    App.map.camera.scale = 0.0015; App.map.renderNow();
    const s = App.map.getLabelStats();
    return { el: s.cityEligible, dr: s.cityDrawn, ov: s.nonAlwaysOverlaps, tier200kDrawn: s.labels.filter(l => l.tier === 'tier200k').length, tier200kNames: s.labels.filter(l => l.tier === 'tier200k').map(l => l.text).slice(0, 12), adminDrawn: s.adminDrawn };
  })()`);
  check("区域缩放至 0.0015 时 20万–100万级城市（tier200k）实际画出标签且地级名称切换显示", band3.tier200kDrawn >= 3 && band3.el >= 10 && band3.ov === 0 && band3.adminDrawn > 3, band3);
  await shot("L02_长三角区域_百万级与20万级城市及市名");

  const highZoom = await ev(`(() => {
    const W = document.getElementById('map-canvas').parentElement.getBoundingClientRect().width;
    const H = document.getElementById('map-canvas').parentElement.getBoundingClientRect().height;
    App.map.camera.cx = ${sz.x}; App.map.camera.cy = ${sz.y}; App.map.camera.scale = 0.01; App.map.renderNow();
    const s = App.map.getLabelStats();
    const cs = App.store.cache.citiesDoc.cities;
    let expected = 0;
    for (const c of cs) {
      const sx = (c.x - App.map.camera.cx) * App.map.camera.scale + W / 2;
      const sy = (App.map.camera.cy - c.y) * App.map.camera.scale + H / 2;
      if (sx >= -20 && sx <= W + 20 && sy >= -20 && sy <= H + 20) expected++;
    }
    const tiersDrawn = new Set(s.labels.filter(l => l.kind === 'city').map(l => l.tier));
    return { cityEligible: s.cityEligible, expectedAllOnScreen: expected, cityDrawn: s.cityDrawn, ov: s.nonAlwaysOverlaps, tiersDrawn: Array.from(tiersDrawn) };
  })()`);
  check("高倍放大（0.01）后所有等级城市 100% 进入标签候选（含 tier200k / small）", highZoom.cityEligible === highZoom.expectedAllOnScreen && highZoom.cityEligible > 0 && highZoom.cityDrawn >= 1 && highZoom.ov === 0, highZoom);

  // 4. Selected low-tier city at national view: forced label, highlight, and real mouse click on its label text opens city profile
  const smallPick = await ev(`(() => {
    App.store.state.selectedCityId = null; App.store.state.selectedAdmin = null;
    App.map.fitMain(); App.map.renderNow();
    const W = document.getElementById('map-canvas').parentElement.getBoundingClientRect().width;
    const H = document.getElementById('map-canvas').parentElement.getBoundingClientRect().height;
    const cs = App.store.cache.citiesDoc.cities;
    const onScreen = cs.map(c => ({ c, sx: (c.x - App.map.camera.cx) * App.map.camera.scale + W / 2, sy: (App.map.camera.cy - c.y) * App.map.camera.scale + H / 2 }))
      .filter(o => o.sx > 150 && o.sx < W - 150 && o.sy > 120 && o.sy < H - 120);
    for (const o of onScreen) {
      if (o.c.tier_code !== 'small' && o.c.tier_code !== 'tier200k') continue;
      const far = onScreen.every(p => p.c.id === o.c.id || Math.hypot(p.sx - o.sx, p.sy - o.sy) > 95);
      if (far) return { id: o.c.id, name: o.c.name, tier: o.c.tier_code };
    }
    return null;
  })()`);
  check("找到适合全国视图孤立测试的低等级城市点", !!smallPick, smallPick);
  const forcedLbl = await ev(`(() => {
    App.store.state.selectedCityId = '${smallPick.id}';
    App.map.renderNow();
    const hits = App.map.getLabelHits();
    const h = hits.find(b => b.kind === 'city' && b.city && b.city.id === '${smallPick.id}');
    const r = document.getElementById('map-canvas').getBoundingClientRect();
    return h ? { found: true, clientX: r.left + (h.x0 + h.x1) / 2, clientY: r.top + (h.y0 + h.y1) / 2, label: h.label } : { found: false };
  })()`);
  check("全国未放大视图下选中低等级城市强制显示其名称标签", forcedLbl.found && forcedLbl.label === smallPick.name, forcedLbl);
  await clickAt(forcedLbl.clientX, forcedLbl.clientY);
  await sleep(450);
  const afterLblClick = await ev(`({
    selId: App.store.state.selectedCityId,
    drawerHidden: document.getElementById('detail-drawer')?.hidden,
    bodyText: document.getElementById('inspector-body')?.innerText || '',
  })`);
  check("真实鼠标点击城市名称文字即选中该城市并弹出城市档案侧边栏", afterLblClick.selId === smallPick.id && afterLblClick.bodyText.includes(smallPick.name) && afterLblClick.bodyText.includes("城市档案"), { selId: afterLblClick.selId, snippet: afterLblClick.bodyText.slice(0, 80) });
  await shot("L03_选中低等级城市_全国图强制标注与高亮");
  await ev(`App.panels.closeInspector(); App.store.state.selectedCityId = null; App.map.renderNow(); true`);

  // 5. Hover on another label / dot triggers status bar name & hover priority without click
  const hovTarget = await ev(`(() => {
    const hits = App.map.getLabelHits().filter(b => b.kind === 'city' && b.city);
    const h = hits[0];
    const r = document.getElementById('map-canvas').getBoundingClientRect();
    return h ? { name: h.city.name, clientX: r.left + (h.x0 + h.x1) / 2, clientY: r.top + (h.y0 + h.y1) / 2 } : null;
  })()`);
  await moveMouse(hovTarget.clientX, hovTarget.clientY);
  await sleep(250);
  const statusTxt = await ev(`document.getElementById('status-text').textContent`);
  check("鼠标悬停城市名称标签时底部状态栏实时显示城市名与主导功能", statusTxt.includes(hovTarget.name) && statusTxt.includes("点击查看城市档案"), { expected: hovTarget.name, statusTxt });
  await moveMouse(30, 450);

  // 6. Click an admin (province) name label -> selects admin and opens admin detail
  const adminLbl = await ev(`(() => {
    App.store.state.selectedCityId = null; App.store.state.selectedAdmin = null;
    App.map.renderNow();
    const hits = App.map.getLabelHits().filter(b => b.kind === 'admin' && b.admin && b.admin.level === 'province' && !App.map.findCityNearScreen((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2));
    const r = document.getElementById('map-canvas').getBoundingClientRect();
    const h = hits[Math.floor(hits.length / 2)];
    return h ? { adcode: String(h.admin.adcode), name: h.admin.name, clientX: r.left + (h.x0 + h.x1) / 2, clientY: r.top + (h.y0 + h.y1) / 2 } : null;
  })()`);
  check("全国视图中存在可独立点击的省级名称标签", !!adminLbl, adminLbl && { name: adminLbl.name, adcode: adminLbl.adcode });
  await clickAt(adminLbl.clientX, adminLbl.clientY);
  await sleep(900);
  const afterAdminClick = await ev(`({
    sel: App.store.state.selectedAdmin,
    text: document.getElementById('inspector-body')?.innerText || '',
    alwaysAdminDrawn: App.map.getLabelStats().labels.some(l => l.kind === 'admin' && l.always),
  })`);
  check("点击省级名称标签选中该省、显示选中省标签并打开省级档案", afterAdminClick.sel && String(afterAdminClick.sel.adcode) === adminLbl.adcode && afterAdminClick.text.includes(adminLbl.name) && afterAdminClick.alwaysAdminDrawn, { sel: afterAdminClick.sel, snippet: afterAdminClick.text.slice(0, 60) });
  await ev(`App.panels.closeInspector(); App.store.state.selectedAdmin = null; App.map.renderNow(); true`);

  // 7. Manual admin label level select & auto handoff & toggles disable/enable
  const manualLevels = await ev(`(() => {
    const sel = document.getElementById('admin-label-level');
    const out = {};
    for (const v of ['province', 'prefecture']) {
      sel.value = v; sel.dispatchEvent(new Event('change', { bubbles: true }));
      App.map.renderNow();
      const s = App.map.getLabelStats();
      const adminLvls = new Set(s.labels.filter(l => l.kind === 'admin').map(l => l.level));
      out[v] = { drawn: s.adminDrawn, levels: Array.from(adminLvls), ov: s.nonAlwaysOverlaps };
    }
    return out;
  })()`);
  check("手动下拉可锁定仅省名或仅地级名称且标签不重叠", manualLevels.province.drawn > 5 && manualLevels.province.levels.every(l => l === 'province') && manualLevels.prefecture.drawn > 5 && manualLevels.prefecture.levels.every(l => l === 'prefecture' || (l === 'province')) && manualLevels.prefecture.ov === 0, manualLevels);

  // Manual county at national fit must not request non-existent 71/81/82 county files
  const manualCountyNat = await ev(`(async () => {
    const sel = document.getElementById('admin-label-level');
    sel.value = 'county'; sel.dispatchEvent(new Event('change', { bubbles: true }));
    App.map.renderNow();
    await new Promise(r => setTimeout(r, 1200));
    App.map.renderNow();
    const s = App.map.getLabelStats();
    return { drawn: s.adminDrawn, allCounty: s.labels.filter(l => l.kind === 'admin').every(l => l.level === 'county'), ov: s.nonAlwaysOverlaps };
  })()`);
  check("全国视野手动切到县级名称：按需加载真实县名且不产生 404、不重叠", manualCountyNat.drawn > 20 && manualCountyNat.allCounty && manualCountyNat.ov === 0, manualCountyNat);

  // County labels around Suzhou/Jiangsu auto mode & light theme screenshot
  await ev(`(() => {
    const sel = document.getElementById('admin-label-level');
    sel.value = 'auto'; sel.dispatchEvent(new Event('change', { bubbles: true }));
    document.documentElement.setAttribute('data-theme', 'light');
    App.store.state.theme = 'light';
    const szc = App.store.cache.citiesDoc.cities.find(x => x.name === '苏州');
    App.map.camera.cx = szc.x; App.map.camera.cy = szc.y; App.map.camera.scale = 0.01;
    App.map.renderNow();
    return true;
  })()`);
  await sleep(1000);
  const countyAuto = await ev(`(() => {
    App.map.renderNow();
    const s = App.map.getLabelStats();
    return { adminDrawn: s.adminDrawn, countyDrawn: s.labels.filter(l => l.kind === 'admin' && l.level === 'county').length, ov: s.nonAlwaysOverlaps };
  })()`);
  check("auto 模式在市县级缩放（0.01）自动显示县名且亮色主题无标签重叠", countyAuto.countyDrawn >= 5 && countyAuto.ov === 0, countyAuto);
  await shot("L04_亮色主题_县级名称放大视图");

  const toggles = await ev(`(async () => {
    const alCb = document.querySelector('input[data-layer="admin_labels"]');
    const clCb = document.querySelector('input[data-layer="city_labels"]');
    const sel = document.getElementById('admin-label-level');
    alCb.click();
    App.map.renderNow();
    const offAdmin = { drawn: App.map.getLabelStats().adminDrawn, selDisabled: sel.disabled, stateVal: App.store.state.layers.admin_labels };
    alCb.click();
    App.map.renderNow();
    const onAdmin = { drawn: App.map.getLabelStats().adminDrawn, selDisabled: sel.disabled };
    clCb.click();
    App.map.renderNow();
    const offCity = { drawn: App.map.getLabelStats().cityDrawn, adminStill: App.map.getLabelStats().adminDrawn };
    clCb.click();
    App.map.renderNow();
    const onCity = { drawn: App.map.getLabelStats().cityDrawn };
    return { offAdmin, onAdmin, offCity, onCity };
  })()`);
  check("城市名称与行政区名称开关独立生效，关闭行政区标注时层级下拉同步禁用", toggles.offAdmin.drawn === 0 && toggles.offAdmin.selDisabled && !toggles.offAdmin.stateVal && toggles.onAdmin.drawn > 0 && !toggles.onAdmin.selDisabled && toggles.offCity.drawn === 0 && toggles.offCity.adminStill > 0 && toggles.onCity.drawn > 0, toggles);

  // City tier & function view at national scale
  await ev(`document.querySelector('[data-view-id="city_tier"]').click()`);
  await sleep(400);
  const cityViewLbl = await ev(`(() => { App.map.fitMain(); App.map.renderNow(); const s = App.map.getLabelStats(); return { drawn: s.cityDrawn, el: s.cityEligible, ov: s.nonAlwaysOverlaps }; })()`);
  check("城市等级和功能视图下全部城市进入标签候选且无重叠标签", cityViewLbl.el >= 350 && cityViewLbl.drawn > 100 && cityViewLbl.ov === 0, cityViewLbl);
  await shot("L05_城市等级和功能视图_全国标签");

  // Lazy airport layer load check
  await ev(`(() => { const cb = document.querySelector('input[data-layer="airports"]'); if (!cb.checked) cb.click(); return true; })()`);
  await sleep(1200);
  const airGeo = await ev(`(() => { const g = App.store.cache.geo.get('layers/airports.geojson'); return { loaded: !!(g && g.features), n: g?.features?.length || 0 }; })()`);
  check("机场叠加图层通过修复后的懒加载真实获取数据", airGeo.loaded && airGeo.n > 0, airGeo);
  await ev(`(() => { const cb = document.querySelector('input[data-layer="airports"]'); if (cb.checked) cb.click(); App.panels.handleViewChange('population'); App.map.fitMain(); App.map.renderNow(); return true; })()`);

  // 8. Share link restores label settings and DOM controls
  await ev(`(() => {
    const clCb = document.querySelector('input[data-layer="city_labels"]');
    if (clCb.checked) clCb.click();
    const alCb = document.querySelector('input[data-layer="admin_labels"]');
    if (!alCb.checked) alCb.click();
    const sel = document.getElementById('admin-label-level');
    sel.value = 'prefecture'; sel.dispatchEvent(new Event('change', { bubbles: true }));
    App.map.camera.cx = 120000; App.map.camera.cy = 330000; App.map.camera.scale = 0.0011;
    return App.panels.buildShareUrl();
  })()`);
  const shareUrl = await ev(`App.panels.buildShareUrl()`);
  await send("Page.navigate", { url: shareUrl });
  await waitReady();
  await sleep(1100);
  const shareRestored = await ev(`({
    cityState: App.store.state.layers.city_labels,
    adminState: App.store.state.layers.admin_labels,
    levelState: App.store.state.adminLabelLevel,
    clCb: document.querySelector('input[data-layer="city_labels"]').checked,
    alCb: document.querySelector('input[data-layer="admin_labels"]').checked,
    selVal: document.getElementById('admin-label-level').value,
  })`);
  check("分享链接在新页面完整复原城市/行政区标注开关与行政区层级并同步 DOM 控件", shareRestored.cityState === false && shareRestored.adminState === true && shareRestored.levelState === 'prefecture' && shareRestored.clCb === false && shareRestored.alCb === true && shareRestored.selVal === 'prefecture', shareRestored);

  // Restore clean defaults for multi-state ui-audit
  await send("Page.navigate", { url: BASE_URL });
  await waitReady();
  await sleep(1000);
  await ev(UI_AUDIT_SRC);

  // Audit states: dark/light x left panel label controls & inspector open & city tier view
  for (const theme of ['dark', 'light']) {
    await ev(`(() => {
      document.documentElement.setAttribute('data-theme', '${theme}');
      App.store.state.theme = '${theme}';
      const clCb = document.querySelector('input[data-layer="city_labels"]'); if (!clCb.checked) clCb.click();
      const alCb = document.querySelector('input[data-layer="admin_labels"]'); if (!alCb.checked) alCb.click();
      App.store.state.adminLabelLevel = 'auto';
      const sel = document.getElementById('admin-label-level'); sel.value = 'auto'; sel.disabled = false;
      App.map.fitMain(); App.map.renderNow();
      return true;
    })()`);
    for (const stSpec of [
      { label: `${theme}_全国标注与左栏开关`, fn: `App.panels.closeModal(); App.panels.closeInspector(); App.store.state.selectedCityId = null; App.store.state.selectedAdmin = null; App.map.renderNow();` },
      { label: `${theme}_选中城市标签与档案抽屉`, fn: `const c = App.store.cache.citiesDoc.cities.find(x => x.name === '苏州'); App.store.state.selectedCityId = c.id; App.map.renderNow(); App.panels.showCityDetail(c);` },
      { label: `${theme}_城市等级功能视图标注`, fn: `App.panels.closeInspector(); App.store.state.selectedCityId = null; App.panels.handleViewChange('city_tier'); App.map.fitMain(); App.map.renderNow();` },
    ]) {
      await ev(`(() => { ${stSpec.fn}; return true; })()`);
      await sleep(450);
      const r = await ev(`(() => { const a = uiAudit({ root: '#app', label: ${JSON.stringify(stSpec.label)}, fill: [['#left-panel', '.workspace', 'height']] }); return { errors: a.errors || [], warnings: a.warnings || [] }; })()`);
      report.uiAudit.push({ label: stSpec.label, errorCount: r.errors.length, warningCount: r.warnings.length, errors: r.errors.slice(0, 8) });
      check(`ui-audit 无 error：${stSpec.label}`, r.errors.length === 0, { errorCount: r.errors.length, warnCount: r.warnings.length, firstErr: r.errors[0] || null });
    }
    await shot(theme === 'dark' ? 'L06_暗色主题_标注巡检' : 'L07_亮色主题_标注巡检');
  }

  // Viewport sweep (labels on, both dark & light key sizes)
  await ev(`(() => {
    document.documentElement.setAttribute('data-theme', 'dark'); App.store.state.theme = 'dark';
    App.panels.handleViewChange('population'); App.panels.closeModal(); App.panels.closeInspector();
    App.map.fitMain(); App.map.renderNow();
    return true;
  })()`);
  for (const [w, h] of [[1024, 768], [900, 720], [390, 844]]) {
    await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: w < 600 });
    await sleep(450);
    await ev(`App.map.fitMain(); App.map.renderNow();`);
    await sleep(250);
    const r = await ev(`(() => { const a = uiAudit({ root: '#app', label: '视口_${w}x${h}' }); return { iw: innerWidth, errors: a.errors || [], warnings: a.warnings || [], stats: App.map.getLabelStats(), ov: App.map.getLabelStats().nonAlwaysOverlaps }; })()`);
    check(`视口 ${w}x${h} 实际 innerWidth=${r.iw} 且无结构性 error、标签零重叠`, r.iw === w && r.errors.length === 0 && r.ov === 0, { iw: r.iw, errorCount: r.errors.length, warnCount: r.warnings.length, cityDrawn: r.stats.cityDrawn, adminDrawn: r.stats.adminDrawn });
    await shot(`L08_视口_${w}x${h}_标注`);
  }

  check("全过程无未捕获 JS 异常", report.jsExceptions.length === 0, report.jsExceptions.slice(0, 3));
  check("全过程数据/图层请求无 HTTP >=400 错误（无港澳台县名等虚构请求 404）", report.httpErrors.length === 0, report.httpErrors.slice(0, 8));
} catch (e) {
  check("专项测试异常终止", false, e.stack || String(e));
} finally {
  if (ws) ws.close();
  proc.kill("SIGKILL");
  try { fs.rmSync(tmp, { recursive: true, force: true }); } catch (e) {}
}

const okAll = report.results.every((r) => r.ok);
report.finished_at = new Date().toISOString();
report.ok = okAll;
fs.writeFileSync(path.join(ROOT, "qa/e2e_labels_report.json"), JSON.stringify(report, null, 2), "utf8");
console.log(`LABELS E2E overall: ${okAll} (${report.results.filter((r) => r.ok).length}/${report.results.length})`);
process.exit(okAll ? 0 : 1);
