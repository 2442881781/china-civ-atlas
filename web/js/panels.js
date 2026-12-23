"use strict";
window.App = window.App || {};

App.panels = (function () {
  const U = App.util;
  const S = () => App.store.state;
  const C = () => App.store.cache;

  let currentDetailTarget = null;  // descriptor used for compare A/B
  let lastFocusedBeforeModal = null;
  const ui = {
    modalKind: null,
    docsTab: "composites",
    table: { level: "province", filter: "", sortCol: null, sortDir: 1, page: 1, pageSize: 50, cols: [], showYears: true },
    compare: { a: null, b: null, inds: ["pop_total", "gdp", "gdp_per_capita", "income_per_capita", "urbanization_rate", "fiscal_revenue", "rd_intensity", "university_count", "hospital_beds", "grain_output", "cropland_area_km2", "wind_turbine_count", "rail_length_km", "forest_share"] },
    trend: { target: { kind: "national", id: "CN", label: "全国" }, inds: ["gdp", "income_per_capita", "fiscal_revenue"], norm100: false, mode: "auto" },
    scatter: { x: "pop_total", y: "gdp", scope: "hex_loaded" },
  };

  const COMMON_DEFAULT_TABLE_COLS = {
    province: ["wp_pop_2020_wan", "pop_total", "gdp", "gdp_per_capita", "income_per_capita", "urbanization_rate", "fiscal_revenue", "rd_intensity", "university_count", "moe_univ_count", "area_km2_geom"],
    prefecture: ["wp_pop_2020_wan", "pop_total", "gdp", "gdp_per_capita", "income_per_capita", "hospital_beds", "grain_output", "moe_univ_count", "area_km2_geom"],
    county: ["wp_pop_2020_wan", "wp_pop_2000_wan", "wp_pop_2010_wan", "wp_pop_2024_wan", "area_km2_geom", "pref_gdp_ref", "pref_pop_ref", "pref_income_ref"],
  };

  function viewIconSvg(id) {
    const paths = {
      terrain: '<path d="M3 17 L9 6 L14 14 L17 9 L22 17 Z" fill="none" stroke="currentColor" stroke-width="1.8"/>',
      population: '<circle cx="9" cy="7" r="3" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="16" cy="8" r="2.4" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M3 19 C3 13 15 13 15 19 M14 14 C20 13 21 17 21 19" fill="none" stroke="currentColor" stroke-width="1.8"/>',
      gdp: '<path d="M4 19 V11 M10 19 V6 M16 19 V9 M3 19 H21" stroke="currentColor" stroke-width="2" fill="none"/>',
      income: '<circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="1.8"/><text x="12" y="16" text-anchor="middle" font-size="11" fill="currentColor">¥</text>',
      education: '<path d="M2 9 L12 4 L22 9 L12 14 Z" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M6 11 V17 C9 19 15 19 18 17 V11" fill="none" stroke="currentColor" stroke-width="1.8"/>',
      industry: '<path d="M3 19 V10 L9 13 V10 L15 13 V6 H19 V19 Z" fill="none" stroke="currentColor" stroke-width="1.7"/>',
      energy: '<path d="M13 2 L5 13 H12 L10 22 L19 10 H12 Z" fill="none" stroke="currentColor" stroke-width="1.8"/>',
      agriculture: '<path d="M12 21 V7 M12 12 C7 12 5 9 5 6 C9 6 12 8 12 12 M12 15 C17 15 19 12 19 9 C15 9 12 11 12 15" fill="none" stroke="currentColor" stroke-width="1.8"/>',
      transport: '<rect x="4" y="5" width="16" height="11" rx="2" fill="none" stroke="currentColor" stroke-width="1.7"/><circle cx="8" cy="18" r="2" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="16" cy="18" r="2" fill="none" stroke="currentColor" stroke-width="1.6"/>',
      ecology: '<path d="M19 4 C9 4 5 10 5 17 C12 19 20 15 19 4 Z" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M5 19 L15 9" stroke="currentColor" stroke-width="1.6"/>',
      disaster: '<path d="M12 3 L22 20 H2 Z" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="M12 9 V14 M12 17 V18" stroke="currentColor" stroke-width="2"/>',
      city_tier: '<path d="M5 20 V8 H11 V20 M11 20 V4 H17 V20 M17 20 V10 H22 V20 M3 20 H23" fill="none" stroke="currentColor" stroke-width="1.8"/>',
    };
    return `<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">${paths[id] || paths.gdp}</svg>`;
  }

  function renderViewGrid() {
    const host = U.$("#view-grid");
    if (!host || !C().meta) return;
    host.innerHTML = C().meta.views.map((v) =>
      `<button type="button" class="view-btn${v.id === S().viewId ? " active" : ""}" data-view-id="${U.escHtml(v.id)}" aria-pressed="${v.id === S().viewId}" title="${U.escHtml(v.name_zh)}">${viewIconSvg(v.id)}<span>${U.escHtml(v.name_zh)}</span></button>`
    ).join("");
  }

  function renderFieldSelect() {
    const sel = U.$("#field-select");
    if (!sel || !C().meta) return;
    const view = App.store.getViewCfg();
    const opts = (view.fields || []).map((fid) => {
      const fi = App.store.getFieldInfo(fid);
      const label = fi.kind === "composite" ? `${fi.civ_label || fi.name_zh}（综合指数）` : `${fi.name_zh}${fi.unit ? " (" + fi.unit + ")" : ""}`;
      return `<option value="${U.escHtml(fid)}"${fid === S().fieldId ? " selected" : ""}>${U.escHtml(label)}</option>`;
    }).join("");
    sel.innerHTML = opts;
    U.$("#view-desc-text").textContent = view.desc || "";
  }

  function updateFieldCaliberBadges() {
    const host = U.$("#field-caliber-badges");
    if (!host) return;
    const fi = App.store.getFieldInfo(S().fieldId);
    const badges = [];
    badges.push(`<span class="tag-pill">${U.escHtml(fi.kind === "composite" ? "综合指标（含明确公式与权重）" : "映射: " + (C().meta.mapping_methods[fi.hex_mapping] ? fi.hex_mapping : fi.hex_mapping))}</span>`);
    if (fi.kind === "indicator") {
      badges.push(`<span class="tag-pill">口径: ${U.escHtml(fi.canonical_unit || fi.unit || "—")}</span>`);
      badges.push(`<span class="grade-tag ${U.gradeClass(fi.quality_grade)}">参考等级 ${U.escHtml(fi.quality_grade || "—")}</span>`);
      if (String(fi.hex_mapping).startsWith("admin_")) {
        badges.push('<span class="grade-tag grade-c">行政映射 C</span>');
      } else {
        badges.push('<span class="grade-tag grade-a">空间/实测映射</span>');
      }
    }
    host.innerHTML = badges.join("");
  }

  function isAdminMappedField(fieldId) {
    const fi = App.store.getFieldInfo(fieldId);
    return fi.kind === "indicator" && String(fi.hex_mapping).startsWith("admin_");
  }

  function getColorScaleParams(fieldId) {
    const fi = App.store.getFieldInfo(fieldId);
    const st = C().fieldStats ? C().fieldStats[fieldId] : null;
    let lo = 0, hi = 100;
    if (fi.kind === "composite") {
      lo = 0; hi = 100;
    } else if (st && st.nonnull > 0) {
      if (S().legendScaleMode === "percentile") { lo = st.p5; hi = st.p95; }
      else if (S().legendScaleMode === "zero-max") { lo = 0; hi = st.max; }
      else { lo = st.min; hi = st.max; }
    }
    return { lo, hi, nonnull: st ? st.nonnull : 0, unit: fi.unit, fi };
  }

  function updateLegendAndBanner() {
    if (!C().meta) return;
    const view = App.store.getViewCfg();
    const fieldId = S().fieldId;
    const p = getColorScaleParams(fieldId);
    const pal = C().meta.palettes[view.palette] || C().meta.palettes.population;

    // draw gradient bar
    const gc = U.$("#legend-gradient-canvas");
    if (gc) {
      const c2 = gc.getContext("2d");
      c2.clearRect(0, 0, gc.width, gc.height);
      const g = c2.createLinearGradient(0, 0, gc.width, 0);
      pal.forEach((col, i) => g.addColorStop(i / (pal.length - 1), col));
      c2.fillStyle = g;
      c2.fillRect(0, 0, gc.width, gc.height);
    }
    const modeTag = S().legendScaleMode.indexOf("log") === 0 ? " [对数ln(1+x)色阶]" : "";
    U.$("#legend-title").textContent = `${p.fi.name_zh}${p.unit ? "（" + p.unit + "）" : ""}${modeTag}`;
    U.$("#legend-min-label").textContent = U.fmtNum(p.lo, 3);
    U.$("#legend-max-label").textContent = U.fmtNum(p.hi, 3);

    updateFieldCaliberBadges();

    // Banner notes: all-null fields, admin-mapped estimation fields, or HK/TW scope notes
    const banner = U.$("#map-top-banner");
    const notes = [];
    let warn = false;
    if (p.nonnull === 0 && p.fi.kind !== "composite") {
      notes.push(`当前字段「${p.fi.name_zh}」在 25km 基础层无可用官方格网记录，全部保留 null（绝不用 0 代替）。建议切换上方“展示字段”下拉查看其他有值指标。`);
      warn = true;
    }
    if (isAdminMappedField(fieldId)) {
      notes.push(`口径提示：「${p.fi.name_zh}」为行政统计公报的空间映射值（标 C 估算/均值继承，非格网实测），点选格可查看确切来源行政区、年份与原文证据。`);
    }
    if (notes.length) {
      banner.hidden = false;
      banner.className = "map-top-banner" + (warn ? " banner-warn" : "");
      banner.innerHTML = `<span>${U.escHtml(notes.join(" "))}</span>`;
    } else {
      banner.hidden = true;
    }
  }

  function updateGridStatusLabel() {
    const tag = S().activeTag;
    const side = tag === "L25" ? "25" : tag === "L12" ? "12.5" : "6.25";
    const area = tag === "L25" ? "1,624" : tag === "L12" ? "406" : "101.5";
    const modeLabel = S().gridMode === "auto" ? `自动加密（当前 ${tag}）` : `锁定 ${tag}`;
    U.$("#grid-status-text").textContent = `当前网格：${side} km 边长（约 ${area} km²/格）· ${modeLabel}`;
    const ss = U.$("#status-text");
    if (ss && window.__APP_READY) ss.textContent = `就绪：${side} km 边长网格（${tag}，约 ${area} km²/格）· 滚轮缩放自动适配精度`;
    U.$$(".seg-btn[data-grid-mode]").forEach((b) => b.classList.toggle("active", b.dataset.gridMode === S().gridMode));
  }

  function updateStatusText(txt) {
    const el = U.$("#status-text");
    if (el) el.textContent = txt;
  }

  function updateCompareBadge() {
    const n = (S().compareA ? 1 : 0) + (S().compareB ? 1 : 0);
    const b = U.$("#cmp-count-badge");
    if (b) { b.hidden = n === 0; b.textContent = String(n); }
  }

  const LOG_FRIENDLY_FIELDS = new Set(["pop_total", "pop_total_2000", "pop_total_2010", "pop_total_2024", "pop_density", "gdp", "fiscal_revenue", "gdp_secondary", "retail_sales", "wind_turbine_count", "electricity_generation", "grain_output", "cropland_area_km2", "freight_volume", "freight_turnover", "gdp_primary", "gdp_tertiary"]);
  function suggestScaleModeForField(fid) {
    if (LOG_FRIENDLY_FIELDS.has(fid)) S().legendScaleMode = "log-percentile";
    else if (S().legendScaleMode === "log-percentile") S().legendScaleMode = "percentile";
    const lm = U.$("#legend-scale-mode");
    if (lm) lm.value = S().legendScaleMode;
  }

  function handleViewChange(viewId) {
    const v = C().meta.views.find((x) => x.id === viewId);
    if (!v) return;
    S().viewId = viewId;
    S().fieldId = v.default_field;
    suggestScaleModeForField(S().fieldId);
    renderViewGrid();
    renderFieldSelect();
    if (v.id === "terrain") S().layers.hillshade = true;
    App.map.requestRender();
    refreshDetailIfOpen();
  }

  function handleFieldChange(fieldId) {
    S().fieldId = fieldId;
    suggestScaleModeForField(fieldId);
    const sel = U.$("#field-select");
    if (sel && sel.value !== fieldId) sel.value = fieldId;
    App.map.requestRender();
    refreshDetailIfOpen();
  }

  function handleGridMode(mode) {
    if (!["auto", "L25", "L12", "L6"].includes(mode)) return;
    S().gridMode = mode;
    updateGridStatusLabel();
    App.map.requestRender();
  }

  // ---------------- Detail Inspector Drawer ----------------

  function openInspector(titleText) {
    const dr = U.$("#detail-drawer");
    dr.hidden = false;
    U.$("#inspector-title").textContent = titleText;
    updateCompareBadge();
  }

  function closeInspector() {
    U.$("#detail-drawer").hidden = true;
    currentDetailTarget = null;
  }

  function refreshDetailIfOpen() {
    if (U.$("#detail-drawer").hidden) return;
    if (currentDetailTarget && currentDetailTarget.kind === "hex") {
      showHexDetailByRef(currentDetailTarget.ref);
    } else if (currentDetailTarget && currentDetailTarget.kind === "city") {
      const c = C().cityById.get(currentDetailTarget.id);
      if (c) showCityDetail(c);
    } else if (currentDetailTarget && currentDetailTarget.kind === "admin") {
      showAdminDetail(currentDetailTarget.level, currentDetailTarget.adcode);
    }
  }

  function qualityBadgeHtml(g, extraLabel) {
    if (!g) return '<span class="grade-tag grade-null">null 无数据</span>';
    return `<span class="grade-tag ${U.gradeClass(g)}">${U.escHtml(extraLabel ? g + " · " + extraLabel : g)}</span>`;
  }

  function findHexBlockForCoords(tag, cx, cy) {
    if (tag === "L25") {
      const L = C().hexL25;
      let bestI = 0, bd = Infinity;
      for (let i = 0; i < L.c.length; i++) {
        const d = Math.hypot(L.c[i][0] - cx, L.c[i][1] - cy);
        if (d < bd) { bd = d; bestI = i; }
      }
      return { blk: { tag: "L25", c: L.c, m: L.m, v: L.v }, i: bestI };
    }
    // Try loaded tiles, else load tile at center coords
    const blocks = App.store.getAvailableBlocks(tag);
    let best = null, bestD = Infinity;
    for (const b of blocks) {
      for (let i = 0; i < b.c.length; i++) {
        const d = Math.hypot(b.c[i][0] - cx, b.c[i][1] - cy);
        if (d < bestD) { bestD = d; best = { blk: b, i }; }
      }
    }
    if (best && bestD < 200) return best;
    const tk = App.store.tileKeyForCenter(cx, cy);
    const lv = C().hexIndex.levels[tag];
    if (lv.tiles[tk.key]) {
      App.store.ensureTiles([cx - 10, cy - 10, cx + 10, cy + 10], tag);
      // Wait briefly via interval for the tile promise
      return { pending: true, tk };
    }
    return best;
  }

  function showHexDetail(blk, rowIdx) {
    S().selectedHex = {
      tag: blk.tag, blockKey: blk.tileKey || "L25", rowIdx, cx: blk.c[rowIdx][0], cy: blk.c[rowIdx][1],
    };
    S().selectedCityId = null;
    currentDetailTarget = { kind: "hex", label: `${blk.m[rowIdx][0] || "六边形"}`, ref: { tag: blk.tag, cx: blk.c[rowIdx][0], cy: blk.c[rowIdx][1], blk, rowIdx } };
    renderHexDetailHtml(blk, rowIdx);
    openInspector(`六边形地块详情`);
  }

  function showHexDetailByRef(ref) {
    if (ref.blk && ref.rowIdx !== undefined) {
      renderHexDetailHtml(ref.blk, ref.rowIdx);
      return;
    }
    const res = findHexBlockForCoords(ref.tag, ref.cx, ref.cy);
    if (res.blk) {
      renderHexDetailHtml(res.blk, res.i);
    } else if (res.pending) {
      openInspector("格网详情");
      U.$("#inspector-body").innerHTML = '<div class="info-banner">正在加载精细网格分块…</div>';
      setTimeout(() => {
        const r2 = findHexBlockForCoords(ref.tag, ref.cx, ref.cy);
        if (r2.blk) renderHexDetailHtml(r2.blk, r2.i);
      }, 600);
    }
  }

  function renderHexDetailHtml(blk, rowIdx) {
    const mRow = blk.m[rowIdx];
    const gM = (k) => App.store.getRowMeta(mRow, k);
    const hexId = gM("hex_id") || "—";
    const cprov = gM("center_prov_code"), cpref = gM("center_pref_code"), ccounty = gM("center_county_code");
    const lon = gM("lon"), lat = gM("lat");
    const landArea = gM("land_area_km2"), zone = gM("zone");
    const tag = blk.tag;
    const sideKm = tag === "L25" ? 25 : tag === "L12" ? 12.5 : 6.25;
    const areaKm2 = tag === "L25" ? 1623.8 : tag === "L12" ? 405.95 : 101.49;
    const fid = S().fieldId;
    const fi = App.store.getFieldInfo(fid);
    const val = App.store.getCellVal(blk, rowIdx, fid);

    let html = "";
    // Basic geometry card
    html += `<div class="detail-card">
      <h3><span>地块 ${U.escHtml(hexId)}</span><span class="tag-pill">${U.escHtml(tag)} · 边长 ${sideKm}km</span></h3>
      <dl class="kv-grid">
        <dt>中心经纬度</dt><dd>${lon !== null ? Number(lon).toFixed(4) + "°E" : "—"}, ${lat !== null ? Number(lat).toFixed(4) + "°N" : "—"}</dd>
        <dt>几何/陆域面积</dt><dd>${U.fmtNum(areaKm2, 1)} / ${landArea !== null ? U.fmtNum(landArea, 1) : "—"} km²</dd>
        <dt>中心归属链</dt><dd>${U.escHtml(App.store.codeToName(cprov) || (cprov || "—"))}${cpref ? " / " + U.escHtml(App.store.codeToName(cpref) || cpref) : "（直辖/省直辖，跳过地级）"}${ccounty ? " / " + U.escHtml(App.store.codeToName(ccounty) || ccounty) : ""}</dd>
        ${zone === "scs" ? '<dt>海域范围</dt><dd><span class="grade-tag grade-c">南海诸岛示意范围格（详见范围口径说明）</span></dd>' : ""}
      </dl>
    </div>`;

    // Current field card
    html += `<div class="detail-card">
      <h3><span>${U.escHtml(fi.name_zh)}</span>${val === null ? qualityBadgeHtml(null) : qualityBadgeHtml(fi.quality_grade, fi.kind === "composite" ? "综合指数" : null)}</h3>
      <div class="big-metric"><span class="big-metric-value">${val === null ? "—" : U.fmtNum(val, val !== null && Math.abs(val) < 100 ? 2 : 3)}</span><span class="big-metric-unit">${val === null ? "null 缺失（不是0）" : U.escHtml(fi.unit || "")}</span></div>
      <div class="small-text muted">映射方式：${U.escHtml(fi.hex_mapping_desc || fi.hex_mapping || "—")}</div>`;

    if (fi.kind === "composite") {
      const comp = fi.composite;
      const rawVals = comp.components.map((c) => App.store.getCellVal(blk, rowIdx, c.indicator));
      const calc = App.store.computeCompositeScore(comp, rawVals);
      let compRows = "";
      comp.components.forEach((c, i) => {
        const indM = App.store.getIndMeta(c.indicator) || { name_zh: c.indicator, unit: "" };
        const x = rawVals[i];
        const nv = calc.nValues[i];
        const contrib = nv !== null ? nv * c.weight : null;
        const lkSrc = App.store.lookupAdminSource(c.indicator, cprov, cpref, ccounty);
        const srcTxt = lkSrc ? `${U.escHtml(lkSrc.name || lkSrc.adcode)}（${lkSrc.levelLabel} ${lkSrc.year}）` : `<span class="muted">${U.escHtml(String(indM.hex_mapping || "").startsWith("admin_") ? "无来源" : "格内空间实测/计算")}</span>`;
        compRows += `<tr>
          <td>${U.escHtml(indM.name_zh || c.indicator)}<br><span class="muted">${U.escHtml(srcTxt)}</span></td>
          <td>${x === null ? '<span class="muted">null</span>' : U.fmtNum(x)}</td>
          <td>${nv === null ? "—" : U.fmtNum(nv, 1)}</td>
          <td>${U.fmtNum(c.weight, 2)}</td>
          <td>${contrib === null ? "—" : U.fmtNum(contrib, 2)}</td>
        </tr>`;
      });
      html += `<h4>组成字段、权重与实时代入公式</h4>
        <div class="small-text" style="overflow-wrap:anywhere">${U.escHtml(comp.formula_text)}</div>
        <div style="overflow-x:auto"><table class="formula-comp-table">
          <thead><tr><th>成分（来源）</th><th>原值x</th><th>N(x)</th><th>权重w</th><th>w·N</th></tr></thead>
          <tbody>${compRows}</tbody>
        </table></div>
        <div class="small-text">可用权重完整度：<b>${U.fmtNum(calc.completeness * 100, 1)}%</b>（阈值 ≥50%，否则综合分为 null）<br>
        实时重算得分：<b>${calc.score === null ? "null" : U.fmtNum(calc.score, 2)}</b> ｜ 后端预存得分：${val === null ? "null" : U.fmtNum(val, 2)} ${(calc.score !== null && val !== null && Math.abs(calc.score - val) < 0.05) ? '<span class="grade-tag grade-a">一致</span>' : ""}</div>`;
    } else if (String(fi.hex_mapping).startsWith("admin_")) {
      const lk = App.store.lookupAdminSource(fid, cprov, cpref, ccounty);
      html += `<div class="info-banner">该指标属于<b>行政统计公报空间映射</b>（非格网实测）。映射方式：<b>${U.escHtml(fi.hex_mapping)}</b></div>`;
      if (lk) {
        let shareLine = "";
        if (fi.hex_mapping !== "admin_mean_inherit" && lk.value) {
          const ratio = val !== null ? val / lk.value : null;
          shareLine = `<dt>本格分配份额</dt><dd>${ratio !== null && Number.isFinite(ratio) ? U.fmtNum(ratio * 100, 3) + "%" : "—"}（人口分摊份额 = 本格 WorldPop 人口 / 来源行政区 WorldPop 总人口，同模型口径不放大）</dd>
          <dt>守恒验算</dt><dd>${U.fmtNum(lk.value)} × ${ratio !== null ? U.fmtNum(ratio, 5) : "—"} ≈ ${val !== null ? U.fmtNum(val) : "—"} ${U.escHtml(fi.unit)}</dd>`;
        }
        html += `<dl class="kv-grid">
          <dt>来源行政区</dt><dd>${U.escHtml(lk.name || lk.adcode)}（${U.escHtml(lk.adcode)} · ${lk.levelLabel}）</dd>
          <dt>来源数据年份</dt><dd><b>${lk.year}</b> 年</dd>
          <dt>来源原值</dt><dd>${U.fmtNum(lk.value)} ${U.escHtml(fi.unit)}</dd>
          ${shareLine}
        </dl><div id="hex-evidence-slot"><div class="small-text muted">正在加载该行政区公报原文证据…</div></div>`;
      } else {
        html += `<div class="small-text">未找到该格对应的县级/地级/省级官方公报值，因此保留 <b>null</b>（未填 0）。</div>`;
      }
    } else {
      html += `<div class="small-text">来源与口径说明：${U.escHtml(fi.caliber_note || "—")}</div>`;
      if (fi.hex_mapping === "point_in_hex_max" || fi.zero_policy === "null_if_no_event") {
        html += `<div class="small-text"><span class="grade-tag grade-a">空值保护</span> 格内无记录事件时保留 null，未用 0 填充。</div>`;
      }
    }
    html += `<div class="small-text" style="overflow-wrap:anywhere"><b>口径全文：</b>${U.escHtml(fi.caliber_note || "—")}</div></div>`;

    // samples card
    let sampleHtml = '<div class="small-text muted">该格未收录带名称的设施样本摘录（不影响数值统计）。</div>';
    const smpRaw = gM("samples_json");
    if (smpRaw) {
      try {
        const obj = JSON.parse(smpRaw);
        const keys = Object.keys(obj);
        if (keys.length) {
          sampleHtml = keys.map((k) => `<div style="margin-bottom:4px"><span class="tag-pill">${U.escHtml(k)}</span> ${obj[k].map((n) => U.escHtml(n)).join("、")}</div>`).join("");
        }
      } catch (e) { /* ignore malformed sample string */ }
    }
    html += `<div class="detail-card"><h3><span>格内设施/名录摘录（真实名称）</span></h3>
      <div class="small-text muted">注：高校/行政区代表点项与 OSM POI 名称来自真实名单或众包地名，仅作位置参考，点数值以格网指标列为准。</div>${sampleHtml}</div>`;

    // Trend mini-chart card (WorldPop 4 periods + climate 7 years)
    html += `<div class="detail-card">
      <h3><span>本地块时序参考（缺年断线不补0）</span></h3>
      <div class="chip-group" id="hex-mini-series-chips">
        <button type="button" class="chip active" data-mini-series="pop">人口(2000–2024)</button>
        <button type="button" class="chip" data-mini-series="temp">气温(7代表年)</button>
        <button type="button" class="chip" data-mini-series="precip">年降水(7代表年)</button>
      </div>
      <div class="chart-wrap" style="margin-top:6px"><canvas id="hex-mini-chart" class="chart-canvas" style="height:190px"></canvas></div>
    </div>`;

    // Actions row
    html += `<div class="detail-card">
      <div class="toolbar-row" style="margin-bottom:4px">
        <button type="button" class="btn btn-small" data-action="set-cmp-a">加入对比 A</button>
        <button type="button" class="btn btn-small" data-action="set-cmp-b">加入对比 B</button>
        <button type="button" class="btn btn-small" data-action="open-compare">打开对比面板</button>
      </div>
      <div class="toolbar-row" style="margin-bottom:0">
        <button type="button" class="btn btn-small" data-action="trend-this-hex">查看此格趋势</button>
        <button type="button" class="btn btn-small" data-action="locate-selected-hex">在图上居中此格</button>
      </div>
    </div>`;

    openInspector(`${U.escHtml(hexId)} 详情`);
    U.$("#inspector-body").innerHTML = html;

    // async fill evidence meta for admin source
    const lk = String(fi.hex_mapping || "").startsWith("admin_") ? App.store.lookupAdminSource(fid, cprov, cpref, ccounty) : null;
    if (lk) {
      const levelKey = lk.level === 1 ? "prefecture" : "province";
      App.store.loadAdminMeta(levelKey).then((metaObj) => {
        const slot = U.$("#hex-evidence-slot");
        if (!slot) return;
        // Only fill if still showing same hex & field (check detail header state via selectedHex coords)
        const mEntry = metaObj[lk.adcode] && metaObj[lk.adcode][fid];
        if (!mEntry) {
          slot.innerHTML = `<div class="small-text muted">来源汇总自 MOE 名单或跨层级聚合（非单条公报正文记录），可切换原始公报字段核对。</div>`;
          return;
        }
        const ysrcWarn = (mEntry.ysrc && mEntry.ysrc !== "title" && mEntry.ysrc !== "explicit_source_year") ? `<div class="info-banner" style="margin-top:6px">年份来源警告：${U.escHtml(mEntry.ysrc)}（非标题直接年份，QA 已统计此警告）</div>` : "";
        slot.innerHTML = `<div style="margin-top:6px;display:flex;flex-direction:column;gap:5px">
          <div>来源记录质量：${qualityBadgeHtml(mEntry.g)} <span class="small-text muted">单位 ${U.escHtml(mEntry.u || "")} · SHA-256 前12位 ${U.escHtml(mEntry.sha8 || "")}</span></div>
          ${mEntry.url ? `<a class="url-link" href="${U.escHtml(mEntry.url)}" target="_blank" rel="noopener noreferrer">官方/来源原文链接（新窗口打开）↗</a>` : ""}
          <div class="snippet-box">原文证据句：${U.escHtml(mEntry.snip || "（无摘录）")}</div>
          ${ysrcWarn}
        </div>`;
      }).catch(() => {
        const slot = U.$("#hex-evidence-slot");
        if (slot) slot.innerHTML = '<div class="small-text muted">证据元数据加载失败，请稍后重试。</div>';
      });
    }

    drawHexMiniChart(blk, rowIdx, "pop");
  }

  function drawHexMiniChart(blk, rowIdx, mode) {
    const cv = U.$("#hex-mini-chart");
    if (!cv) return;
    let series = [];
    if (mode === "pop") {
      const pts = [2000, 2010, 2020, 2024].map((y) => {
        const fid = y === 2020 ? "pop_total_2020" : "pop_total_" + y;
        return [y, App.store.getCellVal(blk, rowIdx, fid)];
      });
      series = [{ name: "WorldPop 人口(万人)", unit: "万人", points: pts }];
    } else if (mode === "temp") {
      const pts = [2001, 2005, 2010, 2015, 2020, 2023, 2024].map((y) => [y, App.store.getCellVal(blk, rowIdx, `temp_${y}`)]);
      series = [{ name: "NASA 年均温(°C)", unit: "°C", points: pts }];
    } else {
      const pts = [2001, 2005, 2010, 2015, 2020, 2023, 2024].map((y) => [y, App.store.getCellVal(blk, rowIdx, `precip_${y}`)]);
      series = [{ name: "NASA 年降水(mm)", unit: "mm", points: pts }];
    }
    App.charts.drawLineChart(cv, series, { maxGapYears: mode === "pop" ? 12 : 6 });
    U.$$("[data-mini-series]").forEach((b) => b.classList.toggle("active", b.dataset.miniSeries === mode));
  }

  function showCityDetail(city) {
    S().selectedCityId = city.id;
    S().selectedHex = null;
    currentDetailTarget = { kind: "city", id: city.id, label: city.name };
    const fns = C().citiesDoc.functions || [];
    let fnBars = "";
    fns.forEach((f) => {
      const sc = city.scores[f.id];
      const widthPct = sc === null ? 0 : Math.max(0, Math.min(100, sc));
      fnBars += `<div class="func-bar-row" style="margin-bottom:5px">
        <span>${U.escHtml(f.name_zh.replace("型", ""))}</span>
        <div class="func-bar-track"><div class="func-bar-fill" style="width:${widthPct}%;background:${f.color}"></div></div>
        <span style="text-align:right;font-variant-numeric:tabular-nums">${sc === null ? "null" : U.fmtNum(sc, 1)}</span>
      </div>`;
    });

    const pfDetail = city.detail[city.primary_function];
    let compRows = "";
    if (pfDetail) {
      compRows = pfDetail.components.map((c) => {
        const im = App.store.getIndMeta(c.indicator) || { name_zh: c.indicator, unit: "" };
        return `<tr><td>${U.escHtml(im.name_zh || c.indicator)}</td><td>${c.x === null ? "null" : U.fmtNum(c.x)} ${U.escHtml(im.unit || "")}</td><td>${c.norm_score === null ? "—" : U.fmtNum(c.norm_score, 1)}</td><td>${U.fmtNum(c.weight, 2)}</td></tr>`;
      }).join("");
    }

    const html = `
      <div class="detail-card">
        <h3><span>${U.escHtml(city.name)}</span><span class="tag-pill">城市档案</span></h3>
        <div class="small-text muted">英文/NE原名：${U.escHtml(city.name_en || "—")}</div>
        <dl class="kv-grid">
          <dt>行政归属</dt><dd>${U.escHtml([city.prov_name, city.pref_name !== city.prov_name ? city.pref_name : "", city.county_name].filter(Boolean).join(" / ") || "—")}</dd>
          <dt>经纬度</dt><dd>${Number(city.lon).toFixed(4)}°E, ${Number(city.lat).toFixed(4)}°N</dd>
          <dt>城市等级标签</dt><dd><b>${U.escHtml(city.tier_label)}</b></dd>
          <dt>NE 原始分类字段</dt><dd><code>${U.escHtml(city.featurecla)}</code>（制图库字段，主权归属以中国区划面为准）</dd>
          <dt>NE pop_max 参考</dt><dd>${city.pop_max !== null ? U.fmtNum(city.pop_max, 0) + "（NE估计人口，基准年不一，非普查口径）" : "—"}</dd>
          ${city.region_note ? `<dt>范围口径提示</dt><dd><span class="grade-tag grade-c">${U.escHtml(city.region_note)}</span></dd>` : ""}
        </dl>
      </div>

      <div class="detail-card">
        <h3><span>功能定位判定</span></h3>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <span class="tag-pill" style="border-color:${city.primary_color}">主导：${U.escHtml(city.primary_function_name)}${city.primary_score !== null ? " (" + U.fmtNum(city.primary_score, 1) + ")" : ""}</span>
          ${city.secondary_function_name ? `<span class="tag-pill">次主导：${U.escHtml(city.secondary_function_name)}</span>` : ""}
        </div>
        <div class="small-text muted">所有分项均基于城市所在六边形（${U.escHtml(pfDetail ? pfDetail.grid_level_used : "L12")}）的纯空间实测指标计算，不用行政公报均值平涂。</div>
        ${fnBars}
        <button type="button" class="btn btn-small" data-action="fly-to-city" data-city-id="${U.escHtml(city.id)}">在地图上居中此城市</button>
      </div>

      <div class="detail-card">
        <h3><span>主导功能公式明细</span></h3>
        <div class="small-text">分项得分 = Σw·N(x)/Σw（可用权重完整度 ${pfDetail ? U.fmtNum(pfDetail.completeness * 100, 0) : "—"}%）；得分最高且 ≥20 判为主导功能。</div>
        <div style="overflow-x:auto"><table class="formula-comp-table">
          <thead><tr><th>成分指标</th><th>格上值x</th><th>N(x)</th><th>权重</th></tr></thead>
          <tbody>${compRows}</tbody>
        </table></div>
      </div>

      <div class="detail-card">
        <div class="toolbar-row" style="margin-bottom:0">
          <button type="button" class="btn btn-small" data-action="set-cmp-a">加入对比 A</button>
          <button type="button" class="btn btn-small" data-action="set-cmp-b">加入对比 B</button>
          <button type="button" class="btn btn-small" data-action="open-compare">打开对比面板</button>
        </div>
      </div>`;
    openInspector(`${U.escHtml(city.name)} · 城市档案`);
    U.$("#inspector-body").innerHTML = html;
    App.map.requestRender();
  }

  async function showAdminDetail(level, adcode) {
    const levelLabel = level === "province" ? "省级" : level === "prefecture" ? "地级" : "县级";
    openInspector(`正在加载${levelLabel}档案…`);
    await App.store.loadAdminTable(level);
    const row = App.store.findAdminRow(level, adcode);
    if (!row) {
      U.$("#inspector-body").innerHTML = `<div class="info-banner danger">未找到编码 ${U.escHtml(adcode)} 的${levelLabel}记录。</div>`;
      return;
    }
    S().selectedAdmin = { level, adcode: row.adcode, name: row.name };
    currentDetailTarget = { kind: "admin", level, adcode: row.adcode, label: row.name };
    App.store.loadGeo("geo/prefectures_alb.json").then(() => App.map.requestRender()).catch(() => {});

    const topInds = ["pop_total", "gdp", "gdp_per_capita", "income_per_capita", "urbanization_rate", "fiscal_revenue", "rd_intensity", "grain_output", "hospital_beds", "university_count", "wp_pop_2020_wan", "area_km2_geom", "moe_univ_count"].filter((k) => row.v[k] !== undefined && row.v[k] !== null);
    const meta = level !== "county" ? await App.store.loadAdminMeta(level) : {};

    const cards = topInds.slice(0, 12).map((k) => {
      const cd = (C().cache && null) || null;
      const def = (App.store.getAdminTable(level).col_defs || {})[k] || { name_zh: k, unit: "" };
      const val = row.v[k];
      const yr = row.y[k];
      const mEntry = meta[row.adcode] && meta[row.adcode][k];
      return `<tr>
        <td class="col-name">${U.escHtml(def.name_zh || k)}${def.kind !== "official_stats" ? `<br><span class="grade-tag ${def.kind === "ref" ? "grade-c" : "grade-b"}">${def.kind === "ref" ? "上级参考" : "空间指标"}</span>` : `<br><span class="grade-tag grade-a">公报</span>`}</td>
        <td style="font-weight:700">${U.fmtNum(val)}</td>
        <td class="col-name">${yr ? yr + "年" : "—"}</td>
      </tr>`;
    }).join("");

    // evidence snippets for top 4 official indicators with urls
    let evidHtml = "";
    if (meta[row.adcode]) {
      const entries = Object.values(meta[row.adcode]).slice(0, 6);
      evidHtml = entries.map((e) => `<div class="snippet-box" style="margin-bottom:5px">${e.url ? `<a class="url-link" href="${U.escHtml(e.url)}" target="_blank" rel="noopener noreferrer">来源链接 ↗</a><br>` : ""}${U.escHtml(e.snip || "")}</div>`).join("");
    }

    const html = `
      ${row.scope_note ? `<div class="info-banner">${U.escHtml(row.scope_note)}</div>` : ""}
      <div class="detail-card">
        <h3><span>${U.escHtml(row.name)}</span><span class="tag-pill">${levelLabel} · ${U.escHtml(row.adcode)}</span></h3>
        <dl class="kv-grid">
          <dt>所属省级</dt><dd>${U.escHtml(row.prov_name || (level === "province" ? row.name : "—"))}</dd>
          <dt>所属地级</dt><dd>${U.escHtml(row.pref_name || "（直辖市/省直辖或无地级码）")}</dd>
          <dt>公报覆盖指标数</dt><dd>${row.v.official_coverage_n || 0} 项（未披露项保留 null 不填 0）</dd>
          ${row.boundary_note ? `<dt>边界说明</dt><dd>${U.escHtml(row.boundary_note)}</dd>` : ""}
        </dl>
        <div class="toolbar-row" style="margin-bottom:0">
          <button type="button" class="btn btn-small" data-action="locate-admin" data-level="${level}" data-adcode="${U.escHtml(row.adcode)}">定位并高亮边界</button>
          <button type="button" class="btn btn-small" data-action="trend-this-admin" data-level="${level}" data-adcode="${U.escHtml(row.adcode)}" data-name="${U.escHtml(row.name)}">历年趋势</button>
          <button type="button" class="btn btn-small" data-action="filter-table-admin" data-level="${level}" data-adcode="${U.escHtml(row.adcode)}">在统计表中查看</button>
        </div>
      </div>

      <div class="detail-card">
        <h3><span>主要指标（含口径与年份）</span></h3>
        <div style="overflow-x:auto"><table class="data-table">
          <thead><tr><th class="col-name">指标（口径）</th><th>值</th><th class="col-name">年份</th></tr></thead>
          <tbody>${cards || '<tr><td colspan="3">本层级官方公报指标未机读覆盖，上方空间列仍有真实数值可查看。</td></tr>'}</tbody>
        </table></div>
      </div>
      ${evidHtml ? `<div class="detail-card"><h3><span>官方来源证据摘录</span></h3>${evidHtml}</div>` : ""}
      <div class="detail-card">
        <div class="toolbar-row" style="margin-bottom:0">
          <button type="button" class="btn btn-small" data-action="set-cmp-a">加入对比 A</button>
          <button type="button" class="btn btn-small" data-action="set-cmp-b">加入对比 B</button>
          <button type="button" class="btn btn-small" data-action="open-compare">打开对比面板</button>
        </div>
      </div>`;
    U.$("#inspector-body").innerHTML = html;
    App.map.requestRender();
  }

  async function locateAdminOnMap(level, adcode) {
    S().selectedAdmin = { level, adcode: String(adcode), name: App.store.codeToName(adcode) };
    // Determine center from searchIndex entry (same adcode) or GeoJSON bounds
    let x = null, y = null, span = null;
    const hit = (C().searchIndex || []).find((it) => it.adcode === String(adcode));
    if (hit) { x = hit.x; y = hit.y; }
    const levelKey = level === "province" ? "province" : level === "prefecture" ? "prefecture" : "county";
    if (levelKey === "province") {
      await App.store.loadGeo("geo/provinces_alb.json");
    } else if (levelKey === "prefecture") {
      await App.store.loadGeo("geo/prefectures_alb.json");
    }
    // Use province bounds from geo for scale fit
    let scaleTarget = levelKey === "province" ? 0.0009 : levelKey === "prefecture" ? 0.0022 : 0.005;
    const gUrl = levelKey === "province" ? "geo/provinces_alb.json" : levelKey === "prefecture" ? "geo/prefectures_alb.json" : null;
    if (gUrl) {
      const g = C().geo.get(gUrl);
      if (g) {
        const f = g.features.find((ft) => String(ft.properties.adcode) === String(adcode));
        if (f) {
          let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
          const walk = (arr) => {
            if (typeof arr[0] === "number") {
              minX = Math.min(minX, arr[0]); maxX = Math.max(maxX, arr[0]);
              minY = Math.min(minY, arr[1]); maxY = Math.max(maxY, arr[1]);
            } else arr.forEach(walk);
          };
          walk(f.geometry.coordinates);
          x = (minX + maxX) / 2; y = (minY + maxY) / 2;
          const wrap = App.util.$("#map-canvas").parentElement.getBoundingClientRect();
          scaleTarget = Math.min(wrap.width / (maxX - minX), wrap.height / (maxY - minY)) * 0.7;
        }
      }
    }
    if (levelKey === "county") {
      const pc = String(adcode).slice(0, 2) + "0000";
      const cg = await App.store.loadGeo(`geo/counties_alb/${pc}.json`).catch(() => null);
      if (cg) {
        const f = cg.features.find((ft) => String(ft.properties.adcode) === String(adcode));
        if (f) {
          let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
          const walk = (arr) => {
            if (typeof arr[0] === "number") {
              minX = Math.min(minX, arr[0]); maxX = Math.max(maxX, arr[0]);
              minY = Math.min(minY, arr[1]); maxY = Math.max(maxY, arr[1]);
            } else arr.forEach(walk);
          };
          walk(f.geometry.coordinates);
          x = (minX + maxX) / 2; y = (minY + maxY) / 2;
          const wrap = App.util.$("#map-canvas").parentElement.getBoundingClientRect();
          scaleTarget = Math.min(wrap.width / (maxX - minX), wrap.height / (maxY - minY)) * 0.7;
        }
      }
    }
    if (x !== null && y !== null) App.map.flyTo(x, y, scaleTarget || 0.001);
    App.map.requestRender();
  }

  // ---------------- Generic Modal Host ----------------

  function openModalShell(titleText, tabs, activeTab, kind) {
    ui.modalKind = kind;
    if (U.$("#modal-host").hidden) {
      lastFocusedBeforeModal = document.activeElement;
    }
    U.$("#modal-host").hidden = false;
    U.$("#modal-title").textContent = titleText;
    const tabsEl = U.$("#modal-tabs");
    const card = U.$("#modal-host .modal-card");
    if (tabs && tabs.length > 1) {
      card.classList.remove("no-tabs");
      tabsEl.hidden = false;
      tabsEl.innerHTML = tabs.map((t) => `<button type="button" class="modal-tab${t.id === activeTab ? " active" : ""}" role="tab" aria-selected="${t.id === activeTab}" data-modal-tab="${U.escHtml(t.id)}">${U.escHtml(t.label)}</button>`).join("");
    } else {
      card.classList.add("no-tabs");
      tabsEl.hidden = true;
      tabsEl.innerHTML = "";
    }
    U.$("#modal-body").innerHTML = '<div class="info-banner">正在加载面板数据…</div>';
    const closeBtn = U.$('#modal-host [data-action="close-modal"]');
    if (closeBtn) closeBtn.focus({ preventScroll: true });
  }

  function setModalTabActive(tabId) {
    U.$$(".modal-tab").forEach((b) => {
      const on = b.dataset.modalTab === tabId;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
    });
  }

  function closeModal() {
    U.$("#modal-host").hidden = true;
    ui.modalKind = null;
    App.util.hideTooltip();
    if (lastFocusedBeforeModal && typeof lastFocusedBeforeModal.focus === "function") {
      lastFocusedBeforeModal.focus({ preventScroll: true });
    }
    lastFocusedBeforeModal = null;
  }

  // ---------------- Province / Prefecture / County Table Panel ----------------

  async function openTable(level) {
    const lv = level || ui.table.level || "province";
    ui.table.level = lv;
    openModalShell("省 · 市 · 县 三级统计表", [
      { id: "province", label: "省级（34，含港澳台口径说明）" },
      { id: "prefecture", label: "地级（333）" },
      { id: "county", label: "县级等价视图（2,850）" },
    ], lv, "table");
    setModalTabActive(lv);
    await App.store.loadAdminTable(lv);
    await App.store.loadAdminMeta(lv).catch(() => {});
    const pkg = App.store.getAdminTable(lv);
    if (!ui.table.cols.length || ui.table._levelForCols !== lv) {
      ui.table.cols = COMMON_DEFAULT_TABLE_COLS[lv].filter((k) => pkg.used_indicator_ids.includes(k));
      if (!ui.table.cols.length) ui.table.cols = pkg.used_indicator_ids.slice(0, 8);
      ui.table._levelForCols = lv;
    }
    ui.table.page = 1;
    renderTablePanel();
  }

  function getFilteredTableRows(pkg) {
    const q = ui.table.filter.trim().toLowerCase();
    let rows = pkg.rows;
    if (q) {
      rows = rows.filter((r) =>
        r.name.toLowerCase().includes(q) ||
        String(r.adcode).includes(q) ||
        (r.prov_name || "").toLowerCase().includes(q) ||
        (r.pref_name || "").toLowerCase().includes(q)
      );
    }
    if (ui.table.sortCol) {
      const col = ui.table.sortCol;
      const dir = ui.table.sortDir;
      rows = rows.slice().sort((a, b) => {
        const av = a.v[col], bv = b.v[col];
        const an = av === null || av === undefined || Number.isNaN(Number(av));
        const bn = bv === null || bv === undefined || Number.isNaN(Number(bv));
        if (an && bn) return 0;
        if (an) return 1;  // null always at bottom regardless of sort direction
        if (bn) return -1;
        return (Number(av) - Number(bv)) * dir;
      });
    }
    return rows;
  }

  function renderTablePanel() {
    const lv = ui.table.level;
    const pkg = App.store.getAdminTable(lv);
    if (!pkg) return;
    const cols = ui.table.cols.filter((c) => pkg.col_defs[c]);
    const levelLabel = lv === "province" ? "省级" : lv === "prefecture" ? "地级" : "县级";

    const scopeNote = lv === "county"
      ? '<div class="info-banner">口径必读：本工程未获取全国可机读的官方县级 GDP 全量数据，<b>绝不编造县级 GDP</b>。县表提供真实区划面积、WorldPop 县级人口（模型口径，4 期）、教育部直接县码高校数（无直接县码不填 0），以及明确标为“参考”的所属地级市公报指标（不是本县值！）。null 显示“—”且排序永远排末尾。</div>'
      : `<div class="info-banner">口径提示：官方公报列均为对应行政区最新可得代表值（单元格下标为数据年份，悬停列头查看口径与质量说明）。省级表 31 个大陆省公报覆盖全面，港澳台因不在大陆公报范围内保留 null；地级表 333 个中有官方公报代表值的行政单位覆盖数以列表为准，未机读覆盖者显示“—”但空间列（WorldPop 人口等）仍有真实值。</div>`;

    const colPicker = cols.map((c) => {
      const def = pkg.col_defs[c];
      return `<span class="chip">${U.escHtml(def.name_zh)} <button type="button" class="btn btn-ghost btn-xs" data-action="remove-table-col" data-col="${U.escHtml(c)}" aria-label="移除列 ${U.escHtml(def.name_zh)}">×</button></span>`;
    }).join("");

    const availOpts = pkg.used_indicator_ids
      .filter((id) => !cols.includes(id) && pkg.col_defs[id])
      .map((id) => `<option value="${U.escHtml(id)}">${U.escHtml(pkg.col_defs[id].name_zh)} (${U.escHtml(pkg.col_defs[id].unit || "")})</option>`)
      .join("");

    const rowsAll = getFilteredTableRows(pkg);
    const totalPages = Math.max(1, Math.ceil(rowsAll.length / ui.table.pageSize));
    if (ui.table.page > totalPages) ui.table.page = totalPages;
    const start = (ui.table.page - 1) * ui.table.pageSize;
    const pageRows = rowsAll.slice(start, start + ui.table.pageSize);

    const thBase = (key, label, cls, tip) => {
      const arrow = ui.table.sortCol === key ? (ui.table.sortDir === 1 ? " ▲" : " ▼") : " ↕";
      return `<th class="${cls || ""}" data-sort-col="${U.escHtml(key)}" title="${U.escHtml((tip || "点击排序（null 排最后）"))}">${U.escHtml(label)}<span style="font-weight:400">${arrow}</span></th>`;
    };

    let thead = `<tr>${thBase("name", "名称", "col-name", "按名称排序")}${thBase("adcode", "区划码", "col-name", "按编码排序")}`;
    if (lv !== "province") thead += `<th class="no-sort col-name">所属省</th>`;
    if (lv === "county") thead += `<th class="no-sort col-name">所属市/归属</th>`;
    cols.forEach((c) => {
      const d = pkg.col_defs[c];
      thead += thBase(c, `${d.name_zh}${d.unit ? "(" + d.unit + ")" : ""}`, "", `${d.desc || ""} | 点击排序`);
    });
    thead += `<th class="no-sort">操作</th></tr>`;

    let tbody = "";
    for (const r of pageRows) {
      const sortName = r.name;
      tbody += `<tr><td class="col-name" style="font-weight:600">${U.escHtml(r.name)}${r.scope_note ? `<span class="grade-tag grade-c" style="margin-left:4px" title="${U.escHtml(r.scope_note)}">口径特殊</span>` : ""}</td><td class="col-name">${U.escHtml(r.adcode)}</td>`;
      if (lv !== "province") tbody += `<td class="col-name">${U.escHtml(r.prov_name || "—")}</td>`;
      if (lv === "county") tbody += `<td class="col-name">${U.escHtml(r.pref_name || r.prov_name || "—")}</td>`;
      cols.forEach((c) => {
        const v = r.v[c];
        const yr = r.y[c];
        if (v === null || v === undefined) {
          tbody += '<td class="null-cell">—</td>';
        } else {
          tbody += `<td title="${U.escHtml(pkg.col_defs[c] ? pkg.col_defs[c].desc || "" : "")}">${U.fmtNum(v)}${ui.table.showYears && yr ? `<span class="sub-year">${yr}</span>` : ""}</td>`;
        }
      });
      tbody += `<td><button type="button" class="btn btn-xs" data-action="table-row-detail" data-level="${lv}" data-adcode="${U.escHtml(r.adcode)}" title="查看详情并定位">详情/定位</button></td></tr>`;
    }

    U.$("#modal-body").innerHTML = `
      ${scopeNote}
      <div class="toolbar-row">
        <input type="search" id="table-filter-input" aria-label="筛选行政区名称或编码" placeholder="按名称、编码、所属省/市筛选…" value="${U.escHtml(ui.table.filter)}" style="min-width:240px">
        <label class="toggle-item" style="min-height:28px"><input type="checkbox" id="table-show-years-cb" ${ui.table.showYears ? "checked" : ""}> 显示年份</label>
        <select id="table-add-col-select" class="input-select" style="width:auto;max-width:260px"><option value="">+ 添加指标列…</option>${availOpts}</select>
        <button type="button" class="btn btn-small" data-action="reset-table-cols">重置默认列</button>
        <button type="button" class="btn btn-gold btn-small" data-action="export-table-csv">导出 CSV（全部 ${U.fmtNum(rowsAll.length, 0)} 条筛选结果）</button>
      </div>
      <div id="table-active-chips" class="chip-group" style="margin-bottom:8px">${colPicker}</div>
      <div id="table-result-meta" class="small-text muted" style="margin-bottom:6px">共 ${U.fmtNum(rowsAll.length, 0)} 条匹配记录（全表 ${U.fmtNum(pkg.count, 0)} 条；null 未以 0 填充）</div>
      <div class="table-scroll" id="table-scroll-box"><table class="data-table"><thead>${thead}</thead><tbody>${tbody || `<tr><td class="col-name" colspan="${cols.length + 6}">无匹配记录，请调整筛选词</td></tr>`}</tbody></table></div>
      <div class="pager-row">
        <span>第 ${ui.table.page} / ${totalPages} 页</span>
        <label for="table-page-size">每页</label>
        <select id="table-page-size" class="mini-select">
          ${[25, 50, 100, 200].map((n) => `<option value="${n}"${ui.table.pageSize === n ? " selected" : ""}>${n} 条</option>`).join("")}
        </select>
        <button type="button" class="btn btn-small" data-action="table-prev-page" ${ui.table.page <= 1 ? "disabled" : ""}>上一页</button>
        <button type="button" class="btn btn-small" data-action="table-next-page" ${ui.table.page >= totalPages ? "disabled" : ""}>下一页</button>
      </div>`;

    // bind local non-destructive listeners for input/select
    const fi = U.$("#table-filter-input");
    fi.addEventListener("input", U.debounce(() => {
      ui.table.filter = fi.value;
      ui.table.page = 1;
      // preserve focus & caret in input: only update chips/meta/tbody region by re-rendering and restoring input value & focus
      const pos = fi.selectionStart;
      renderTablePanel();
      const nf = U.$("#table-filter-input");
      nf.focus({ preventScroll: true });
      try { nf.setSelectionRange(pos, pos); } catch (e) {}
    }, 220));
    U.$("#table-show-years-cb").addEventListener("change", (ev) => { ui.table.showYears = ev.target.checked; renderTablePanel(); });
    U.$("#table-add-col-select").addEventListener("change", (ev) => {
      const v = ev.target.value;
      if (v && !ui.table.cols.includes(v)) { ui.table.cols.push(v); renderTablePanel(); }
    });
    U.$("#table-page-size").addEventListener("change", (ev) => { ui.table.pageSize = Number(ev.target.value) || 50; ui.table.page = 1; renderTablePanel(); });
    U.$$("th[data-sort-col]", U.$("#table-scroll-box")).forEach((th) => {
      th.style.cursor = "pointer";
      th.addEventListener("click", () => {
        const col = th.dataset.sortCol;
        if (ui.table.sortCol !== col) { ui.table.sortCol = col; ui.table.sortDir = 1; }
        else if (ui.table.sortDir === 1) ui.table.sortDir = -1;
        else { ui.table.sortCol = null; ui.table.sortDir = 1; }
        renderTablePanel();
      });
    });
  }

  function exportTableCSV() {
    const lv = ui.table.level;
    const pkg = App.store.getAdminTable(lv);
    const cols = ui.table.cols.filter((c) => pkg.col_defs[c]);
    const rowsAll = getFilteredTableRows(pkg);
    const headers = ["名称", "行政区划代码", "所属省", "所属地"];
    cols.forEach((c) => {
      const d = pkg.col_defs[c];
      headers.push(`${d.name_zh}(${d.unit || ""})`);
      headers.push(`${d.name_zh}_数据年份`);
    });
    const outRows = rowsAll.map((r) => {
      const arr = [r.name, r.adcode, r.prov_name || (lv === "province" ? r.name : ""), r.pref_name || ""];
      cols.forEach((c) => {
        const v = r.v[c];
        arr.push(v === null || v === undefined ? "" : v);  // null -> empty string, NEVER 0
        arr.push(r.y[c] || "");
      });
      return arr;
    });
    U.downloadCSV(`china_civ_atlas_${lv}_${rowsAll.length}rows.csv`, headers, outRows);
    U.toast(`已导出 ${U.fmtNum(rowsAll.length, 0)} 条记录 CSV（缺失为空字符串而非0）`);
  }

  // ---------------- Comparison Panel (A vs B) ----------------

  function makeAdminDesc(level, adcode, name) {
    return { kind: "admin", level, adcode: String(adcode), name: name || App.store.codeToName(adcode) || String(adcode) };
  }

  function descToCode(d) {
    if (!d) return "";
    if (d.kind === "admin") return `admin|${d.level}|${d.adcode}`;
    if (d.kind === "city") return `city|${d.id}`;
    if (d.kind === "hex") return `hex|${d.tag}|${Math.round(d.cx)}|${Math.round(d.cy)}`;
    if (d.kind === "national") return "national|CN";
    return "";
  }

  function codeToDesc(s) {
    if (!s) return null;
    const parts = String(s).split("|");
    if (parts[0] === "national") return { kind: "national", id: "CN", name: "全国" };
    if (parts[0] === "admin" && parts.length >= 3) {
      return makeAdminDesc(parts[1], parts[2], App.store.codeToName(parts[2]) || parts[2]);
    }
    if (parts[0] === "city" && parts[1]) {
      const c = C().cityById.get(parts[1]);
      return { kind: "city", id: parts[1], name: c ? c.name : parts[1] };
    }
    if (parts[0] === "hex" && parts.length >= 4) {
      const cx = Number(parts[2]), cy = Number(parts[3]);
      if (Number.isFinite(cx) && Number.isFinite(cy)) {
        return { kind: "hex", tag: parts[1], cx, cy, name: `${parts[1]}格 (${Math.round(cx / 1000)}km, ${Math.round(cy / 1000)}km)` };
      }
    }
    return null;
  }

  function currentDetailDescriptor() {
    if (!currentDetailTarget) return null;
    if (currentDetailTarget.kind === "admin") return makeAdminDesc(currentDetailTarget.level, currentDetailTarget.adcode, currentDetailTarget.label);
    if (currentDetailTarget.kind === "city") return { kind: "city", id: currentDetailTarget.id, name: currentDetailTarget.label };
    if (currentDetailTarget.kind === "hex" && currentDetailTarget.ref) {
      return { kind: "hex", tag: currentDetailTarget.ref.tag, cx: currentDetailTarget.ref.cx, cy: currentDetailTarget.ref.cy, name: currentDetailTarget.label || "选中格网" };
    }
    if (S().selectedHex) {
      return { kind: "hex", tag: S().selectedHex.tag, cx: S().selectedHex.cx, cy: S().selectedHex.cy, name: "当前选中格网" };
    }
    return null;
  }

  async function ensureDescData(d) {
    if (!d) return;
    if (d.kind === "admin") {
      await App.store.loadAdminTable(d.level);
    } else if (d.kind === "national") {
      await App.store.loadNationalSeries();
    } else if (d.kind === "hex") {
      if (d.tag === "L25") return;
      await new Promise((resolve) => {
        let tries = 0;
        const timer = setInterval(() => {
          tries++;
          const r = findHexBlockForCoords(d.tag, d.cx, d.cy);
          if ((r.blk && Math.hypot(r.blk.c[r.i][0] - d.cx, r.blk.c[r.i][1] - d.cy) < 300) || tries > 25) {
            clearInterval(timer); resolve();
          }
        }, 180);
        findHexBlockForCoords(d.tag, d.cx, d.cy);
      });
    }
  }

  function resolveCmpValue(desc, indId) {
    if (!desc) return { val: null, year: null, unit: "", note: "未选择对象" };
    if (desc.kind === "admin") {
      const row = App.store.findAdminRow(desc.level, desc.adcode);
      const pkg = App.store.getAdminTable(desc.level);
      if (!row || !pkg) return { val: null, year: null, unit: "", note: "数据未加载" };
      const def = pkg.col_defs[indId];
      if (!def) {
        return { val: null, year: null, unit: "", note: "该层级无此项（综合指数/城市专属指标仅格网或城市层提供）" };
      }
      const v = row.v[indId];
      const val = (v === null || v === undefined) ? null : Number(v);
      const unit = def.unit || "";
      let note = def.kind === "official_stats" ? "官方公报/名录" : def.kind === "ref" ? "所属上级参考口径" : "空间模型/几何指标";
      if (desc.level === "county" && def.kind === "official_stats" && val === null) note = "无县级公报值（未编造）";
      return { val: Number.isFinite(val) ? val : null, year: row.y[indId] || (indId.startsWith("wp_pop_") ? Number(indId.match(/(\d{4})/)?.[1]) || null : null), unit, note };
    }
    if (desc.kind === "national") {
      const ns = C().nationalSeries || {};
      const e = ns[indId];
      if (!e || !e.points || !e.points.length) return { val: null, year: null, unit: "", note: "全国公报无该指标序列" };
      const last = e.points[e.points.length - 1];
      return { val: last.value, year: last.year, unit: e.unit || last.unit || "", note: "全国公报最新值" };
    }
    if (desc.kind === "city") {
      const c = C().cityById.get(desc.id);
      if (!c) return { val: null, year: null, unit: "", note: "城市不存在" };
      if (indId === "city_pop_max") return { val: c.pop_max, year: null, unit: "人(NE估计)", note: "NE pop_max 估计人口（非普查）" };
      if (indId in c.scores) {
        const fnCfg = (C().citiesDoc.functions || []).find((f) => f.id === indId);
        return { val: c.scores[indId], year: null, unit: "分", note: fnCfg ? `城市功能分项：${fnCfg.name_zh}` : "城市功能分项" };
      }
      // otherwise value on hex L25 containing city center
      const blk = { tag: "L25", c: C().hexL25.c, m: C().hexL25.m, v: C().hexL25.v };
      let bestI = -1, bd = Infinity;
      for (let i = 0; i < blk.c.length; i++) {
        const d = Math.hypot(blk.c[i][0] - c.x, blk.c[i][1] - c.y);
        if (d < bd) { bd = d; bestI = i; }
      }
      const val = bestI >= 0 ? App.store.getCellVal(blk, bestI, indId) : null;
      const im = App.store.getIndMeta(indId);
      return { val, year: null, unit: im ? im.unit : "", note: "城市所在 25km 格网值（非市域行政统计）" };
    }
    if (desc.kind === "hex") {
      const res = findHexBlockForCoords(desc.tag, desc.cx, desc.cy);
      if (!res.blk) return { val: null, year: null, unit: "", note: "格网分块未加载完成" };
      const blk = res.blk, i = res.i;
      const val = App.store.getCellVal(blk, i, indId);
      const mRow = blk.m[i];
      const gM = (k) => App.store.getRowMeta(mRow, k);
      const lk = App.store.lookupAdminSource(indId, gM("center_prov_code"), gM("center_pref_code"), gM("center_county_code"));
      const im = App.store.getIndMeta(indId);
      const fi = App.store.getFieldInfo(indId);
      let unit = fi.unit || "";
      let yr = lk ? lk.year : (indId.indexOf("pop_total_") === 0 ? Number(indId.split("_").pop()) : (indId === "pop_total" ? 2020 : null));
      let note = lk ? `格网映射(源自${lk.levelLabel} ${lk.year})` : (fi.kind === "composite" ? "格网综合指数" : "格网空间/栅格指标");
      return { val, year: yr, unit, note };
    }
    return { val: null, year: null, unit: "", note: "" };
  }

  async function openCompare() {
    // Seed from current detail if B/A empty
    const cur = currentDetailDescriptor();
    if (cur) {
      if (!S().compareA) S().compareA = cur;
      else if (!S().compareB) S().compareB = cur;
    }
    await ensureDescData(S().compareA);
    await ensureDescData(S().compareB);
    openModalShell("双地区 / 多层级对象对比分析", null, null, "compare");
    renderComparePanel();
  }

  function cmpDescLabel(d) {
    if (!d) return "（未选择，请在下方搜索选择或从地图详情加入）";
    if (d.kind === "admin") return `${d.name}（${d.level === "province" ? "省级" : d.level === "prefecture" ? "地级" : "县级"} ${d.adcode}）`;
    if (d.kind === "city") return `${d.name}（城市档案点）`;
    if (d.kind === "national") return "全国（公报全国口径）";
    if (d.kind === "hex") return `${d.name}（${d.tag} 六边形格网）`;
    return "对象";
  }

  function renderComparePanel() {
    const a = S().compareA, b = S().compareB;
    const rowsHtml = ui.compare.inds.map((indId) => {
      const ra = resolveCmpValue(a, indId);
      const rb = resolveCmpValue(b, indId);
      const fi = App.store.getFieldInfo(indId);
      const label = fi ? fi.name_zh : indId;
      const unit = ra.unit || rb.unit || (fi ? fi.unit : "") || "";
      const diff = (ra.val !== null && rb.val !== null) ? (rb.val - ra.val) : null;
      const ratio = (ra.val !== null && rb.val !== null && ra.val !== 0) ? (rb.val / ra.val) : null;
      return `<tr>
        <td class="col-name">${U.escHtml(label)}<br><span class="muted">${U.escHtml(unit)}</span></td>
        <td>${ra.val === null ? "—" : U.fmtNum(ra.val)}${ra.year ? `<span class="sub-year">${ra.year}年</span>` : ""}<span class="sub-year">${U.escHtml(ra.note || "")}</span></td>
        <td>${rb.val === null ? "—" : U.fmtNum(rb.val)}${rb.year ? `<span class="sub-year">${rb.year}年</span>` : ""}<span class="sub-year">${U.escHtml(rb.note || "")}</span></td>
        <td>${diff === null ? "—" : (diff >= 0 ? "+" : "") + U.fmtNum(diff)}</td>
        <td>${ratio === null ? "—" : U.fmtNum(ratio, 3)}</td>
        <td><button type="button" class="btn btn-ghost btn-xs" data-action="remove-cmp-ind" data-ind="${U.escHtml(indId)}" aria-label="移除对比指标 ${U.escHtml(label)}">×</button></td>
      </tr>`;
    }).join("");

    const optsInds = [];
    C().meta.indicators.forEach((x) => { if (!ui.compare.inds.includes(x.id)) optsInds.push(`<option value="${U.escHtml(x.id)}">${U.escHtml(x.name_zh)} (${U.escHtml(x.unit || "")})</option>`); });
    C().meta.composites.forEach((c) => { if (!ui.compare.inds.includes(c.id)) optsInds.push(`<option value="${U.escHtml(c.id)}">${U.escHtml(c.name_zh)}（综合指数）</option>`); });
    (C().citiesDoc?.functions || []).forEach((f) => { if (!ui.compare.inds.includes(f.id)) optsInds.push(`<option value="${f.id}">城市分项：${U.escHtml(f.name_zh)}</option>`); });

    U.$("#modal-body").innerHTML = `
      <div class="info-banner">对比原则：A 与 B 可以跨省、市、县、城市点或六边形格。<b>每一行下方注明该指标对当前对象采用的口径与年份</b>（例如城市点对比人口公报列无值时显示 —，而“所在格网值”口径会明确标出），绝不把上级统计伪装成下级数据；缺失值（null）不参与差值/比值计算。</div>
      <div class="toolbar-row" style="margin-top:10px">
        <strong style="color:var(--info)">A：${U.escHtml(cmpDescLabel(a))}</strong>
        <strong style="color:var(--accent)">B：${U.escHtml(cmpDescLabel(b))}</strong>
        <button type="button" class="btn btn-small" data-action="swap-cmp">交换 A ↔ B</button>
        <button type="button" class="btn btn-small" data-action="add-current-to-cmp-a">当前详情→A</button>
        <button type="button" class="btn btn-small" data-action="add-current-to-cmp-b">当前详情→B</button>
        <button type="button" class="btn btn-gold btn-small" data-action="export-cmp-csv">导出对比 CSV</button>
      </div>
      <div class="toolbar-row">
        <input type="search" id="cmp-target-search" aria-label="搜索要对比的地区或城市" placeholder="搜索省/市/县/城市后点“设为A”或“设为B”…" style="min-width:280px">
        <select id="cmp-preset-select" class="input-select" style="width:auto">
          <option value="national|CN">全国（公报全国口径）</option>
          ${Array.from(C().provNames.entries()).sort((x, y) => x[0].localeCompare(y[0])).map(([code, nm]) => `<option value="admin|province|${code}">${U.escHtml(nm)}</option>`).join("")}
        </select>
      </div>
      <div id="cmp-search-results" class="chip-group" style="margin-bottom:10px"></div>
      <div class="toolbar-row">
        <select id="cmp-add-ind-select" class="input-select" style="width:auto;max-width:320px"><option value="">+ 添加对比指标…</option>${optsInds.join("")}</select>
      </div>
      <div class="table-scroll" style="max-height:380px">
        <table class="data-table">
          <thead><tr><th class="col-name">指标 / 单位</th><th>A 值（年份/口径）</th><th>B 值（年份/口径）</th><th>B − A</th><th>B / A</th><th>移除</th></tr></thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
      <h3 style="color:var(--accent-strong);font-family:var(--font-serif);margin:12px 0 4px">对比条形图（各组内按两者最大值归一化条长，标注真实数值）</h3>
      <div class="chart-wrap"><canvas id="cmp-bars-canvas" class="chart-canvas" style="height:420px"></canvas></div>`;

    const searchInp = U.$("#cmp-target-search");
    const updateResults = () => {
      const q = searchInp.value.trim().toLowerCase();
      const box = U.$("#cmp-search-results");
      if (!q) { box.innerHTML = '<span class="small-text muted">输入关键词可快速搜到全国 3,213 个行政区和 425 个城市点；也可用上方省份下拉直接添加。</span>'; return; }
      const hits = [];
      for (const it of C().searchIndex || []) {
        if (hits.length >= 8) break;
        if (it.name.toLowerCase().includes(q) || it.short.toLowerCase().includes(q) || (it.adcode && it.adcode.includes(q))) {
          hits.push(it);
        }
      }
      box.innerHTML = hits.map((it) => {
        const code = it.kind === "city" ? `city|${it.city_id}` : `admin|${it.kind}|${it.adcode}`;
        return `<span class="chip" style="cursor:default">${U.escHtml(it.name)}<span class="muted">(${U.escHtml(it.region || it.kind)})</span>
          <button type="button" class="btn btn-xs" data-action="cmp-search-pick" data-side="a" data-code="${U.escHtml(code)}">设A</button>
          <button type="button" class="btn btn-xs" data-action="cmp-search-pick" data-side="b" data-code="${U.escHtml(code)}">设B</button></span>`;
      }).join("") || '<span class="small-text muted">未找到匹配名称</span>';
    };
    searchInp.addEventListener("input", updateResults);
    updateResults();
    U.$("#cmp-preset-select").addEventListener("change", (ev) => {
      const d = codeToDesc(ev.target.value);
      // assign to whichever side is currently null, else to B
      const side = !S().compareA ? "a" : "b";
      assignCompare(side, d);
    });
    U.$("#cmp-add-ind-select").addEventListener("change", (ev) => {
      const v = ev.target.value;
      if (v && !ui.compare.inds.includes(v)) { ui.compare.inds.push(v); renderComparePanel(); }
    });

    // draw bar chart for first 12 numeric-ish items where at least one side non-null
    const barItems = [];
    for (const indId of ui.compare.inds) {
      if (barItems.length >= 12) break;
      const ra = resolveCmpValue(a, indId), rb = resolveCmpValue(b, indId);
      if (ra.val !== null || rb.val !== null) {
        const fi = App.store.getFieldInfo(indId);
        barItems.push({ label: (fi ? fi.name_zh : indId) + (ra.unit || rb.unit ? `(${ra.unit || rb.unit})` : ""), aVal: ra.val, bVal: rb.val });
      }
    }
    App.charts.drawCompareBars(U.$("#cmp-bars-canvas"), barItems, { a: a ? (a.name || "A") : "A", b: b ? (b.name || "B") : "B" });
  }

  async function assignCompare(side, desc) {
    if (!desc) return;
    await ensureDescData(desc);
    if (side === "a") S().compareA = desc; else S().compareB = desc;
    updateCompareBadge();
    if (ui.modalKind === "compare") renderComparePanel();
    App.util.toast(`已将「${desc.name || desc.label}」加入对比 ${side.toUpperCase()}`);
  }

  function exportCompareCSV() {
    const a = S().compareA, b = S().compareB;
    const headers = ["指标ID", "指标名称", "单位", "A名称", "A值", "A数据年份", "A口径说明", "B名称", "B值", "B数据年份", "B口径说明", "差值(B-A)", "比值(B/A)"];
    const rows = ui.compare.inds.map((indId) => {
      const fi = App.store.getFieldInfo(indId);
      const ra = resolveCmpValue(a, indId), rb = resolveCmpValue(b, indId);
      const diff = (ra.val !== null && rb.val !== null) ? rb.val - ra.val : "";
      const ratio = (ra.val !== null && rb.val !== null && ra.val !== 0) ? (rb.val / ra.val) : "";
      return [indId, fi ? fi.name_zh : indId, ra.unit || rb.unit || (fi ? fi.unit : ""), a ? cmpDescLabel(a) : "", ra.val ?? "", ra.year || "", ra.note || "", b ? cmpDescLabel(b) : "", rb.val ?? "", rb.year || "", rb.note || "", diff, ratio];
    });
    U.downloadCSV("china_civ_atlas_compare.csv", headers, rows);
    U.toast("对比结果 CSV 已导出");
  }

  // ---------------- Trend Panel ----------------

  async function openTrend(prefillTarget) {
    if (prefillTarget) ui.trend.target = prefillTarget;
    openModalShell("历年数据趋势分析", [
      { id: "series", label: "折线趋势与逐年表" },
    ], "series", "trend");
    setModalTabActive("series");
    await loadTrendDataForTarget(ui.trend.target);
    renderTrendPanel();
  }

  async function loadTrendDataForTarget(t) {
    if (!t) return {};
    if (t.kind === "national") {
      await App.store.loadNationalSeries();
      const out = {};
      Object.entries(C().nationalSeries || {}).forEach(([ind, obj]) => {
        out[ind] = { points: obj.points.map((p) => [p.year, p.value]), unit: obj.unit, name_zh: obj.name_zh, fullPoints: obj.points };
      });
      return out;
    }
    if (t.kind === "admin") {
      await App.store.loadAdminSeries(t.level);
      // need series object stored somewhere accessible -> load via loadAdminSeries return cache
      return App.store.loadAdminSeries(t.level).then((sObj) => {
        const rowSer = sObj[t.id] || {};
        const out = {};
        Object.entries(rowSer).forEach(([ind, pts]) => {
          const im = ind === "wp_pop_series" ? { name_zh: "WorldPop 人口(万人,模型口径)", unit: "万人" } : App.store.getIndMeta(ind);
          out[ind] = { points: pts, unit: im ? im.unit : "", name_zh: im ? im.name_zh : ind };
        });
        return out;
      });
    }
    if (t.kind === "hex") {
      // For hex use L25 full block containing point + climate series values directly from L25 (L25 has full climate series & pop series!)
      const blk = { tag: "L25", c: C().hexL25.c, m: C().hexL25.m, v: C().hexL25.v };
      let bestI = 0, bd = Infinity;
      for (let i = 0; i < blk.c.length; i++) {
        const d = Math.hypot(blk.c[i][0] - t.cx, blk.c[i][1] - t.cy);
        if (d < bd) { bd = d; bestI = i; }
      }
      const imPop = { name_zh: "WorldPop 人口(万人)", unit: "万人" };
      return {
        pop_total_2000_series: { name_zh: "WorldPop 人口(万人)", unit: "万人", points: [2000, 2010, 2020, 2024].map((y) => [y, App.store.getCellVal(blk, bestI, y === 2020 ? "pop_total_2020" : `pop_total_${y}`)]) },
        temp_annual_series: { name_zh: "NASA 年均温(°C)", unit: "°C", points: [2001, 2005, 2010, 2015, 2020, 2023, 2024].map((y) => [y, App.store.getCellVal(blk, bestI, `temp_${y}`)]) },
        precip_annual_series: { name_zh: "NASA 年降水(mm)", unit: "mm", points: [2001, 2005, 2010, 2015, 2020, 2023, 2024].map((y) => [y, App.store.getCellVal(blk, bestI, `precip_${y}`)]) },
      };
    }
    return {};
  }

  let trendDataCache = {};

  async function renderTrendPanel() {
    trendDataCache = await loadTrendDataForTarget(ui.trend.target);
    const availableInds = Object.keys(trendDataCache).filter((k) => {
      const pts = trendDataCache[k].points.filter((p) => p[1] !== null && p[1] !== undefined && Number.isFinite(Number(p[1])));
      return pts.length >= 1;
    });

    // Clean selected inds to available ones (if none selected, auto-pick top 3 meaningful)
    let selInds = ui.trend.inds.filter((k) => availableInds.includes(k));
    if (!selInds.length) selInds = availableInds.slice(0, 4);
    ui.trend.inds = selInds;

    const series = selInds.map((k, i) => ({
      name: trendDataCache[k].name_zh + (trendDataCache[k].unit ? `(${trendDataCache[k].unit})` : ""),
      unit: trendDataCache[k].unit,
      points: trendDataCache[k].points,
      color: App.charts.SERIES_COLORS[i % App.charts.SERIES_COLORS.length],
    }));

    const chipsHtml = availableInds.map((k) => {
      const on = selInds.includes(k);
      return `<button type="button" class="chip${on ? " active" : ""}" data-action="toggle-trend-ind" data-ind="${U.escHtml(k)}">${U.escHtml(trendDataCache[k].name_zh)}${trendDataCache[k].unit ? "(" + U.escHtml(trendDataCache[k].unit) + ")" : ""}</button>`;
    }).join("");

    // Year union table for selected series
    const yearSet = new Set();
    selInds.forEach((k) => trendDataCache[k].points.forEach((p) => { if (p[1] !== null && p[1] !== undefined) yearSet.add(p[0]); }));
    const yearsSorted = Array.from(yearSet).sort((a, b) => a - b);
    let tbody = "";
    for (const yr of yearsSorted) {
      tbody += `<tr><td class="col-name">${yr}</td>` + selInds.map((k) => {
        const p = trendDataCache[k].points.find((x) => x[0] === yr);
        const v = p ? p[1] : null;
        return `<td>${v === null || v === undefined ? "—" : U.fmtNum(v)}</td>`;
      }).join("") + "</tr>";
    }

    U.$("#modal-body").innerHTML = `
      <div class="toolbar-row">
        <strong>当前趋势对象：<span id="trend-target-label">${U.escHtml(ui.trend.target.label)}</span></strong>
        <button type="button" class="btn btn-small ${ui.trend.target.kind === "national" ? "btn-gold" : ""}" data-action="trend-pick-national">全国公报序列</button>
        <button type="button" class="btn btn-small" data-action="trend-pick-selected-admin">当前选中行政区</button>
        <select id="trend-admin-pick" aria-label="快速选择省份序列" class="input-select" style="width:auto"><option value="">选择省级对象…</option>${Array.from(C().provNames.entries()).map(([c, n]) => `<option value="${c}">${U.escHtml(n)}</option>`).join("")}</select>
        <button type="button" class="btn btn-small" data-action="trend-pick-selected-hex">当前选中格网</button>
      </div>
      <div class="toolbar-row">
        <span class="field-label" style="margin-right:6px">选择指标（可多选）：</span>
      </div>
      <div class="chip-group" style="margin-bottom:10px">${chipsHtml || '<span class="small-text muted">该对象暂无可绘制的多年序列（例如未匹配官方公报的行政区）；可切换全国或其它省份查看。</span>'}</div>
      <div class="toolbar-row">
        <label class="toggle-item" style="min-height:30px"><input type="checkbox" id="trend-norm100-cb" ${ui.trend.norm100 ? "checked" : ""}> 以各序列首个非空年份 = 100 归一化同图比较（不同量纲指标可比趋势变化）</label>
        <button type="button" class="btn btn-gold btn-small" data-action="export-trend-csv">导出趋势 CSV</button>
      </div>
      <div class="info-banner">绘图规则：仅绘制非空真实观测点；<b>相邻有效点年份间隔过大（&gt;2.5 年）自动断开连线</b>，缺年绝不按 0 填补、也不用直线跨段伪装连续观测。格网人口 2024 为 WorldPop R2024B 系列，与 2000/2010/2020 chn_ppp 系列存在模型版本差异。</div>
      <div class="chart-wrap"><canvas id="trend-canvas" class="chart-canvas" style="height:410px"></canvas></div>
      <h3 style="color:var(--accent-strong);font-family:var(--font-serif)">逐年数据表（— 表示该年无记录/缺失，非0）</h3>
      <div class="table-scroll" style="max-height:300px">
        <table class="data-table"><thead><tr><th class="col-name">年份</th>${selInds.map((k) => `<th>${U.escHtml(trendDataCache[k].name_zh)}</th>`).join("")}</tr></thead>
        <tbody>${tbody || '<tr><td class="col-name">无记录</td></tr>'}</tbody></table>
      </div>`;

    const draw = () => {
      const s2 = ui.trend.inds.map((k, i) => ({
        name: trendDataCache[k] ? trendDataCache[k].name_zh : k,
        unit: trendDataCache[k] ? trendDataCache[k].unit : "",
        points: trendDataCache[k] ? trendDataCache[k].points : [],
      }));
      App.charts.drawLineChart(U.$("#trend-canvas"), s2, { normalize100: ui.trend.norm100, maxGapYears: 3 });
    };
    draw();
    U.$("#trend-norm100-cb").addEventListener("change", (ev) => { ui.trend.norm100 = ev.target.checked; draw(); });
    U.$("#trend-admin-pick").addEventListener("change", async (ev) => {
      const ac = ev.target.value;
      if (!ac) return;
      ui.trend.target = { kind: "admin", level: "province", id: ac, label: App.store.codeToName(ac) || ac };
      await renderTrendPanel();
    });
  }

  function exportTrendCSV() {
    const s = ui.trend;
    const selInds = s.inds.filter((k) => trendDataCache[k]);
    const headers = ["对象", "指标ID", "指标名称", "单位", "年份", "数值"];
    const rows = [];
    selInds.forEach((k) => {
      trendDataCache[k].points.forEach(([yr, v]) => {
        if (v !== null && v !== undefined) rows.push([s.target.label, k, trendDataCache[k].name_zh, trendDataCache[k].unit || "", yr, v]);
      });
    });
    U.downloadCSV("china_civ_atlas_trends.csv", headers, rows);
    U.toast(`已导出趋势长表 CSV（${rows.length} 个真实非空数据点）`);
  }

  // ---------------- Scatter Plot Panel ----------------

  async function openScatter() {
    openModalShell("散点图与相关性分析（非空配对计算）", null, null, "scatter");
    renderScatterPanel(true);
  }

  function gatherScatterPoints(xId, yId, scope) {
    const pts = [];
    if (scope === "province" || scope === "prefecture") {
      const lv = scope;
      const pkg = App.store.getAdminTable(lv);
      if (pkg) {
        for (const r of pkg.rows) {
          const x = r.v[xId], y = r.v[yId];
          if (x !== null && x !== undefined && y !== null && y !== undefined && Number.isFinite(Number(x)) && Number.isFinite(Number(y))) {
            pts.push({ x: Number(x), y: Number(y), label: r.name, ref: { kind: "admin", level: lv, adcode: r.adcode } });
          }
        }
      }
      return { points: pts, note: `范围：${lv === "province" ? "34" : "333"} 个行政区官方最新值（非空配对 n=${pts.length}）` };
    }
    const tag = S().activeTag;
    const blocks = App.store.getAvailableBlocks(tag);
    let wx0 = -Infinity, wy0 = -Infinity, wx1 = Infinity, wy1 = Infinity;
    if (scope === "hex_viewport") {
      const cv = U.$("#map-canvas").getBoundingClientRect();
      const c1 = App.map.screenToWorld(0, cv.height, App.map.camera, cv.width, cv.height);
      const c2 = App.map.screenToWorld(cv.width, 0, App.map.camera, cv.width, cv.height);
      wx0 = c1[0]; wy0 = c1[1]; wx1 = c2[0]; wy1 = c2[1];
    }
    for (const b of blocks) {
      for (let i = 0; i < b.c.length; i++) {
        const cx = b.c[i][0], cy = b.c[i][1];
        if (cx < wx0 || cx > wx1 || cy < wy0 || cy > wy1) continue;
        const x = App.store.getCellVal(b, i, xId), y = App.store.getCellVal(b, i, yId);
        if (x !== null && y !== null && Number.isFinite(x) && Number.isFinite(y)) {
          const hexId = App.store.getRowMeta(b.m[i], "hex_id") || `${tag}`;
          pts.push({ x, y, label: `${hexId} (${tag})`, ref: { kind: "hex", tag, cx, cy } });
        }
      }
    }
    return { points: pts, note: `范围：${tag} ${scope === "hex_viewport" ? "当前视口内" : "当前已加载"}格网（非空配对 n=${U.fmtNum(pts.length, 0)} 格）` };
  }

  function renderScatterPanel(autoDraw) {
    const indOpts = (selVal) => {
      const all = [...C().meta.indicators.map((x) => ({ id: x.id, name: x.name_zh, unit: x.unit })), ...C().meta.composites.map((c) => ({ id: c.id, name: c.name_zh + "（综合指数）", unit: "0–100" }))];
      return all.map((x) => `<option value="${U.escHtml(x.id)}"${x.id === selVal ? " selected" : ""}>${U.escHtml(x.name)}${x.unit ? "(" + U.escHtml(x.unit) + ")" : ""}</option>`).join("");
    };

    U.$("#modal-body").innerHTML = `
      <div class="toolbar-row">
        <label for="scat-x-sel">X 轴指标</label><select id="scat-x-sel" class="input-select" style="max-width:250px">${indOpts(ui.scatter.x)}</select>
        <label for="scat-y-sel">Y 轴指标</label><select id="scat-y-sel" class="input-select" style="max-width:250px">${indOpts(ui.scatter.y)}</select>
        <label for="scat-scope-sel">数据范围</label>
        <select id="scat-scope-sel" class="input-select" style="max-width:230px">
          <option value="hex_loaded"${ui.scatter.scope === "hex_loaded" ? " selected" : ""}>当前网格层级已加载格</option>
          <option value="hex_viewport"${ui.scatter.scope === "hex_viewport" ? " selected" : ""}>当前地图视口内格</option>
          <option value="province"${ui.scatter.scope === "province" ? " selected" : ""}>省级行政区官方公报值</option>
          <option value="prefecture"${ui.scatter.scope === "prefecture" ? " selected" : ""}>地级行政区官方公报值</option>
        </select>
        <button type="button" class="btn btn-gold" data-action="draw-scatter">生成 / 更新散点图</button>
        <button type="button" class="btn btn-small" data-action="export-scatter-csv">导出散点 CSV</button>
      </div>
      <div id="scat-stats-banner" class="info-banner ok">正在计算非空配对…</div>
      <div class="chart-wrap"><canvas id="scatter-canvas" class="chart-canvas" style="height:450px"></canvas></div>
      <p class="small-text muted">说明：Pearson 相关系数 r = Σ(x−x̄)(y−ȳ) / √[Σ(x−x̄)²·Σ(y−ȳ)²]；虚线为一元线性最小二乘回归线 y = a + b·x（悬停查看单点数值，点击点定位到对应格网或行政区）。相关关系不代表因果关系；行政均值继承/人口分摊指标存在空间平滑效应，相关系数可能偏高。</p>`;

    const runDraw = () => {
      ui.scatter.x = U.$("#scat-x-sel").value;
      ui.scatter.y = U.$("#scat-y-sel").value;
      ui.scatter.scope = U.$("#scat-scope-sel").value;
      if (ui.scatter.scope === "prefecture") {
        App.store.loadAdminTable("prefecture").then(() => doDraw());
      } else {
        doDraw();
      }
    };

    const doDraw = () => {
      const { points, note } = gatherScatterPoints(ui.scatter.x, ui.scatter.y, ui.scatter.scope);
      window._lastScatterPoints = points;
      const fx = App.store.getFieldInfo(ui.scatter.x), fy = App.store.getFieldInfo(ui.scatter.y);
      const reg = App.charts.drawScatter(U.$("#scatter-canvas"), points, {
        xLabel: `${fx.name_zh} (${fx.unit || ""})`,
        yLabel: `${fy.name_zh} (${fy.unit || ""})`,
        onClick: (p) => {
          if (!p || !p.ref) return;
          closeModal();
          if (p.ref.kind === "admin") {
            locateAdminOnMap(p.ref.level, p.ref.adcode).then(() => showAdminDetail(p.ref.level, p.ref.adcode));
          } else if (p.ref.kind === "hex") {
            App.map.flyTo(p.ref.cx, p.ref.cy, Math.max(App.map.camera.scale, 0.002));
            showHexDetailByRef({ tag: p.ref.tag, cx: p.ref.cx, cy: p.ref.cy });
          }
        },
      });
      const banner = U.$("#scat-stats-banner");
      banner.className = "info-banner " + (reg.n >= 3 && reg.r !== null ? "ok" : "");
      banner.innerHTML = `${U.escHtml(note)} ｜ 有效样本 <b>n = ${reg.n}</b> ｜ Pearson <b>r = ${reg.r === null ? "—（方差为0或样本不足）" : U.fmtNum(reg.r, 4)}</b> ｜ r² = ${reg.r2 === null ? "—" : U.fmtNum(reg.r2, 4)} ｜ 回归方程：<b>${reg.a !== null ? `y = ${U.fmtNum(reg.a, 3)} ${reg.b >= 0 ? "+" : "−"} ${U.fmtNum(Math.abs(reg.b), 4)}·x` : "—"}</b>`;
    };
    doDraw();

    U.$("#scat-x-sel").addEventListener("change", runDraw);
    U.$("#scat-y-sel").addEventListener("change", runDraw);
    U.$("#scat-scope-sel").addEventListener("change", runDraw);
  }

  function exportScatterCSV() {
    const pts = window._lastScatterPoints || [];
    const rows = pts.map((p) => [p.label || "", p.x, p.y]);
    U.downloadCSV(`china_civ_atlas_scatter_${ui.scatter.x}_vs_${ui.scatter.y}.csv`, ["点位/区域", ui.scatter.x, ui.scatter.y], rows);
    U.toast(`已导出散点数据 CSV（${pts.length} 个非空配对）`);
  }

  // ---------------- Docs / Sources / Dictionary / QA Panel ----------------

  function renderGenericObject(obj) {
    if (obj === null || obj === undefined) return '<span class="muted">—</span>';
    if (typeof obj === "string" || typeof obj === "number" || typeof obj === "boolean") return `<span>${U.escHtml(obj)}</span>`;
    if (Array.isArray(obj)) {
      if (!obj.length) return '<span class="muted">（空列表）</span>';
      return '<ul style="margin:4px 0;padding-left:18px">' + obj.map((it) => `<li>${renderGenericObject(it)}</li>`).join("") + "</ul>";
    }
    if (typeof obj === "object") {
      return '<dl class="kv-grid">' + Object.entries(obj).map(([k, v]) => `<dt>${U.escHtml(k)}</dt><dd>${renderGenericObject(v)}</dd>`).join("") + "</dl>";
    }
    return U.escHtml(String(obj));
  }

  function fmtTransformDesc(t) {
    if (t.type === "linear") return `线性 N(x) = 100×(x − ${t.min}) / (${t.ref} − ${t.min})，截断 0–100`;
    if (t.type === "log1p") return `对数 N(x) = 100×ln(1 + x/${t.scale}) / ln(1 + ${t.ref}/${t.scale})，截断 0–100`;
    return JSON.stringify(t);
  }

  async function openDocs(tab) {
    ui.docsTab = tab || "composites";
    const tabs = [
      { id: "composites", label: "综合指标公式" },
      { id: "dict", label: "数据字典" },
      { id: "sources", label: "数据来源清单" },
      { id: "scope", label: "港澳台与南海范围口径" },
      { id: "method", label: "方法与限制说明" },
      { id: "qa", label: "质量检查 QA" },
    ];
    openModalShell("数据来源 · 数据字典 · 综合公式 · 方法与质量报告", tabs, ui.docsTab, "docs");
    await renderDocsTab(ui.docsTab);
  }

  async function renderDocsTab(tabId) {
    ui.docsTab = tabId;
    setModalTabActive(tabId);
    const meta = C().meta;
    const body = U.$("#modal-body");

    if (tabId === "composites") {
      body.innerHTML = `<div class="info-banner ok">所有综合指标均使用公开可计算的组成字段、固定权重与归一化公式，无“战力/发展值”等无定义黑箱。null 成分绝不按 0 代入，只对非空成分按可用权重重归一化；可用权重完整度 &lt;50% 时输出 null。</div>
        <div class="doc-grid" style="margin-top:12px">${meta.composites.map((c) => {
          const compRows = c.components.map((cc) => {
            const im = App.store.getIndMeta(cc.indicator) || { name_zh: cc.indicator, unit: "" };
            return `<tr><td class="col-name">${U.escHtml(im.name_zh || cc.indicator)}</td><td>${U.fmtNum(cc.weight, 2)}</td><td class="col-name" style="white-space:normal">${U.escHtml(fmtTransformDesc(cc.transform))}<br><span class="muted">权重理由：${U.escHtml(cc.weight_reason || "")}</span></td></tr>`;
          }).join("");
          return `<div class="doc-card">
            <h3>${U.escHtml(c.civ_name || c.name_zh)} · ${U.escHtml(c.name_zh)}</h3>
            <p>${U.escHtml(c.description || "")}</p>
            <div class="snippet-box">公式：${U.escHtml(c.formula_text)}</div>
            <table class="data-table"><thead><tr><th class="col-name">成分指标</th><th>权重</th><th class="col-name">归一化公式与理由</th></tr></thead><tbody>${compRows}</tbody></table>
          </div>`;
        }).join("")}</div>
        <div class="detail-card" style="margin-top:12px"><h3><span>综合缺失处理规则</span></h3>${renderGenericObject(meta.composites_meta.missing_policy || meta.missing_policy)}</div>`;
      return;
    }

    if (tabId === "dict") {
      const rows = meta.indicators.map((x) =>
        `<tr>
          <td class="col-name"><code>${U.escHtml(x.id)}</code></td>
          <td class="col-name" style="font-weight:600">${U.escHtml(x.name_zh)}<br><span class="muted">文明风标签：${U.escHtml(x.civ_label || "—")}</span></td>
          <td class="col-name">${U.escHtml(x.unit || "")}</td>
          <td class="col-name">${U.escHtml(Array.isArray(x.valid_range) ? x.valid_range.join(" ~ ") : "")}</td>
          <td class="col-name" style="white-space:normal;min-width:200px">${U.escHtml(x.hex_mapping)}<br><span class="muted">${U.escHtml(x.hex_mapping_desc || "")}</span></td>
          <td class="col-name"><code>${U.escHtml(x.zero_policy || "")}</code></td>
          <td class="col-name">${qualityBadgeHtml(x.quality_grade)}</td>
          <td class="col-name" style="white-space:normal;min-width:300px">${U.escHtml(x.caliber_note || "")}</td>
        </tr>`
      ).join("");
      body.innerHTML = `<div class="toolbar-row">
        <input type="search" id="dict-filter-inp" placeholder="搜索指标名称、ID、口径关键词（如 人口、GPPD、台风）…" style="min-width:300px">
        <span id="dict-count-span" class="small-text muted">共 ${meta.indicators.length} 个指标定义；31 个全空指标保留 null 绝不填 0</span>
      </div>
      <div class="table-scroll" id="dict-table-wrap" style="max-height:660px"><table class="data-table">
        <thead><tr><th class="col-name">指标ID</th><th class="col-name">名称</th><th class="col-name">单位</th><th class="col-name">有效范围</th><th class="col-name">格网映射规则</th><th class="col-name">零值策略</th><th class="col-name">等级</th><th class="col-name">口径说明</th></tr></thead>
        <tbody id="dict-tbody">${rows}</tbody>
      </table></div>`;
      const allInd = meta.indicators;
      U.$("#dict-filter-inp").addEventListener("input", (ev) => {
        const q = ev.target.value.trim().toLowerCase();
        const filtered = allInd.filter((x) => !q || (x.id + " " + x.name_zh + " " + (x.unit || "") + " " + (x.caliber_note || "") + " " + (x.hex_mapping || "")).toLowerCase().includes(q));
        U.$("#dict-count-span").textContent = `筛选命中 ${filtered.length} / ${allInd.length} 个指标`;
        U.$("#dict-tbody").innerHTML = filtered.map((x) =>
          `<tr><td class="col-name"><code>${U.escHtml(x.id)}</code></td><td class="col-name">${U.escHtml(x.name_zh)}</td><td class="col-name">${U.escHtml(x.unit || "")}</td><td class="col-name">${U.escHtml(Array.isArray(x.valid_range) ? x.valid_range.join(" ~ ") : "")}</td><td class="col-name" style="white-space:normal">${U.escHtml(x.hex_mapping_desc || x.hex_mapping)}</td><td class="col-name"><code>${U.escHtml(x.zero_policy || "")}</code></td><td class="col-name">${qualityBadgeHtml(x.quality_grade)}</td><td class="col-name" style="white-space:normal">${U.escHtml(x.caliber_note || "")}</td></tr>`
        ).join("") || `<tr><td class="col-name" colspan="8">无匹配指标，请更换关键词</td></tr>`;
      });
      return;
    }

    if (tabId === "sources") {
      const srcCards = (meta.sources || []).map((s) => `<div class="doc-card">
        <h3>${U.escHtml(s.title || s.id)}</h3>
        <dl class="kv-grid">
          <dt>来源ID</dt><dd><code>${U.escHtml(s.id)}</code></dd>
          <dt>发布机构</dt><dd>${U.escHtml(s.publisher || "—")}</dd>
          <dt>下载/来源地址</dt><dd>${s.url && s.url.startsWith("http") ? `<a class="url-link" href="${U.escHtml(s.url)}" target="_blank" rel="noopener noreferrer">${U.escHtml(s.url)} ↗</a>` : `<span>${U.escHtml(s.url || "—")}</span>`}</dd>
          <dt>发布日期</dt><dd>${U.escHtml(s.published_date || "—")}</dd>
          <dt>数据年份</dt><dd>${U.escHtml(s.data_year || "—")}</dd>
          <dt>统计口径</dt><dd>${U.escHtml(s.statistical_scope || "—")}</dd>
          <dt>地理层级</dt><dd>${U.escHtml(s.geo_level || "—")}</dd>
          <dt>单位</dt><dd>${U.escHtml(s.unit || "见逐记录")}</dd>
          <dt>文件格式</dt><dd>${U.escHtml(s.format || "—")}</dd>
          <dt>许可证</dt><dd>${U.escHtml(s.license || "—")}</dd>
          <dt>质量说明</dt><dd>${U.escHtml(s.quality_note || "—")}（质量参考等级：${U.escHtml(s.quality_grade || "—")}）</dd>
        </dl>
      </div>`).join("");
      const exCards = (meta.excluded_sources || []).map((s) => `<div class="doc-card">
        <h3>${U.escHtml(s.name || s.id)} <span class="grade-tag qa-fail">已排除停用</span></h3>
        <dl class="kv-grid"><dt>ID</dt><dd><code>${U.escHtml(s.id)}</code></dd><dt>URL</dt><dd style="overflow-wrap:anywhere">${U.escHtml(s.url || "—")}</dd><dt>排除原因</dt><dd>${U.escHtml(s.reason || "—")}</dd></dl>
      </div>`).join("");
      body.innerHTML = `
        <div class="info-banner">合规政策：不使用 API 密钥/密码，不绕过登录、付费、验证码或 WAF 挑战，不对 JPG 表格或扫描图片 PDF 做 OCR 猜数。遇到 WAF/付费/停机的数据源立即停止并列入下方“已排除数据源”，改用合法替代（逐条来源 URL、SHA-256 与原文证据句见各记录及 QA 完整性校验）。COG 分块与外部下载文件的 SHA-256 均登记于 data/raw/download_manifest*.json。</div>
        <h3 style="color:var(--accent-strong);font-family:var(--font-serif)">启用的公开数据源目录（${(meta.sources || []).length} 个条目，逐条记录含 SHA-256 与精确 source_url）</h3>
        <div class="doc-grid">${srcCards}</div>
        <h3 style="color:var(--accent-strong);font-family:var(--font-serif);margin-top:20px">已排除数据源（WAF/登录/404/停机/付费等，${(meta.excluded_sources || []).length} 项）</h3>
        <div class="doc-grid">${exCards || '<p>无</p>'}</div>`;
      return;
    }

    if (tabId === "scope") {
      const nps = meta.national_parks_official || [];
      const npRows = nps.map((p) => `<tr><td class="col-name">${U.escHtml(p.name)}</td><td>${U.fmtNum(p.official_total_area_km2, 0)} km²</td><td class="col-name" style="white-space:normal">${U.escHtml(p.area_evidence_snippet || "")}</td><td class="col-name">${p.source_url ? `<a class="url-link" href="${U.escHtml(p.source_url)}" target="_blank" rel="noopener noreferrer">官方链接 ↗</a>` : "—"}</td></tr>`).join("");
      body.innerHTML = `
        <div class="info-banner">核心原则：优先覆盖中国大陆，但香港、澳门、台湾及南海岛礁<b>单独说明数据范围、边界来源和统计口径，绝不悄悄混入或排除</b>。本项目对实测发现做了严格分离：WorldPop CHN 栅格在台北、香港、澳门陆地采样均为 nodata（-99999），因此港澳台格网人口与大陆公报经济人口字段均保留 null（不当 0），而地形、气候、土地覆盖、设施与灾害空间连续层正常覆盖。</div>
        <div class="doc-card" style="margin-top:12px"><h3>港澳台与南海范围、边界来源、统计口径说明（配置原文）</h3>${renderGenericObject(meta.scope_hk_macao_taiwan_scs || "见项目文档 LIMITATIONS.md")}</div>
        <div class="doc-grid" style="margin-top:12px">
          <div class="doc-card"><h3>行政区划与边界匹配口径</h3>
            <p>统一行政码采用民政部 6 位码方案；边界来自 Overture/OSM（众包）并以 Natural Earth 交叉核对，非自然资源部标准地图法定勘界数据。县级等价视图 2,850 个中含 4 个直筒子市（东莞、中山、儋州、嘉峪关，标 is_county_equiv）。</p>
            <p>3 个县级单位保留空几何不伪造边界：350527 金门县（民政部列福建泉州，OSM 归入台湾 region 层级，为免混淆两岸口径保留空面）、500105 江北区与 500112 渝北区（OSM 在该范围绘制的是功能区“两江新区”，拒绝以功能区冒充法定行政区）。</p>
            <p>六边形归属按格中心点落入行政区面的精确关系归组：省直辖县、直辖市辖区的地级码为空时自动跳过地级直接采用省级统计，不存在错配邻市情况。</p>
          </div>
          <div class="doc-card"><h3>乡镇层级覆盖度（诚实披露）</h3>
            <p>提供 OSM/Overture 众包乡镇/街道面约 1.76 万个（按省可加载叠加），属于<b>部分覆盖非全国完整名录</b>，开启图层时界面持续标注说明。另收集民政部 2024 乡级区划代码变更 159 条官方批复记录（含批复文号，存 data/processed/township_code_changes_2024.csv）。</p>
          </div>
          <div class="doc-card"><h3>未矢量化国家公园不伪造坐标</h3>
            <p>首批 5 个国家公园官方总面积已从国家林草局官网精确提取（见下表）。其中三江源、大熊猫在 OSM 中有同名范围面已上图；其余公园未获取可靠公开矢量边界，仅在名录卡展示官方面积与出处，不画假点假面。</p>
          </div>
        </div>
        <h3 style="color:var(--accent-strong);font-family:var(--font-serif);margin-top:14px">首批 5 个国家公园官方公布面积与原文证据</h3>
        <div class="table-scroll"><table class="data-table"><thead><tr><th class="col-name">名称</th><th>官方总面积</th><th class="col-name">原文证据句</th><th class="col-name">来源</th></tr></thead><tbody>${npRows}</tbody></table></div>`;
      return;
    }

    if (tabId === "method") {
      body.innerHTML = `<div class="toolbar-row">
        <button type="button" class="btn btn-small" data-action="load-md-doc" data-doc="METHODOLOGY.md">方法说明 METHODOLOGY</button>
        <button type="button" class="btn btn-small" data-action="load-md-doc" data-doc="LIMITATIONS.md">限制与偏差 LIMITATIONS</button>
        <button type="button" class="btn btn-small" data-action="load-md-doc" data-doc="DATA_DICTIONARY.md">数据字典文档 DATA_DICTIONARY</button>
        <button type="button" class="btn btn-small" data-action="load-md-doc" data-doc="SOURCES.md">数据源文档 SOURCES</button>
      </div><div id="md-render-box" class="md-body"><p class="muted">正在加载方法说明文档…</p></div>`;
      await loadAndRenderMd("METHODOLOGY.md");
      return;
    }

    if (tabId === "qa") {
      body.innerHTML = '<p class="muted">正在读取质量检查报告与链接检查报告…</p>';
      await App.store.loadQa();
      const qa = C().qaReport, lc = C().linkCheck;
      if (!qa) {
        body.innerHTML = `<div class="info-banner">未读取到 web/data/qa_report.json。请先运行项目质量检查命令：<code>.venv/bin/python -m qa.checks</code>（会生成并同步到前端 data 目录）。</div>
          <button type="button" class="btn btn-gold" data-action="reload-qa">重新读取 QA 报告</button>`;
        return;
      }
      const sum = qa.summary || {};
      const checkCards = (qa.checks || []).map((c) => {
        const stLab = c.status === "pass" ? "✓ 通过" : c.status === "warn" ? "! 警告" : "✕ 未通过";
        const cls = c.status === "pass" ? "qa-pass" : c.status === "warn" ? "qa-warn" : "qa-fail";
        const issues = (c.issues || []).slice(0, 10).map((it) => `<li>${U.escHtml(typeof it === "string" ? it : (it.message || JSON.stringify(it)))}</li>`).join("");
        return `<div class="doc-card">
          <h3>${U.escHtml(c.name || c.id)} <span class="grade-tag ${cls}">${stLab}</span></h3>
          <p>${U.escHtml(c.detail || "")}</p>
          ${c.metrics && Object.keys(c.metrics).length ? renderGenericObject(c.metrics) : ""}
          ${issues ? `<div class="info-banner">部分问题/警告明细：<ul style="margin:4px 0;padding-left:18px">${issues}</ul>${(c.issues || []).length > 10 ? `<span>…另有 ${c.issues.length - 10} 条见 qa_report.json</span>` : ""}</div>` : ""}
        </div>`;
      }).join("");
      let lcHtml = "";
      if (lc) {
        const dead = (lc.results || []).filter((r) => r.dead || r.ok === false).slice(0, 30).map((r) => `<tr><td class="col-name" style="white-space:normal">${U.escHtml(r.url)}</td><td>${U.escHtml(r.status_code || r.error || "—")}</td><td class="col-name">${U.escHtml(r.note || "")}</td></tr>`).join("");
        lcHtml = `<div class="detail-card" style="margin-top:14px"><h3><span>下载链接可达性探测（探测时刻状态）</span></h3>
          <p class="small-text">探测总数 ${lc.total_checked ?? "—"}，可达 ${lc.ok_count ?? "—"}，受限/重定向/未达 ${lc.dead_count ?? "—"}（仅对启用源 HTTP URL 发起带超时的公开请求，已排除源按政策不探测；历史已缓存原文真实性由 SHA-256 校验保证）。</p>
          ${dead ? `<div class="table-scroll"><table class="data-table"><thead><tr><th class="col-name">URL</th><th>HTTP状态/错误</th><th class="col-name">说明</th></tr></thead><tbody>${dead}</tbody></table></div>` : ""}</div>`;
      }
      body.innerHTML = `
        <div class="info-banner ${qa.overall_status === "fail" ? "danger" : qa.overall_status === "warn" ? "" : "ok"}">
          总体状态：<b>${U.escHtml(qa.overall_status || "—")}</b> ｜ 检查项 ${sum.total ?? "—"}：通过 ${sum.passed ?? "—"}、警告 ${sum.warnings ?? "—"}、失败 ${sum.failed ?? "—"} ｜ 生成时间 ${U.escHtml(qa.generated_at || "—")}
        </div>
        ${qa.quality_grades_distribution ? `<div class="detail-card" style="margin:10px 0"><h3><span>数据质量等级分布</span></h3>${renderGenericObject(qa.quality_grades_distribution)}</div>` : ""}
        <div class="doc-grid">${checkCards}</div>
        ${lcHtml}
        <div style="margin-top:12px"><button type="button" class="btn btn-small" data-action="reload-qa">刷新 QA 报告</button></div>`;
      return;
    }
  }

  async function loadAndRenderMd(fname) {
    const box = U.$("#md-render-box");
    if (!box) return;
    box.innerHTML = '<p class="muted">正在加载…</p>';
    try {
      const txt = await App.store.loadDocs(fname);
      box.innerHTML = App.util.renderMarkdown(txt);
    } catch (err) {
      box.innerHTML = `<div class="info-banner">文档加载失败：${U.escHtml(err.message)}。请确认项目已运行文档生成步骤（docs/ 已同步到 web/docs/）。</div>`;
    }
  }

  // ---------------- Share URL & State Restore ----------------

  function buildShareUrl() {
    const p = new URLSearchParams();
    p.set("view", S().viewId);
    p.set("field", S().fieldId);
    p.set("gm", S().gridMode);
    p.set("cx", String(Math.round(App.map.camera.cx)));
    p.set("cy", String(Math.round(App.map.camera.cy)));
    p.set("sc", App.map.camera.scale.toExponential(6));
    p.set("th", S().theme);
    if (S().layers.city_labels === false) p.set("cl", "0");
    if (S().layers.admin_labels === false) p.set("al", "0");
    if (S().adminLabelLevel && S().adminLabelLevel !== "auto") p.set("all", S().adminLabelLevel);
    if (S().selectedHex) {
      p.set("sel", `H|${S().selectedHex.tag}|${Math.round(S().selectedHex.cx)}|${Math.round(S().selectedHex.cy)}`);
    } else if (S().selectedCityId) {
      p.set("sel", `C|${S().selectedCityId}`);
    } else if (S().selectedAdmin) {
      p.set("sel", `A|${S().selectedAdmin.level}|${S().selectedAdmin.adcode}`);
    }
    if (S().compareA) p.set("ca", descToCode(S().compareA));
    if (S().compareB) p.set("cb", descToCode(S().compareB));
    const url = window.location.origin + window.location.pathname + "#" + p.toString();
    try { history.replaceState(null, "", "#" + p.toString()); } catch (e) {}
    return url;
  }

  async function shareCurrentLink() {
    const url = buildShareUrl();
    try {
      await navigator.clipboard.writeText(url);
      U.toast("分享链接已生成并复制到剪贴板，打开该链接可复原当前视图/字段/缩放/选中状态");
    } catch (e) {
      window.prompt("复制以下分享链接（打开后可复原当前视图）：", url);
    }
  }

  async function applyHashState() {
    const raw = window.location.hash || "";
    if (raw.length <= 2) return false;
    const p = new URLSearchParams(raw.slice(1));
    if (!p.has("view") && !p.has("cx")) return false;

    if (p.get("th") === "light" || p.get("th") === "dark") {
      S().theme = p.get("th");
      document.documentElement.setAttribute("data-theme", S().theme);
    }
    if (p.get("view") && C().meta.views.some((v) => v.id === p.get("view"))) {
      S().viewId = p.get("view");
    }
    S().layers.city_labels = p.get("cl") !== "0";
    S().layers.admin_labels = p.get("al") !== "0";
    const allParam = p.get("all");
    S().adminLabelLevel = ["auto", "province", "prefecture", "county"].includes(allParam) ? allParam : "auto";
    const clCb = document.querySelector('input[data-layer="city_labels"]');
    if (clCb) clCb.checked = S().layers.city_labels;
    const alCb = document.querySelector('input[data-layer="admin_labels"]');
    if (alCb) alCb.checked = S().layers.admin_labels;
    const allSel = document.getElementById("admin-label-level");
    if (allSel) { allSel.value = S().adminLabelLevel; allSel.disabled = !S().layers.admin_labels; }
    renderViewGrid();
    const v = App.store.getViewCfg();
    S().fieldId = p.get("field") || v.default_field;
    renderFieldSelect();

    const gm = p.get("gm");
    if (["auto", "L25", "L12", "L6"].includes(gm)) S().gridMode = gm;
    const cx = Number(p.get("cx")), cy = Number(p.get("cy")), sc = Number(p.get("sc"));
    if (Number.isFinite(cx) && Number.isFinite(cy)) App.map.camera.cx = cx;
    if (Number.isFinite(cy)) App.map.camera.cy = cy;
    if (Number.isFinite(sc) && sc > 0) App.map.camera.scale = sc;
    S().activeTag = App.store.computeActiveTag(App.map.camera.scale);
    updateGridStatusLabel();

    if (p.get("ca")) { S().compareA = codeToDesc(p.get("ca")); ensureDescData(S().compareA); }
    if (p.get("cb")) { S().compareB = codeToDesc(p.get("cb")); ensureDescData(S().compareB); }
    updateCompareBadge();

    App.map.requestRender();
    const sel = p.get("sel");
    if (sel) {
      const parts = sel.split("|");
      if (parts[0] === "C" && parts[1]) {
        const c = C().cityById.get(parts[1]);
        if (c) showCityDetail(c);
      } else if (parts[0] === "A" && parts[1] && parts[2]) {
        showAdminDetail(parts[1], parts[2]);
      } else if (parts[0] === "H" && parts.length >= 4) {
        const tag = parts[1], hx = Number(parts[2]), hy = Number(parts[3]);
        if (Number.isFinite(hx) && Number.isFinite(hy)) {
          showHexDetailByRef({ tag, cx: hx, cy: hy });
        }
      }
    }
    setTimeout(() => U.toast("已从分享链接恢复视图、字段、缩放、标注与选中状态"), 500);
    return true;
  }

  // ---------------- High-Resolution PNG Export ----------------

  function exportPNG() {
    const mainCss = U.$("#map-canvas").getBoundingClientRect();
    const W = 1920;
    const mapH = Math.max(860, Math.min(1240, Math.round(1840 * (mainCss.height / Math.max(1, mainCss.width)))));
    const headH = 92, footH = 92;
    const H = headH + mapH + footH;

    // Render main scene on dedicated offscreen canvas so its internal setTransform stays isolated
    const mc = document.createElement("canvas");
    mc.width = W; mc.height = mapH;
    const mctx = mc.getContext("2d");
    const expCam = {
      cx: App.map.camera.cx, cy: App.map.camera.cy,
      scale: App.map.camera.scale * (mapH / Math.max(1, mainCss.height)),
    };
    App.map.drawExportMap(mctx, expCam, W, mapH, { tag: S().activeTag, fieldId: S().fieldId, dpr: 1 });

    const out = document.createElement("canvas");
    out.width = W; out.height = H;
    const ctx = out.getContext("2d");
    const themeDark = S().theme === "dark";
    ctx.fillStyle = themeDark ? "#14241e" : "#efe6d2";
    ctx.fillRect(0, 0, W, H);

    // Header banner
    ctx.fillStyle = themeDark ? "#1b352c" : "#2b4a3e";
    ctx.fillRect(0, 0, W, headH);
    ctx.strokeStyle = "#e2c17c"; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(0, headH - 2); ctx.lineTo(W, headH - 2); ctx.stroke();
    ctx.fillStyle = "#f3dfad";
    ctx.font = 'bold 30px "Songti SC", "STSong", serif';
    ctx.fillText("中国地图 · 文明风格真实数据互动地图", 32, 44);
    const view = App.store.getViewCfg();
    const fi = App.store.getFieldInfo(S().fieldId);
    ctx.font = '20px "PingFang SC", sans-serif';
    ctx.fillStyle = "#e8dec5";
    ctx.fillText(`当前视图：${view ? view.name_zh : ""} ｜ 展示字段：${fi.name_zh}${fi.unit ? "(" + fi.unit + ")" : ""} ｜ 网格：${S().activeTag}`, 32, 76);
    ctx.textAlign = "right";
    ctx.fillStyle = "#f3dfad";
    ctx.fillText("导出时间：" + new Date().toISOString().slice(0, 16).replace("T", " ") + " UTC", W - 30, 42);
    ctx.fillStyle = "#d5ccb6"; ctx.font = '16px "PingFang SC", sans-serif';
    ctx.fillText("真实公开数据 · 缺失保留 null 不填 0", W - 30, 72);
    ctx.textAlign = "left";

    // Main map image
    ctx.drawImage(mc, 0, headH);

    // SCS inset pasted cleanly via dedicated subcanvas at bottom-right of map area
    if (S().showScsInset) {
      const bx = W - 268, by = headH + mapH - 300;
      ctx.fillStyle = themeDark ? "#182d26" : "#f4eedf";
      ctx.fillRect(bx, by, 252, 292);
      ctx.strokeStyle = "#d8b56d"; ctx.lineWidth = 2;
      ctx.strokeRect(bx, by, 252, 292);
      ctx.fillStyle = themeDark ? "#f3dfad" : "#5a3c12";
      ctx.font = 'bold 16px "PingFang SC", sans-serif';
      ctx.fillText("南海诸岛示意图框（独立缩放）", bx + 12, by + 24);
      const sub = document.createElement("canvas");
      App.map.renderScsSubCanvas(sub);
      ctx.drawImage(sub, bx + 7, by + 32);
      ctx.fillStyle = themeDark ? "#d5ccb6" : "#3d463c";
      ctx.font = '12px "PingFang SC", sans-serif';
      ctx.fillText("独立缩放示意 · 线为NE制图参考", bx + 12, by + 284);
    }

    // Legend card bottom-left
    const lx = 24, ly = headH + mapH - 156, lw = 640, lh = 134;
    ctx.fillStyle = themeDark ? "rgba(24,45,38,0.93)" : "rgba(248,242,228,0.95)";
    ctx.fillRect(lx, ly, lw, lh);
    ctx.strokeStyle = "#d8b56d"; ctx.lineWidth = 2;
    ctx.strokeRect(lx, ly, lw, lh);
    ctx.fillStyle = themeDark ? "#f3dfad" : "#4a3110";
    ctx.font = 'bold 18px "PingFang SC", sans-serif';
    const p = getColorScaleParams(S().fieldId);
    ctx.fillText(`图例：${fi.name_zh}${fi.unit ? " (" + fi.unit + ")" : ""}`, lx + 14, ly + 28);
    const grad = ctx.createLinearGradient(lx + 70, 0, lx + 490, 0);
    const pal = C().meta.palettes[view.palette] || C().meta.palettes.population;
    pal.forEach((col, i) => grad.addColorStop(i / (pal.length - 1), col));
    ctx.fillStyle = grad;
    ctx.fillRect(lx + 70, ly + 42, 420, 20);
    ctx.strokeStyle = "#d8b56d"; ctx.lineWidth = 1; ctx.strokeRect(lx + 70, ly + 42, 420, 20);
    ctx.fillStyle = themeDark ? "#f2ead8" : "#232b24";
    ctx.font = '15px sans-serif';
    ctx.fillText(U.fmtNum(p.lo, 3), lx + 10, ly + 58);
    ctx.textAlign = "right";
    ctx.fillText(U.fmtNum(p.hi, 3), lx + 560, ly + 58);
    ctx.textAlign = "left";
    ctx.fillStyle = "rgba(120,122,116,0.6)";
    ctx.fillRect(lx + 14, ly + 78, 26, 16);
    ctx.fillStyle = themeDark ? "#f2ead8" : "#232b24";
    ctx.fillText("null 缺失/未覆盖（非 0）", lx + 48, ly + 92);
    ctx.fillText("质量等级：A 官方/实测  ·  B 汇编  ·  C 行政映射/估算", lx + 300, ly + 92);
    ctx.font = '14px "PingFang SC", sans-serif';
    ctx.fillStyle = themeDark ? "#d5ccb6" : "#3d463c";
    const noteLine = String(view.desc || "").slice(0, 56) + (String(view.desc || "").length > 56 ? "…" : "");
    ctx.fillText(noteLine, lx + 14, ly + 118);

    // Footer
    ctx.fillStyle = themeDark ? "#1b352c" : "#2b4a3e";
    ctx.fillRect(0, H - footH, W, footH);
    ctx.fillStyle = "#f3dfad"; ctx.font = '16px "PingFang SC", sans-serif';
    ctx.fillText("来源：国家统计局及各省公报、自然资源/林草/交通/铁路部门公报、教育部名单、WorldPop、ESA WorldCover、Copernicus DEM、NASA POWER、USGS、IBTrACS、Overture/OSM、Natural Earth 等公开数据。", 28, H - 54);
    ctx.fillStyle = "#e8dec5"; ctx.font = '14px "PingFang SC", sans-serif';
    ctx.fillText("说明：格网部分社会经济数据为官方行政统计的面积/人口/耕地分摊或均值继承（标 C），非逐格实测；边界为众包与 NE 制图参考，非标准法定地图。详见方法说明。", 28, H - 24);

    out.toBlob((blob) => {
      if (blob) {
        U.downloadBlob(blob, `china_civ_atlas_${S().viewId}_${S().fieldId}.png`);
        U.toast("已导出当前视图高清 PNG 图片（含图例、南海附图框与来源脚注）");
      } else {
        U.toast("PNG 导出失败，请重试", "error");
      }
    }, "image/png");
  }

  // Expose action handlers used by main.js event delegation
  function handleAction(action, target) {
    const ds = target.dataset || {};
    switch (action) {
      case "open-table": openTable(ds.level || ui.table.level || "province"); return true;
      case "open-compare": openCompare(); return true;
      case "open-trend": openTrend(); return true;
      case "open-scatter": openScatter(); return true;
      case "open-docs": openDocs("composites"); return true;
      case "open-scs-scope": openDocs("scope"); return true;
      case "share-link": shareCurrentLink(); return true;
      case "export-png": exportPNG(); return true;
      case "close-modal": closeModal(); return true;
      case "close-inspector": closeInspector(); return true;
      case "export-table-csv": exportTableCSV(); return true;
      case "table-prev-page": ui.table.page = Math.max(1, ui.table.page - 1); renderTablePanel(); return true;
      case "table-next-page": ui.table.page = ui.table.page + 1; renderTablePanel(); return true;
      case "remove-table-col": {
        if (ui.table.cols.length <= 1) { U.toast("至少保留一个指标列", "warn"); return true; }
        ui.table.cols = ui.table.cols.filter((c) => c !== ds.col);
        renderTablePanel(); return true;
      }
      case "reset-table-cols": {
        const pkg = App.store.getAdminTable(ui.table.level);
        ui.table.cols = COMMON_DEFAULT_TABLE_COLS[ui.table.level].filter((k) => pkg.used_indicator_ids.includes(k));
        renderTablePanel(); return true;
      }
      case "table-row-detail": {
        const lv = ds.level, ac = ds.adcode;
        closeModal();
        locateAdminOnMap(lv, ac).then(() => showAdminDetail(lv, ac));
        return true;
      }
      case "filter-table-admin": {
        closeModal();
        ui.table.filter = ds.adcode;
        ui.table.page = 1;
        openTable(ds.level);
        return true;
      }
      case "locate-admin": {
        locateAdminOnMap(ds.level, ds.adcode).then(() => showAdminDetail(ds.level, ds.adcode));
        return true;
      }
      case "set-cmp-a": {
        const d = currentDetailDescriptor();
        if (d) assignCompare("a", d); else U.toast("请先点击选择一个格网、城市或行政区，再设为对比对象", "warn");
        return true;
      }
      case "set-cmp-b": {
        const d = currentDetailDescriptor();
        if (d) assignCompare("b", d); else U.toast("请先点击选择一个格网、城市或行政区，再设为对比对象", "warn");
        return true;
      }
      case "add-current-to-cmp-a": {
        const d = currentDetailDescriptor();
        if (d) assignCompare("a", d); else U.toast("未检测到当前详情对象，请用搜索添加", "warn");
        return true;
      }
      case "add-current-to-cmp-b": {
        const d = currentDetailDescriptor();
        if (d) assignCompare("b", d); else U.toast("未检测到当前详情对象，请用搜索添加", "warn");
        return true;
      }
      case "swap-cmp": {
        const tmp = S().compareA; S().compareA = S().compareB; S().compareB = tmp;
        renderComparePanel(); return true;
      }
      case "remove-cmp-ind": {
        ui.compare.inds = ui.compare.inds.filter((x) => x !== ds.ind);
        renderComparePanel(); return true;
      }
      case "cmp-search-pick": {
        assignCompare(ds.side, codeToDesc(ds.code));
        return true;
      }
      case "export-cmp-csv": exportCompareCSV(); return true;
      case "toggle-trend-ind": {
        const k = ds.ind;
        if (ui.trend.inds.includes(k)) ui.trend.inds = ui.trend.inds.filter((x) => x !== k);
        else ui.trend.inds.push(k);
        renderTrendPanel(); return true;
      }
      case "trend-pick-national":
        ui.trend.target = { kind: "national", id: "CN", label: "全国" };
        ui.trend.inds = ["gdp", "income_per_capita", "fiscal_revenue", "grain_output"];
        renderTrendPanel(); return true;
      case "trend-pick-selected-admin":
        if (S().selectedAdmin) {
          ui.trend.target = { kind: "admin", level: S().selectedAdmin.level, id: S().selectedAdmin.adcode, label: S().selectedAdmin.name };
          ui.trend.inds = [];
          renderTrendPanel();
        } else U.toast("请先在地图上点选或通过详情定位一个行政区（或在上方下拉直接选省份）", "warn");
        return true;
      case "trend-pick-selected-hex":
        if (S().selectedHex) {
          ui.trend.target = { kind: "hex", cx: S().selectedHex.cx, cy: S().selectedHex.cy, label: `选中格网(${S().selectedHex.tag})` };
          ui.trend.inds = ["pop_total_2000_series", "temp_annual_series", "precip_annual_series"];
          renderTrendPanel();
        } else U.toast("请先点击选中一个六边形格网", "warn");
        return true;
      case "trend-this-admin":
        openTrend({ kind: "admin", level: ds.level, id: ds.adcode, label: ds.name || ds.adcode });
        return true;
      case "trend-this-hex":
        if (S().selectedHex) {
          openTrend({ kind: "hex", cx: S().selectedHex.cx, cy: S().selectedHex.cy, label: `选中格网(${S().selectedHex.tag})` });
        }
        return true;
      case "export-trend-csv": exportTrendCSV(); return true;
      case "draw-scatter": renderScatterPanel(true); return true;
      case "export-scatter-csv": exportScatterCSV(); return true;
      case "load-md-doc": loadAndRenderMd(ds.doc); return true;
      case "reload-qa": renderDocsTab("qa"); return true;
      case "fly-to-city": {
        const c = C().cityById.get(ds.cityId);
        if (c) { closeModal(); App.map.flyTo(c.x, c.y, Math.max(App.map.camera.scale, 0.003)); showCityDetail(c); }
        return true;
      }
      case "locate-selected-hex":
        if (S().selectedHex) App.map.flyTo(S().selectedHex.cx, S().selectedHex.cy, Math.max(App.map.camera.scale, 0.0015));
        return true;
      default:
        return false;
    }
  }

  function handleModalTab(tabId) {
    if (ui.modalKind === "table") { openTable(tabId); return; }
    if (ui.modalKind === "docs") { renderDocsTab(tabId); return; }
    if (ui.modalKind === "trend") { renderTrendPanel(); return; }
  }

  return {
    handleViewChange, handleFieldChange, handleGridMode, renderViewGrid, renderFieldSelect,
    updateLegendAndBanner, updateGridStatusLabel, updateStatusText, showHexDetail, showCityDetail,
    showAdminDetail, locateAdminOnMap, closeInspector, closeModal, openModalShell, handleAction,
    handleModalTab, buildShareUrl, applyHashState, exportPNG, openCompare, openTable, openTrend, openDocs,
    drawHexMiniChart,
  };
})();
