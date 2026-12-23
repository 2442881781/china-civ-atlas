"use strict";
window.App = window.App || {};

App.store = (function () {
  const state = {
    viewId: "population",
    fieldId: "pop_total",
    gridMode: "auto",          // 'auto' | 'L25' | 'L12' | 'L6'
    activeTag: "L25",
    legendScaleMode: "percentile",
    theme: "dark",
    showScsInset: true,
    highlightAdminMapped: false,
    layers: {
      hillshade: true,
      province_borders: true,
      prefecture_borders: true,
      county_borders: false,
      townships: false,
      hydro: true,
      cities: true,
      city_labels: true,
      admin_labels: true,
      airports: false,
      ports: false,
      power_plants: false,
      quarries: false,
      national_parks: false,
      typhoon_tracks: false,
      earthquakes: false,
      highlight_admin_mapped: false,
      scs_inset: true,
    },
    adminLabelLevel: "auto",   // 'auto' | 'province' | 'prefecture' | 'county'
    selectedHex: null,         // { tag, key, rowIdx, cx, cy, q, r }
    selectedCityId: null,
    selectedAdmin: null,       // { level: 'province'|'prefecture'|'county', adcode, name }
    compareA: null,            // descriptor {kind, ...}
    compareB: null,
    trendTarget: { kind: "national", id: "CN", label: "全国" },
    trendIndicators: ["gdp", "income_per_capita", "fiscal_revenue"],
    lastSearchQuery: "",
  };

  const cache = {
    meta: null,                // meta_bundle.json
    fieldStats: null,          // field_stats.json
    hexIndex: null,            // hex/index.json
    lookup: null,              // admin_source_lookup.json
    colIdxMap: new Map(),      // indicator/composite/climate-series col id -> column position in row v
    mColIdx: new Map(),
    codeToName: new Map(),      // adcode -> name
    provNames: new Map(),
    prefNames: new Map(),
    countyNames: new Map(),
    hexL25: null,              // full L25 dataset object
    tiles: new Map(),          // key "tag|ix,iy" -> { key, tag, tileKey, c, m, v, b, lastUsed }
    tilePromises: new Map(),   // prevent duplicate in-flight fetches
    geo: new Map(),            // url -> Promise/GeoJSON
    citiesDoc: null,
    cityById: new Map(),
    searchIndex: null,
    adminTables: {},           // level -> table pkg
    adminMeta: {},             // province/prefecture -> meta object
    nationalSeries: null,
    docsMd: {},                // filename -> markdown text
    qaReport: null,
    linkCheck: null,
  };

  let lruCounter = 1;
  const MAX_TILES = 360;
  const TILE_SIZE_M = 300000;

  function resolveDataUrl(url) {
    const s = String(url);
    if (/^(https?:)?\/\//.test(s) || s.startsWith("/")) return s;
    if (s.startsWith("data/")) return new URL(s, window.location.href).href;
    return new URL("data/" + s, window.location.href).href;
  }

  async function fetchJSON(url, opts) {
    const fullUrl = resolveDataUrl(url);
    const res = await fetch(fullUrl, Object.assign({ cache: "force-cache" }, opts || {}));
    if (!res.ok) throw new Error(`HTTP ${res.status} 加载失败: ${fullUrl}`);
    return res.json();
  }

  async function loadCore(onProgress) {
    const tasks = [
      ["元数据与公式字典", "meta_bundle.json", (d) => { cache.meta = d; }],
      ["字段统计锚点", "field_stats.json", (d) => { cache.fieldStats = d; }],
      ["六边形网格索引", "hex/index.json", (d) => { cache.hexIndex = d; }],
      ["行政区来源查找表", "admin_source_lookup.json", (d) => { cache.lookup = d; }],
      ["25km 基础六边形网格", "hex/L25_full.json", (d) => { cache.hexL25 = d; }],
      ["省级边界图层", "geo/provinces_alb.json", (d) => { cache.geo.set("geo/provinces_alb.json", d); }],
      ["南海示意参考线", "layers/scs_dashed_lines.json", (d) => { cache.geo.set("layers/scs_dashed_lines.json", d); }],
      ["海岸线参考图层", "layers/coastline.json", (d) => { cache.geo.set("layers/coastline.json", d); }],
      ["城市档案图层", "cities.json", (d) => {
        cache.citiesDoc = d;
        cache.cityById = new Map(d.cities.map((c) => [c.id, c]));
      }],
      ["地名搜索索引", "search_index.json", (d) => {
        cache.searchIndex = d;
        for (const item of d) {
          if (item.adcode && !cache.codeToName.has(item.adcode)) {
            cache.codeToName.set(item.adcode, item.name);
            if (item.kind === "province") cache.provNames.set(item.adcode, item.name);
            else if (item.kind === "prefecture") cache.prefNames.set(item.adcode, item.name);
            else if (item.kind === "county") cache.countyNames.set(item.adcode, item.name);
          }
        }
      }],
    ];
    let done = 0;
    // run in parallel but track progress smoothly
    await Promise.all(tasks.map(async ([label, url, setter]) => {
      const d = await fetchJSON(url);
      setter(d);
      done += 1;
      if (onProgress) onProgress(done, tasks.length, label);
    }));
    // Register column index maps from hexIndex global cols & m_cols
    cache.hexIndex.num_cols.forEach((cid, i) => cache.colIdxMap.set(cid, i));
    cache.hexIndex.m_cols.forEach((cid, i) => cache.mColIdx.set(cid, i));
    // Load hillshade base image in background (non-blocking for initial data)
    loadHillshadeImage();
  }

  let hillshadeImg = null;
  function loadHillshadeImage() {
    fetchJSON("layers/terrain_hillshade.json").then((meta) => {
      const img = new Image();
      img.onload = () => {
        hillshadeImg = { img, meta };
        if (App.map) App.map.requestRender();
      };
      img.onerror = () => console.warn("Hillshade image failed to load");
      img.src = resolveDataUrl("layers/terrain_hillshade.png");
    }).catch(() => {});
  }

  function getHillshade() { return hillshadeImg; }

  function getIndMeta(id) {
    if (!cache.meta) return null;
    return cache.meta.indicators.find((x) => x.id === id) || null;
  }

  function getCompositeMeta(id) {
    if (!cache.meta) return null;
    return cache.meta.composites.find((x) => x.id === id) || null;
  }

  function getViewCfg(viewId) {
    const v = (cache.meta?.views || []).find((x) => x.id === (viewId || state.viewId));
    return v || (cache.meta?.views || [])[0] || null;
  }

  function getFieldInfo(fieldId) {
    const fid = fieldId || state.fieldId;
    const comp = getCompositeMeta(fid);
    const ind = getIndMeta(fid);
    if (comp) {
      return {
        id: fid, name_zh: comp.name_zh, civ_label: comp.civ_name, unit: "指数(0–100)",
        kind: "composite", hex_mapping: "composite_formula", quality_grade: "见成分与映射方式",
        caliber_note: comp.formula_text, composite: comp,
      };
    }
    if (ind) {
      return { ...ind, kind: "indicator" };
    }
    return {
      id: fid, name_zh: fid, unit: "", kind: "unknown", hex_mapping: "unknown", quality_grade: "null",
      caliber_note: "未找到该字段定义",
    };
  }

  function computeActiveTag(scale) {
    if (state.gridMode !== "auto") return state.gridMode;
    const px25 = 25000 * (scale || 0.00023);
    if (px25 >= 62) return "L6";
    if (px25 >= 23) return "L12";
    return "L25";
  }

  function tileKeyForCenter(cx, cy) {
    const ix = Math.floor(cx / TILE_SIZE_M);
    const iy = Math.floor(cy / TILE_SIZE_M);
    return { ix, iy, key: ix + "," + iy };
  }

  function ensureTiles(bbox, tag) {
    const lv = cache.hexIndex?.levels?.[tag];
    if (!lv || lv.mode !== "tiled") return { needed: 0, pending: 0 };
    let needed = 0, pending = 0;
    for (const [tkey, info] of Object.entries(lv.tiles)) {
      const b = info.b;
      if (b[2] < bbox[0] || b[0] > bbox[2] || b[3] < bbox[1] || b[1] > bbox[3]) continue;
      needed += 1;
      const fullKey = tag + "|" + tkey;
      if (cache.tiles.has(fullKey) || cache.tilePromises.has(fullKey)) continue;
      pending += 1;
      const p = fetchJSON(info.f).then((d) => {
        cache.tiles.set(fullKey, {
          key: fullKey, tag, tileKey: tkey, c: d.c, m: d.m, v: d.v, b: info.b, lastUsed: lruCounter++,
        });
        cache.tilePromises.delete(fullKey);
        evictTilesIfNeeded();
        if (App.map) App.map.requestRender();
        return true;
      }).catch((err) => {
        cache.tilePromises.delete(fullKey);
        console.warn("Tile load failed", info.f, err);
        return false;
      });
      cache.tilePromises.set(fullKey, p);
    }
    // touch all tiles used in this viewport
    for (const [tkey] of Object.entries(lv.tiles)) {
      const fk = tag + "|" + tkey;
      const obj = cache.tiles.get(fk);
      if (obj) obj.lastUsed = lruCounter++;
    }
    return { needed, pending };
  }

  function evictTilesIfNeeded() {
    while (cache.tiles.size > MAX_TILES) {
      let oldestKey = null, oldestVal = Infinity;
      for (const [k, v] of cache.tiles) {
        if (v.lastUsed < oldestVal) { oldestVal = v.lastUsed; oldestKey = k; }
      }
      if (oldestKey === null) break;
      cache.tiles.delete(oldestKey);
    }
  }

  // Return list of dataset-like objects {c, m, v, b} available in memory for given tag
  function getAvailableBlocks(tag) {
    if (tag === "L25") {
      const lv = cache.hexIndex.levels.L25;
      return [{ key: "L25", tag: "L25", c: cache.hexL25.c, m: cache.hexL25.m, v: cache.hexL25.v, b: null, isFullL25: true }];
    }
    const out = [];
    const prefix = tag + "|";
    for (const blk of cache.tiles.values()) {
      if (blk.tag === tag) {
        out.push({ key: blk.key, tileKey: blk.tileKey, tag, c: blk.c, m: blk.m, v: blk.v, b: blk.b });
      }
    }
    return out;
  }

  function getCellVal(tagBlock, rowIdx, fieldId) {
    const colIdx = cache.colIdxMap.get(fieldId);
    if (colIdx === undefined || colIdx === null) return null;
    const row = tagBlock.v[rowIdx];
    if (!row) return null;
    const v = row[colIdx];
    return (v === null || v === undefined || Number.isNaN(v)) ? null : v;
  }

  function getRowMeta(rowM, fieldKey) {
    const idx = cache.mColIdx.get(fieldKey);
    return idx === undefined ? null : rowM[idx];
  }

  function codeToName(code, levelHint) {
    if (!code) return "";
    return cache.codeToName.get(String(code)) || "";
  }

  // Exact mirror of backend priority: county -> prefecture -> province
  function lookupAdminSource(fieldId, cprov, cpref, ccounty) {
    const rootLk = cache.lookup?.lookup?.[fieldId];
    if (!rootLk) return null;
    if (ccounty && rootLk.county && rootLk.county[ccounty] !== undefined) {
      const e = rootLk.county[ccounty];
      return { value: e[0], year: e[1], level: 2, levelLabel: "县级", adcode: ccounty, name: codeToName(ccounty) };
    }
    if (cpref && rootLk.pref && rootLk.pref[cpref] !== undefined) {
      const e = rootLk.pref[cpref];
      return { value: e[0], year: e[1], level: 1, levelLabel: "地级", adcode: cpref, name: codeToName(cpref) };
    }
    if (cprov && rootLk.prov && rootLk.prov[cprov] !== undefined) {
      const e = rootLk.prov[cprov];
      return { value: e[0], year: e[1], level: 0, levelLabel: "省级", adcode: cprov, name: codeToName(cprov) };
    }
    return null;
  }

  // Compute composite value from an array of raw component values aligned with comp.components
  function computeCompositeScore(compMeta, rawValues) {
    const nArr = compMeta.components.map((c, i) => App.util.normTransformJS(rawValues[i], c.transform));
    let wAvail = 0, wTotal = 0, sum = 0;
    compMeta.components.forEach((c, i) => {
      wTotal += c.weight;
      if (nArr[i] !== null) {
        wAvail += c.weight;
        sum += c.weight * nArr[i];
      }
    });
    const completeness = wTotal > 0 ? wAvail / wTotal : 0;
    const score = (wAvail > 0 && completeness >= (0.5 - 1e-9)) ? (sum / wAvail) : null;
    return { score, completeness, nValues: nArr };
  }

  function getAdminTable(level) { return cache.adminTables[level] || null; }

  async function loadAdminTable(level) {
    if (cache.adminTables[level]) return cache.adminTables[level];
    const pkg = await fetchJSON(`admin/table_${level}.json`);
    cache.adminTables[level] = pkg;
    for (const row of pkg.rows) {
      if (!cache.codeToName.has(row.adcode)) cache.codeToName.set(row.adcode, row.name);
      if (level === "province") cache.provNames.set(row.adcode, row.name);
      if (level === "prefecture") cache.prefNames.set(row.adcode, row.name);
      if (level === "county") cache.countyNames.set(row.adcode, row.name);
    }
    return pkg;
  }

  async function loadAdminMeta(level) {
    if (level === "county") return {};
    if (cache.adminMeta[level]) return cache.adminMeta[level];
    const m = await fetchJSON(`admin/meta_${level}.json`);
    cache.adminMeta[level] = m;
    return m;
  }

  const adminSeries = {};
  async function loadAdminSeries(level) {
    if (adminSeries[level]) return adminSeries[level];
    const d = await fetchJSON(`admin/series_${level}.json`);
    adminSeries[level] = d;
    return d;
  }

  async function loadNationalSeries() {
    if (cache.nationalSeries) return cache.nationalSeries;
    cache.nationalSeries = await fetchJSON("admin/national_series.json");
    return cache.nationalSeries;
  }

  async function loadDocs(filename) {
    if (cache.docsMd[filename] !== undefined) return cache.docsMd[filename];
    const res = await fetch(new URL("docs/" + filename, window.location.href).href, { cache: "no-cache" });
    if (!res.ok) throw new Error(`文档尚未生成或加载失败 (${filename}, HTTP ${res.status})`);
    const txt = await res.text();
    cache.docsMd[filename] = txt;
    return txt;
  }

  async function loadQa() {
    try {
      cache.qaReport = await fetchJSON("qa_report.json?ts=" + Date.now(), { cache: "no-store" });
    } catch (e) {
      cache.qaReport = null;
    }
    try {
      cache.linkCheck = await fetchJSON("link_check.json?ts=" + Date.now(), { cache: "no-store" });
    } catch (e) {
      cache.linkCheck = null;
    }
    return { qa: cache.qaReport, links: cache.linkCheck };
  }

  function loadGeo(path) {
    if (cache.geo.has(path)) {
      const v = cache.geo.get(path);
      if (v && typeof v.then === "function") return v;
      if (v !== null && v !== undefined) return Promise.resolve(v);
    }
    const p = fetchJSON(path).then((d) => {
      cache.geo.set(path, d);
      return d;
    }).catch((err) => {
      cache.geo.delete(path);
      throw err;
    });
    cache.geo.set(path, p);
    return p;
  }

  // Find admin row by adcode in loaded table (or asynchronously load)
  function findAdminRow(level, adcode) {
    const pkg = cache.adminTables[level];
    if (!pkg) return null;
    return pkg.rows.find((r) => r.adcode === String(adcode)) || null;
  }

  return {
    state, cache, loadCore, getHillshade, getIndMeta, getCompositeMeta, getViewCfg, getFieldInfo,
    computeActiveTag, tileKeyForCenter, ensureTiles, getAvailableBlocks, getCellVal, getRowMeta,
    codeToName, lookupAdminSource, computeCompositeScore, getAdminTable, loadAdminTable,
    loadAdminMeta, loadAdminSeries, loadNationalSeries, loadDocs, loadQa, loadGeo, findAdminRow,
  };
})();
