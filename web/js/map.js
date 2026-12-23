"use strict";
window.App = window.App || {};

App.map = (function () {
  const { clamp, makeColorScale } = App.util;
  const S = () => App.store.state;
  const C = () => App.store.cache;

  const SQRT3 = Math.sqrt(3);
  const GEO_BBOX_CACHE = new WeakMap();
  const hexOffsetUnit = [
    [Math.cos(Math.PI / 6), Math.sin(Math.PI / 6)],
    [0, 1],
    [-Math.cos(Math.PI / 6), Math.sin(Math.PI / 6)],
    [-Math.cos(Math.PI / 6), -Math.sin(Math.PI / 6)],
    [0, -1],
    [Math.cos(Math.PI / 6), -Math.sin(Math.PI / 6)],
  ];

  let canvas = null, ctx = null;
  let scsCanvas = null, scsCtx = null;
  const camera = { cx: -100000, cy: 0, scale: 0.00023 };
  let mainBounds = null;     // Albers meters [xmin, ymin, xmax, ymax]
  let scsBounds = null;
  let scsCamera = { cx: 0, cy: 0, scale: 0.00005 };

  let colorScale = null, colorScaleKey = "";
  let missingPattern = null, estPattern = null;
  let lastMainVisible = [];   // [{blk, i, cx, cy, sx, sy}]
  let lastScsVisible = [];
  let lastHexPx = 25;
  let pendingRender = false;
  let selectedAdminGeoLoaded = {};
  let hoveredCityId = null;
  let lastLabelHits = [];
  let lastLabelStats = { cityEligible: 0, cityDrawn: 0, adminDrawn: 0, sizeFiltered: 0, collisionDropped: 0, nonAlwaysOverlaps: 0, labels: [] };
  const ADMIN_GEOM_META = new WeakMap();
  const geoLoadHooks = new Set();
  let townshipToastShown = false;

  const CITY_TIER_RANK = { capital: 6, capital_muni: 6, prov_capital: 5, muni: 5, hk_sar: 5, mo_sar: 5, tw_city: 5, tier1m: 4, tier200k: 3, small: 2 };
  // geo/counties_alb/ and geo/townships_alb/ ship files for the 31 mainland provincial units only
  const NON_MAINLAND_PC = new Set(["710000", "810000", "820000"]);
  const MUNI_SAR_TW_PROVS = new Set(["110000", "120000", "310000", "500000", "710000", "810000", "820000"]);

  const VIEW_ICONS = {};

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function computeMainBounds() {
    const L = C().hexL25;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    const mCol = C().mColIdx.get("zone");
    for (let i = 0; i < L.c.length; i++) {
      const z = L.m[i][mCol];
      if (z === "scs") continue;
      const x = L.c[i][0], y = L.c[i][1];
      if (x < minX) minX = x; if (x > maxX) maxX = x;
      if (y < minY) minY = y; if (y > maxY) maxY = y;
    }
    mainBounds = [minX - 60000, minY - 60000, maxX + 60000, maxY + 60000];
  }

  function computeScsCamera(boxW, boxH) {
    // Fixed reference SCS window in Albers meters derived from NE maritime dashed lines + margin
    const dash = C().geo.get("layers/scs_dashed_lines.json");
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    if (dash && dash.features) {
      for (const f of dash.features) {
        const b = geomBBox(f.geometry);
        if (!b) continue;
        minX = Math.min(minX, b[0]); minY = Math.min(minY, b[1]);
        maxX = Math.max(maxX, b[2]); maxY = Math.max(maxY, b[3]);
      }
    }
    if (!Number.isFinite(minX)) {
      minX = -300000; maxX = 1100000; minY = -2700000; maxY = -900000;
    }
    // Add generous margin around dashed line bounds to show Hainan/Taiwan south context & all islands
    minX -= 180000; maxX += 180000; minY -= 140000; maxY += 220000;
    scsBounds = [minX, minY, maxX, maxY];
    scsCamera.cx = (minX + maxX) / 2;
    scsCamera.cy = (minY + maxY) / 2;
    scsCamera.scale = Math.min(boxW / (maxX - minX), boxH / (maxY - minY)) * 0.98;
  }

  function fitMain(preserveRatio) {
    if (!mainBounds || !canvas) return;
    const wrap = canvas.parentElement.getBoundingClientRect();
    const W = Math.max(200, wrap.width), H = Math.max(200, wrap.height);
    const [xmin, ymin, xmax, ymax] = mainBounds;
    camera.scale = Math.min(W / (xmax - xmin), H / (ymax - ymin)) * 0.97;
    camera.cx = (xmin + xmax) / 2;
    camera.cy = (ymin + ymax) / 2;
    S().activeTag = App.store.computeActiveTag(camera.scale);
  }

  function worldToScreen(x, y, cam, W, H) {
    return [(x - cam.cx) * cam.scale + W / 2, (cam.cy - y) * cam.scale + H / 2];
  }
  function screenToWorld(sx, sy, cam, W, H) {
    return [(sx - W / 2) / cam.scale + cam.cx, cam.cy - (sy - H / 2) / cam.scale];
  }

  function geomBBox(geom) {
    if (!geom) return null;
    if (GEO_BBOX_CACHE.has(geom)) return GEO_BBOX_CACHE.get(geom);
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    function walk(c) {
      if (typeof c[0] === "number") {
        const x = c[0], y = c[1];
        if (x < minX) minX = x; if (x > maxX) maxX = x;
        if (y < minY) minY = y; if (y > maxY) maxY = y;
      } else {
        for (const sub of c) walk(sub);
      }
    }
    walk(geom.coordinates);
    const b = [minX, minY, maxX, maxY];
    GEO_BBOX_CACHE.set(geom, b);
    return b;
  }

  function intersectsWorldView(b, cam, W, H) {
    if (!b) return false;
    const padM = (80 / cam.scale);
    const wx0 = cam.cx - W / 2 / cam.scale - padM, wx1 = cam.cx + W / 2 / cam.scale + padM;
    const wy0 = cam.cy - H / 2 / cam.scale - padM, wy1 = cam.cy + H / 2 / cam.scale + padM;
    return !(b[2] < wx0 || b[0] > wx1 || b[3] < wy0 || b[1] > wy1);
  }

  function makePatterns() {
    const p1 = document.createElement("canvas");
    p1.width = 10; p1.height = 10;
    const c1 = p1.getContext("2d");
    c1.fillStyle = "rgba(110, 112, 108, 0.42)";
    c1.fillRect(0, 0, 10, 10);
    c1.strokeStyle = "rgba(150, 150, 140, 0.55)";
    c1.lineWidth = 2;
    c1.beginPath(); c1.moveTo(-2, 2); c1.lineTo(2, -2); c1.moveTo(0, 10); c1.lineTo(10, 0); c1.moveTo(8, 12); c1.lineTo(12, 8); c1.stroke();
    missingPattern = ctx.createPattern(p1, "repeat");

    const p2 = document.createElement("canvas");
    p2.width = 12; p2.height = 12;
    const c2 = p2.getContext("2d");
    c2.strokeStyle = "rgba(235, 198, 112, 0.36)";
    c2.lineWidth = 2.2;
    c2.beginPath(); c2.moveTo(0, 12); c2.lineTo(12, 0); c2.moveTo(-3, 3); c2.lineTo(3, -3); c2.stroke();
    estPattern = ctx.createPattern(p2, "repeat");
  }

  function getColorRampInfo(fieldId) {
    const info = App.store.getFieldInfo(fieldId);
    const view = App.store.getViewCfg();
    const palName = view ? view.palette : "population";
    const pal = C().meta.palettes[palName] || C().meta.palettes.population;
    const key = palName + "|" + S().legendScaleMode + "|" + S().fieldId;
    if (key !== colorScaleKey || !colorScale) {
      colorScale = makeColorScale(pal, 64);
      colorScaleKey = key;
    }
    const st = C().fieldStats ? C().fieldStats[fieldId] : null;
    let lo = 0, hi = 1;
    if (info.kind === "composite" && info.unit.indexOf("0–100") !== -1) {
      lo = 0; hi = 100;
    } else if (st && st.nonnull > 0) {
      if (S().legendScaleMode === "percentile") { lo = st.p5; hi = st.p95; }
      else if (S().legendScaleMode === "zero-max") { lo = 0; hi = st.max; }
      else { lo = st.min; hi = st.max; }
    }
    const isLog = S().legendScaleMode.indexOf("log") === 0;
    if (lo === null || hi === null || !Number.isFinite(lo) || !Number.isFinite(hi)) {
      lo = 0; hi = 1;
    }
    const den = hi - lo;
    const logDen = Math.log1p(Math.max(1e-9, hi - lo));
    const useLog = isLog && lo >= 0;
    return {
      lo, hi, isLog: useLog,
      tFor: (v) => {
        if (useLog) {
          const x = Math.max(0, v - lo);
          return logDen > 0 ? clamp(Math.log1p(x) / logDen, 0, 1) : 0.5;
        }
        return den === 0 ? 0.5 : clamp((v - lo) / den, 0, 1);
      },
      info,
    };
  }

  function drawScene(targetCtx, cam, W, H, opts) {
    const options = opts || {};
    const isInset = !!options.isInset;
    const tag = options.tag || S().activeTag;
    const fieldId = options.fieldId || S().fieldId;
    const themeNow = S().theme;
    const dpr = options.dpr || 1;

    targetCtx.save();
    targetCtx.setTransform(dpr, 0, 0, dpr, 0, 0);

    // 1. Ocean background
    const oceanTop = options.oceanColor || cssVar("--ocean-top") || (themeNow === "dark" ? "#162f33" : "#c7dcd6");
    const oceanBot = cssVar("--ocean-bottom") || (themeNow === "dark" ? "#1d3f40" : "#b2d1cc");
    const grad = targetCtx.createLinearGradient(0, 0, 0, H);
    grad.addColorStop(0, oceanTop);
    grad.addColorStop(1, oceanBot);
    targetCtx.fillStyle = grad;
    targetCtx.fillRect(0, 0, W, H);

    const st = S();
    const showHill = !isInset && (options.hillshade !== undefined ? options.hillshade : (st.layers.hillshade || (App.store.getViewCfg()?.show_hillshade)));

    // 2. Hillshade base map (Albers-aligned image)
    const hs = App.store.getHillshade();
    if (showHill && hs && hs.img) {
      const m = hs.meta;
      const [sx0, sy0] = worldToScreen(m.xmin, m.ymax, cam, W, H);
      const wpx = (m.xmax - m.xmin) * cam.scale;
      const hpx = (m.ymax - m.ymin) * cam.scale;
      targetCtx.save();
      targetCtx.globalAlpha = st.layers.hillshade ? 0.95 : 0.5;
      targetCtx.drawImage(hs.img, sx0, sy0, wpx, hpx);
      targetCtx.restore();
    }

    // 3. Hexagons (batched into color buckets for fast Canvas draw)
    const colInfo = getColorRampInfo(fieldId);
    const sideM = tag === "L25" ? 25000 : tag === "L12" ? 12500 : 6250;
    const sPx = sideM * cam.scale;
    const hexSpanPx = 2 * sPx;

    const blocks = App.store.getAvailableBlocks(tag);
    const worldVb = screenToWorld(0, H, cam, W, H).concat(screenToWorld(W, 0, cam, W, H)); // [wxL, wyB, wxR, wyT]
    const wxL = worldVb[0] - sideM, wxR = worldVb[2] + sideM, wyB = worldVb[1] - sideM, wyT = worldVb[3] + sideM;

    const bucketPaths = new Array(64).fill(null);
    const missingPath = new Path2D();
    const allVisPath = new Path2D();
    let visCount = 0;
    const visList = [];

    const bIdxLand = C().mColIdx.get("land_area_km2");
    for (const blk of blocks) {
      if (blk.b && (blk.b[2] < wxL || blk.b[0] > wxR || blk.b[3] < wyB || blk.b[1] > wyT)) continue;
      const n = blk.c.length;
      const vs = blk.v, ms = blk.m, cs = blk.c;
      for (let i = 0; i < n; i++) {
        const cx = cs[i][0], cy = cs[i][1];
        if (cx < wxL || cx > wxR || cy < wyB || cy > wyT) continue;
        // In SCS schematic inset, do not draw full-size 1624km² color blocks for tiny far-sea islet cells (<50 km² land);
        // their real island positions are marked with gold dots instead. Values remain clickable & queryable.
        if (isInset) {
          const la = ms[i] ? ms[i][7] : null;
          const zn = ms[i] ? ms[i][8] : null;
          if (zn === "scs" && la !== null && Number(la) < 50) continue;
        }
        const sx = (cx - cam.cx) * cam.scale + W / 2;
        const sy = (cam.cy - cy) * cam.scale + H / 2;
        if (sx < -hexSpanPx || sx > W + hexSpanPx || sy < -hexSpanPx || sy > H + hexSpanPx) continue;

        visCount++;
        if (options.collectVisible !== false) visList.push({ blk, i, cx, cy, sx, sy });

        const val = App.store.getCellVal(blk, i, fieldId);
        const destPath = (val === null) ? missingPath : null;
        if (val === null) {
          addHexToPath(missingPath, sx, sy, sPx);
          addHexToPath(allVisPath, sx, sy, sPx);
        } else {
          const bIdx = colorScale.idx(colInfo.tFor(val));
          let p = bucketPaths[bIdx];
          if (!p) { p = new Path2D(); bucketPaths[bIdx] = p; }
          addHexToPath(p, sx, sy, sPx);
          addHexToPath(allVisPath, sx, sy, sPx);
        }
      }
    }

    // fill missing first then color buckets
    targetCtx.fillStyle = missingPattern || "rgba(110,112,108,0.4)";
    targetCtx.fill(missingPath);

    for (let b = 0; b < 64; b++) {
      if (bucketPaths[b]) {
        targetCtx.fillStyle = colorScale.buckets[b];
        targetCtx.fill(bucketPaths[b]);
      }
    }

    // Optional hatch overlay to denote admin-statistic mapped/estimated fields
    if (!isInset && st.highlightAdminMapped && colInfo.info.hex_mapping && String(colInfo.info.hex_mapping).startsWith("admin_")) {
      targetCtx.save();
      targetCtx.fillStyle = estPattern;
      targetCtx.fill(allVisPath);
      targetCtx.restore();
    }

    // Hex border strokes when large enough on screen
    if (sPx >= 7) {
      const borderP = new Path2D();
      const vpx = 1;
      for (let i = 0; i < visList.length; i++) {
        const it = visList[i];
        addHexToPath(borderP, it.sx, it.sy, sPx);
      }
      targetCtx.strokeStyle = themeNow === "dark" ? "rgba(255, 232, 180, 0.16)" : "rgba(70, 50, 20, 0.22)";
      targetCtx.lineWidth = sPx > 30 ? 1.0 : 0.6;
      targetCtx.stroke(borderP);
    }

    // Selected hex highlight + neighbors ring (current tag or stored coords)
    const sel = st.selectedHex;
    if (sel && options.showSelection !== false) {
      let bestItem = null, bestD = Infinity;
      for (const it of visList) {
        const d = Math.hypot(it.cx - sel.cx, it.cy - sel.cy);
        if (d < bestD) { bestD = d; bestItem = it; }
      }
      if (bestItem && bestD < sideM * 1.5) {
        const [tsx, tsy] = [bestItem.sx, bestItem.sy];
        targetCtx.save();
        const hp = new Path2D();
        addHexToPath(hp, tsx, tsy, sPx);
        targetCtx.fillStyle = "rgba(255, 214, 102, 0.24)";
        targetCtx.fill(hp);
        targetCtx.strokeStyle = "#ffe08a";
        targetCtx.lineWidth = 3;
        targetCtx.shadowColor = "rgba(255, 214, 102, 0.75)";
        targetCtx.shadowBlur = 10;
        targetCtx.stroke(hp);
        targetCtx.shadowBlur = 0;
        // neighbor highlight (center distance ~ sqrt(3)*s)
        const nbP = new Path2D();
        const nbTarget = SQRT3 * sideM;
        for (const it of visList) {
          const d = Math.hypot(it.cx - bestItem.cx, it.cy - bestItem.cy);
          if (Math.abs(d - nbTarget) < sideM * 0.18) addHexToPath(nbP, it.sx, it.sy, sPx);
        }
        targetCtx.strokeStyle = "rgba(255, 224, 138, 0.75)";
        targetCtx.lineWidth = 1.6;
        targetCtx.stroke(nbP);
        targetCtx.restore();
      }
    }

    // 4. Vector overlays (lakes, rivers, coastline, national parks, admin boundaries, dashed lines)
    if (options.drawOverlays !== false) {
      drawVectorOverlays(targetCtx, cam, W, H, isInset, st, fieldId, colInfo);
    }

    // 5. Point overlays, cities, then a unified non-overlapping label pass on top
    if (!isInset && options.drawPoints !== false) {
      drawPointOverlays(targetCtx, cam, W, H, st);
      const forceBadges = !!(options.forceCitiesBadges || (App.store.getViewCfg()?.highlight_city_badges));
      let cityDots = [];
      if (st.layers.cities || options.forceCities) {
        cityDots = drawCitiesLayer(targetCtx, cam, W, H, forceBadges, false);
      }
      drawMapLabels(targetCtx, cam, W, H, {
        cityDots,
        citiesLayerOn: !!(st.layers.cities || options.forceCities),
        forceBadges,
        showCityLabels: options.showCityLabels !== false,
        noCollectToState: !!options.noCollectToState,
      });
    } else if (!isInset) {
      if (!options.noCollectToState) {
        lastLabelHits = [];
        lastLabelStats = { cityEligible: 0, cityDrawn: 0, adminDrawn: 0, sizeFiltered: 0, collisionDropped: 0, nonAlwaysOverlaps: 0, labels: [] };
      }
    } else if (st.layers.cities) {
      // draw city dots inside SCS inset too (Haikou, Sanya, Taipei etc if in bounds)
      drawCitiesLayer(targetCtx, cam, W, H, false, true);
    }

    targetCtx.restore();

    if (options.noCollectToState) {
      // export or auxiliary offscreen render: do not overwrite live interaction caches
    } else if (isInset) lastScsVisible = visList;
    else lastMainVisible = visList;
    lastHexPx = hexSpanPx;
    return { visCount };
  }

  function addHexToPath(p, sx, sy, rPx) {
    const r = rPx;
    p.moveTo(sx + hexOffsetUnit[0][0] * r, sy - hexOffsetUnit[0][1] * r);
    p.lineTo(sx + hexOffsetUnit[1][0] * r, sy - hexOffsetUnit[1][1] * r);
    p.lineTo(sx + hexOffsetUnit[2][0] * r, sy - hexOffsetUnit[2][1] * r);
    p.lineTo(sx + hexOffsetUnit[3][0] * r, sy - hexOffsetUnit[3][1] * r);
    p.lineTo(sx + hexOffsetUnit[4][0] * r, sy - hexOffsetUnit[4][1] * r);
    p.lineTo(sx + hexOffsetUnit[5][0] * r, sy - hexOffsetUnit[5][1] * r);
    p.closePath();
  }

  function drawPolyFeature(ctx, geom, cam, W, H, doFill, doStroke) {
    const polys = geom.type === "Polygon" ? [geom.coordinates] : geom.coordinates;
    ctx.beginPath();
    let hasPt = false;
    for (const poly of polys) {
      for (const ring of poly) {
        if (!ring || ring.length < 3) continue;
        // quick ring bbox check in world coords
        let rminX = Infinity, rminY = Infinity, rmaxX = -Infinity, rmaxY = -Infinity;
        for (let i = 0; i < ring.length; i++) {
          const x = ring[i][0], y = ring[i][1];
          if (x < rminX) rminX = x; if (x > rmaxX) rmaxX = x;
          if (y < rminY) rminY = y; if (y > rmaxY) rmaxY = y;
        }
        const wx0 = cam.cx - W / 2 / cam.scale, wx1 = cam.cx + W / 2 / cam.scale;
        const wy0 = cam.cy - H / 2 / cam.scale, wy1 = cam.cy + H / 2 / cam.scale;
        if (rmaxX < wx0 || rminX > wx1 || rmaxY < wy0 || rminY > wy1) continue;
        hasPt = true;
        ctx.moveTo((ring[0][0] - cam.cx) * cam.scale + W / 2, (cam.cy - ring[0][1]) * cam.scale + H / 2);
        for (let i = 1; i < ring.length; i++) {
          ctx.lineTo((ring[i][0] - cam.cx) * cam.scale + W / 2, (cam.cy - ring[i][1]) * cam.scale + H / 2);
        }
        ctx.closePath();
      }
    }
    if (!hasPt) return;
    if (doFill) ctx.fill("evenodd");
    if (doStroke) ctx.stroke();
  }

  function drawLineFeature(ctx, geom, cam, W, H) {
    const lines = geom.type === "LineString" ? [geom.coordinates] : geom.type === "MultiLineString" ? geom.coordinates : null;
    if (!lines) return;
    ctx.beginPath();
    for (const ln of lines) {
      if (!ln || ln.length < 2) continue;
      ctx.moveTo((ln[0][0] - cam.cx) * cam.scale + W / 2, (cam.cy - ln[0][1]) * cam.scale + H / 2);
      for (let i = 1; i < ln.length; i++) {
        ctx.lineTo((ln[i][0] - cam.cx) * cam.scale + W / 2, (cam.cy - ln[i][1]) * cam.scale + H / 2);
      }
    }
    ctx.stroke();
  }

  function ensureGeo(url) {
    const cur = C().geo.get(url);
    if (cur && typeof cur.then !== "function" && cur.features) return cur;
    if (!geoLoadHooks.has(url)) {
      geoLoadHooks.add(url);
      App.store.loadGeo(url).then(() => {
        geoLoadHooks.delete(url);
        requestRender();
      }).catch(() => { geoLoadHooks.delete(url); });
    }
    return null;
  }

  function drawGeoLayer(ctx, url, cam, W, H, style) {
    const g = ensureGeo(url);
    if (!g || !g.features) return;
    ctx.save();
    if (style.fillStyle) ctx.fillStyle = style.fillStyle;
    if (style.strokeStyle) ctx.strokeStyle = style.strokeStyle;
    ctx.lineWidth = style.lineWidth || 1;
    if (style.dash) ctx.setLineDash(style.dash);
    for (const f of g.features) {
      const b = geomBBox(f.geometry);
      if (!intersectsWorldView(b, cam, W, H)) continue;
      if (style.points) {
        drawPointsGeo(ctx, f.geometry, cam, W, H, style);
      } else {
        if (style.fillStyle && (f.geometry.type === "Polygon" || f.geometry.type === "MultiPolygon")) {
          drawPolyFeature(ctx, f.geometry, cam, W, H, true, !!style.strokeStyle);
        } else {
          drawLineFeature(ctx, f.geometry, cam, W, H);
        }
      }
    }
    ctx.restore();
  }

  function eachCoord(geom, cb) {
    if (!geom) return;
    if (geom.type === "Point") cb(geom.coordinates);
    else if (geom.type === "MultiPoint") geom.coordinates.forEach(cb);
  }

  function drawVectorOverlays(ctx, cam, W, H, isInset, st, fieldId, colInfo) {
    const dark = st.theme === "dark";
    // Lakes & rivers
    if (st.layers.hydro) {
      drawGeoLayer(ctx, "layers/lakes.geojson", cam, W, H, { fillStyle: dark ? "rgba(70,140,165,0.45)" : "rgba(110,170,200,0.55)", strokeStyle: dark ? "rgba(120,185,210,0.5)" : "rgba(50,110,150,0.6)", lineWidth: 0.8 });
      drawGeoLayer(ctx, "layers/rivers.geojson", cam, W, H, { strokeStyle: dark ? "rgba(110,185,215,0.45)" : "rgba(60,125,175,0.55)", lineWidth: cam.scale > 0.0006 ? 1.2 : 0.7 });
      drawGeoLayer(ctx, "layers/coastline.json", cam, W, H, { strokeStyle: dark ? "rgba(225,205,155,0.35)" : "rgba(80,95,80,0.55)", lineWidth: 0.8 });
    }

    // SCS dashed maritime reference lines (both main and inset when relevant)
    drawGeoLayer(ctx, "layers/scs_dashed_lines.json", cam, W, H, { strokeStyle: dark ? "rgba(236, 198, 115, 0.75)" : "rgba(140, 92, 22, 0.8)", lineWidth: isInset ? 1.8 : 1.4, dash: isInset ? [] : [6, 4] });

    if (isInset) {
      drawGeoLayer(ctx, "layers/scs_islands.json", cam, W, H, { fillStyle: dark ? "rgba(232, 205, 132, 0.9)" : "rgba(198, 166, 98, 0.95)", strokeStyle: dark ? "rgba(255,235,170,0.95)" : "rgba(105,75,25,0.9)", lineWidth: 0.8 });
      // Mark representative point of each NE island polygon with a tiny gold dot so micro-islets remain visible without false size
      const miG = C().geo.get("layers/scs_islands.json");
      if (miG && miG.features) {
        ctx.save();
        ctx.fillStyle = "#f2cf6b";
        for (const f of miG.features) {
          const b = geomBBox(f.geometry);
          if (!intersectsWorldView(b, cam, W, H)) continue;
          const cxm = (b[0] + b[2]) / 2, cym = (b[1] + b[3]) / 2;
          const px = (cxm - cam.cx) * cam.scale + W / 2, py = (cam.cy - cym) * cam.scale + H / 2;
          ctx.beginPath(); ctx.arc(px, py, 1.8, 0, Math.PI * 2); ctx.fill();
        }
        ctx.restore();
      }
      drawGeoLayer(ctx, "geo/scs_admin_alb.json", cam, W, H, { strokeStyle: "rgba(255, 216, 130, 0.9)", lineWidth: 1.1 });
      return;
    }

    // National parks vectorized polygons
    if (st.layers.national_parks) {
      drawGeoLayer(ctx, "layers/national_parks.geojson", cam, W, H, { fillStyle: "rgba(88, 178, 116, 0.28)", strokeStyle: "rgba(120, 225, 155, 0.9)", lineWidth: 1.4 });
    }

    // Administrative boundaries (point overlays drawn on top separately)
    if (st.layers.county_borders) {
      const provsInView = visibleProvinceCodes(cam, W, H);
      provsInView.forEach((pc) => {
        if (NON_MAINLAND_PC.has(pc)) return;
        drawGeoLayer(ctx, `geo/counties_alb/${pc}.json`, cam, W, H, { strokeStyle: dark ? "rgba(235, 218, 175, 0.26)" : "rgba(90, 70, 40, 0.3)", lineWidth: 0.7 });
      });
    }

    if (st.layers.townships) {
      if (!townshipToastShown) {
        townshipToastShown = true;
        App.util.toast("提示：当前乡镇面为 OSM 众包部分覆盖，非全国完整名录", "warn", 4200);
      }
      const provsInView = visibleProvinceCodes(cam, W, H);
      provsInView.forEach((pc) => {
        if (NON_MAINLAND_PC.has(pc)) return;
        drawGeoLayer(ctx, `geo/townships_alb/${pc}.json`, cam, W, H, { fillStyle: dark ? "rgba(160, 210, 195, 0.07)" : "rgba(80, 140, 110, 0.08)", strokeStyle: dark ? "rgba(140, 215, 195, 0.45)" : "rgba(40, 110, 90, 0.5)", lineWidth: 0.8 });
      });
    }

    if (st.layers.prefecture_borders) {
      drawGeoLayer(ctx, "geo/prefectures_alb.json", cam, W, H, { strokeStyle: dark ? "rgba(238, 210, 145, 0.42)" : "rgba(95, 70, 30, 0.45)", lineWidth: cam.scale > 0.0006 ? 1.1 : 0.7, dash: cam.scale > 0.0006 ? [] : [4, 3] });
    }
    if (st.layers.province_borders) {
      drawGeoLayer(ctx, "geo/provinces_alb.json", cam, W, H, { strokeStyle: dark ? "rgba(245, 210, 125, 0.88)" : "rgba(120, 75, 18, 0.85)", lineWidth: 1.6 });
    }

    // Highlight selected admin polygon on top
    if (st.selectedAdmin) {
      drawSelectedAdminOutline(ctx, cam, W, H);
    }

    // Typhoon tracks overlay
    if (st.layers.typhoon_tracks) {
      drawGeoLayer(ctx, "layers/typhoon_tracks.json", cam, W, H, { strokeStyle: dark ? "rgba(165, 140, 240, 0.45)" : "rgba(95, 60, 180, 0.45)", lineWidth: 1.0 });
    }
  }

  function drawSelectedAdminOutline(ctx, cam, W, H) {
    const sa = S().selectedAdmin;
    let url = null;
    if (sa.level === "province") url = "geo/provinces_alb.json";
    else if (sa.level === "prefecture") url = "geo/prefectures_alb.json";
    else if (sa.level === "county") {
      const pc = sa.adcode.slice(0, 2) + "0000";
      // municipalities use own code 2 prefix too (e.g. 110000), direct-prov counties use province code first 2 digits
      url = `geo/counties_alb/${pc}.json`;
    }
    if (!url) return;
    const g = C().geo.get(url);
    if (!g || typeof g.then !== "undefined" || !g.features) {
      if (!selectedAdminGeoLoaded[url]) {
        selectedAdminGeoLoaded[url] = true;
        App.store.loadGeo(url).then(() => { selectedAdminGeoLoaded[url] = false; requestRender(); }).catch(() => { selectedAdminGeoLoaded[url] = false; });
      }
      return;
    }
    ctx.save();
    ctx.fillStyle = "rgba(255, 214, 102, 0.16)";
    ctx.strokeStyle = "#ffd666";
    ctx.lineWidth = 2.6;
    ctx.shadowColor = "rgba(255, 214, 102, 0.8)";
    ctx.shadowBlur = 8;
    for (const f of g.features) {
      if (String(f.properties.adcode) !== String(sa.adcode)) continue;
      drawPolyFeature(ctx, f.geometry, cam, W, H, true, true);
    }
    ctx.restore();
  }

  function visibleProvinceCodes(cam, W, H) {
    const g = C().geo.get("geo/provinces_alb.json");
    const out = [];
    if (!g) return out;
    for (const f of g.features) {
      if (intersectsWorldView(geomBBox(f.geometry), cam, W, H)) out.push(String(f.properties.adcode));
    }
    return out;
  }

  function drawPointsGeo(ctx, geom, cam, W, H, style) {
    eachCoord(geom, (c) => {
      const sx = (c[0] - cam.cx) * cam.scale + W / 2;
      const sy = (cam.cy - c[1]) * cam.scale + H / 2;
      if (sx < -20 || sx > W + 20 || sy < -20 || sy > H + 20) return;
      style.drawSymbol(sx, sy);
    });
  }

  function drawPointOverlays(ctx, cam, W, H, st) {
    // Power plants: lightning diamond badges
    if (st.layers.power_plants) {
      const srcColors = { coal: "#5c4033", hydro: "#4aa3c7", nuclear: "#b478e0", gas: "#e69a43", oil: "#5a4b3a", solar: "#f0cf4d", wind: "#8fd6c2" };
      drawGeoLayer(ctx, "layers/power_plants.geojson", cam, W, H, {
        points: true,
        drawSymbol: (sx, sy) => {
          ctx.fillStyle = "#f0c94c";
          ctx.strokeStyle = "rgba(20,25,20,0.85)";
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(sx + 2, sy - 6); ctx.lineTo(sx - 4, sy + 1); ctx.lineTo(sx, sy + 1); ctx.lineTo(sx - 2, sy + 6); ctx.lineTo(sx + 4, sy - 1); ctx.lineTo(sx, sy - 1); ctx.closePath();
          ctx.fill(); ctx.stroke();
        },
      });
    }

    // Airports: cross-wing symbol
    if (st.layers.airports) {
      drawGeoLayer(ctx, "layers/airports.geojson", cam, W, H, {
        points: true,
        drawSymbol: (sx, sy) => {
          ctx.fillStyle = "#eef6fc";
          ctx.strokeStyle = "rgba(18,40,58,0.9)";
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(sx - 1.2, sy - 6); ctx.lineTo(sx + 1.2, sy - 6); ctx.lineTo(sx + 1.2, sy - 1.5);
          ctx.lineTo(sx + 6.5, sy); ctx.lineTo(sx + 6.5, sy + 1.6); ctx.lineTo(sx + 1.2, sy + 1.2);
          ctx.lineTo(sx + 1.2, sy + 5); ctx.lineTo(sx - 1.2, sy + 5); ctx.lineTo(sx - 1.2, sy + 1.2);
          ctx.lineTo(sx - 6.5, sy + 1.6); ctx.lineTo(sx - 6.5, sy); ctx.lineTo(sx - 1.2, sy - 1.5); ctx.closePath();
          ctx.fill(); ctx.stroke();
        },
      });
    }

    // Ports: square anchor badge
    if (st.layers.ports) {
      drawGeoLayer(ctx, "layers/ports.geojson", cam, W, H, {
        points: true,
        drawSymbol: (sx, sy) => {
          ctx.fillStyle = "#1f4c68";
          ctx.strokeStyle = "#ffd77e";
          ctx.lineWidth = 1.4;
          ctx.beginPath(); ctx.rect(sx - 5, sy - 5, 10, 10); ctx.fill(); ctx.stroke();
          ctx.fillStyle = "#ffd77e";
          ctx.beginPath(); ctx.arc(sx, sy, 2.2, 0, Math.PI * 2); ctx.fill();
        },
      });
    }

    // Quarries: brown triangles
    if (st.layers.quarries) {
      drawGeoLayer(ctx, "layers/quarries_top.geojson", cam, W, H, {
        fillStyle: "rgba(140, 86, 44, 0.35)",
        strokeStyle: "rgba(92, 52, 22, 0.65)",
        lineWidth: 0.6,
      });
    }

    // Earthquakes M>=6: red concentric circles
    if (st.layers.earthquakes) {
      const g = C().geo.get("layers/earthquakes_m6.geojson");
      if (g && g.features) {
        ctx.save();
        for (const f of g.features) {
          const b = geomBBox(f.geometry);
          if (!intersectsWorldView(b, cam, W, H)) continue;
          const c = f.geometry.coordinates;
          const sx = (c[0] - cam.cx) * cam.scale + W / 2, sy = (cam.cy - c[1]) * cam.scale + H / 2;
          const mag = Number(f.properties.mag) || 6;
          const rad = Math.max(4, 4 + (mag - 6) * 2.6);
          ctx.beginPath(); ctx.arc(sx, sy, rad, 0, Math.PI * 2);
          ctx.strokeStyle = "rgba(255, 92, 70, 0.85)"; ctx.lineWidth = 1.5; ctx.stroke();
          ctx.beginPath(); ctx.arc(sx, sy, rad * 0.5, 0, Math.PI * 2);
          ctx.fillStyle = "rgba(255, 70, 50, 0.85)"; ctx.fill();
        }
        ctx.restore();
      }
    }
  }

  function cityDotRadius(rk, isCityView) {
    return isCityView ? (rk >= 5 ? 7.5 : rk === 4 ? 6.5 : 5.5) : (rk >= 5 ? 5.2 : rk === 4 ? 4.4 : 3.2);
  }

  function drawCitiesLayer(ctx, cam, W, H, forceBadges, isInset) {
    const doc = C().citiesDoc;
    if (!doc || !doc.cities) return [];
    const st = S();
    const isCityView = !!forceBadges;
    const cands = [];
    for (const c of doc.cities) {
      if (isInset && (c.lat > 22 || c.lat < 3)) continue;
      const sx = (c.x - cam.cx) * cam.scale + W / 2;
      const sy = (cam.cy - c.y) * cam.scale + H / 2;
      if (sx < -20 || sx > W + 20 || sy < -20 || sy > H + 20) continue;
      const rk = CITY_TIER_RANK[c.tier_code] || 2;
      cands.push({ c, sx, sy, rk, r: cityDotRadius(rk, isCityView) });
    }
    // Draw smaller tiers first so larger tiers sit on top; selected/hovered rings drawn last
    cands.sort((a, b) => (a.rk - b.rk) || String(a.c.id).localeCompare(String(b.c.id)));

    ctx.save();
    for (const { c, sx, sy, r, rk } of cands) {
      const fillCol = isCityView ? c.primary_color : (rk >= 5 ? "#f3d586" : "rgba(245, 236, 210, 0.9)");
      ctx.beginPath();
      ctx.arc(sx, sy, r, 0, Math.PI * 2);
      ctx.fillStyle = fillCol;
      ctx.fill();
      ctx.lineWidth = 1.2;
      ctx.strokeStyle = "rgba(15, 28, 22, 0.9)";
      ctx.stroke();

      if (isCityView && (rk >= 5 || c.tier_code === "hk_sar" || c.tier_code === "mo_sar" || c.tier_code === "tw_city")) {
        ctx.beginPath(); ctx.arc(sx, sy, r + 3, 0, Math.PI * 2);
        ctx.strokeStyle = c.tier_code === "tw_city" || c.tier_code === "hk_sar" || c.tier_code === "mo_sar" ? "#9fe3e8" : "#ffd76e";
        ctx.lineWidth = 1.5; ctx.stroke();
      }
    }

    for (const { c, sx, sy, r } of cands) {
      const isSel = c.id === st.selectedCityId, isHov = c.id === hoveredCityId;
      if (!isSel && !isHov) continue;
      ctx.save();
      ctx.strokeStyle = isSel ? "#ffe08a" : "rgba(255, 224, 138, 0.85)";
      ctx.lineWidth = isSel ? 2.4 : 1.8;
      ctx.shadowColor = "rgba(255, 214, 102, 0.85)";
      ctx.shadowBlur = 8;
      ctx.beginPath(); ctx.arc(sx, sy, r + 5.5, 0, Math.PI * 2); ctx.stroke();
      if (isSel) {
        ctx.shadowBlur = 0;
        ctx.lineWidth = 1.1;
        ctx.strokeStyle = "rgba(255, 224, 138, 0.55)";
        ctx.beginPath(); ctx.arc(sx, sy, r + 10, 0, Math.PI * 2); ctx.stroke();
      }
      ctx.restore();
    }
    ctx.restore();
    return cands;
  }

  function buildPrimaryProvCapitals(cities) {
    const bestByProv = new Map();
    for (const c of cities) {
      if (c.tier_code !== "prov_capital") continue;
      const pk = String(c.prov_code || c.prov_name || "");
      const cur = bestByProv.get(pk);
      const pop = Number.isFinite(Number(c.pop_max)) ? Number(c.pop_max) : 0;
      const curPop = cur && Number.isFinite(Number(cur.pop_max)) ? Number(cur.pop_max) : 0;
      if (!cur || pop > curPop || (pop === curPop && String(c.id) < String(cur.id))) bestByProv.set(pk, c);
    }
    return new Set(Array.from(bestByProv.values()).map((c) => c.id));
  }

  function cityLabelPolicy(c, primaryProvCaps) {
    const tc = c.tier_code;
    if (tc === "capital" || tc === "capital_muni") return { lr: 60, minScale: 0 };
    if (tc === "prov_capital") {
      // NE marks extra Admin-1 capitals (e.g. Fushun alongside Shenyang, Zhaotong alongside Kunming);
      // label priority favors the province's highest pop_max center without altering raw NE tier fields.
      if (!primaryProvCaps || primaryProvCaps.has(c.id)) return { lr: 50, minScale: 0 };
      return { lr: 40, minScale: 0.00036 };
    }
    if (tc === "muni" || tc === "hk_sar" || tc === "mo_sar") return { lr: 50, minScale: 0 };
    if (tc === "tw_city") {
      if (c.featurecla === "Admin-0 capital") return { lr: 50, minScale: 0 };
      if (c.featurecla === "Admin-1 capital") return { lr: 38, minScale: 0.00034 };
      return { lr: 22, minScale: 0.0020 };
    }
    if (tc === "tier1m") return { lr: 40, minScale: 0.00036 };
    if (tc === "tier200k") return { lr: 30, minScale: 0.0008 };
    return { lr: 20, minScale: 0.0020 };
  }

  function pointInRing(x, y, ring) {
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const xi = ring[i][0], yi = ring[i][1], xj = ring[j][0], yj = ring[j][1];
      if (((yi > y) !== (yj > y)) && (x < ((xj - xi) * (y - yi)) / (yj - yi) + xi)) inside = !inside;
    }
    return inside;
  }

  function ringAreaCentroid(ring) {
    let a2 = 0, cx = 0, cy = 0;
    for (let i = 0, n = ring.length; i < n; i++) {
      const p1 = ring[i], p2 = ring[(i + 1) % n];
      const cr = p1[0] * p2[1] - p2[0] * p1[1];
      a2 += cr; cx += (p1[0] + p2[0]) * cr; cy += (p1[1] + p2[1]) * cr;
    }
    const area = a2 / 2;
    if (Math.abs(area) < 1e-6) return { area: 0, cx: ring[0] ? ring[0][0] : 0, cy: ring[0] ? ring[0][1] : 0 };
    return { area, cx: cx / (6 * area), cy: cy / (6 * area) };
  }

  function pointInPolyRings(x, y, poly) {
    if (!poly || !poly.length || !pointInRing(x, y, poly[0])) return false;
    for (let k = 1; k < poly.length; k++) if (pointInRing(x, y, poly[k])) return false;
    return true;
  }

  function horizontalInteriorMid(poly, y) {
    const xs = [];
    for (const ring of poly) {
      if (!ring) continue;
      for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
        const y1 = ring[j][1], y2 = ring[i][1];
        if ((y1 <= y && y2 > y) || (y2 <= y && y1 > y)) {
          const x1 = ring[j][0], x2 = ring[i][0];
          xs.push(x1 + ((y - y1) * (x2 - x1)) / (y2 - y1));
        }
      }
    }
    xs.sort((a, b) => a - b);
    let best = null, bestW = 0;
    for (let k = 0; k + 1 < xs.length; k += 2) {
      const w = xs[k + 1] - xs[k];
      if (w > bestW) { bestW = w; best = (xs[k] + xs[k + 1]) / 2; }
    }
    return best;
  }

  function geomLabelMeta(geom) {
    if (!geom || typeof geom !== "object") return null;
    if (ADMIN_GEOM_META.has(geom)) return ADMIN_GEOM_META.get(geom);
    const polys = geom.type === "Polygon" ? [geom.coordinates] : geom.type === "MultiPolygon" ? geom.coordinates : [];
    let totalArea = 0, bestPoly = null, bestA = -1, bestC = null;
    for (const poly of polys) {
      if (!poly || !poly.length || !poly[0] || poly[0].length < 3) continue;
      const ac = ringAreaCentroid(poly[0]);
      const a = Math.abs(ac.area);
      let pArea = a;
      for (let h = 1; h < poly.length; h++) {
        if (poly[h] && poly[h].length >= 3) pArea -= Math.abs(ringAreaCentroid(poly[h]).area);
      }
      totalArea += Math.max(0, pArea);
      if (a > bestA) { bestA = a; bestPoly = poly; bestC = ac; }
    }
    let out = null;
    if (bestPoly) {
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const pt of bestPoly[0]) {
        if (pt[0] < minX) minX = pt[0]; if (pt[0] > maxX) maxX = pt[0];
        if (pt[1] < minY) minY = pt[1]; if (pt[1] > maxY) maxY = pt[1];
      }
      let px = bestC.cx, py = bestC.cy;
      if (!pointInPolyRings(px, py, bestPoly)) {
        const h = Math.max(1, maxY - minY);
        const fracs = [0, -0.05, 0.05, -0.12, 0.12, -0.22, 0.22, -0.32, 0.32];
        let found = false;
        for (const f of fracs) {
          const yy = py + h * f;
          const mx = horizontalInteriorMid(bestPoly, yy);
          if (mx !== null && Number.isFinite(mx)) { px = mx; py = yy; found = true; break; }
        }
        if (!found) { px = (minX + maxX) / 2; py = (minY + maxY) / 2; }
      }
      out = { x: px, y: py, area: Math.max(totalArea, 1), spanW: maxX - minX, spanH: maxY - minY };
    }
    ADMIN_GEOM_META.set(geom, out);
    return out;
  }

  function overlapAreaRect(x0, y0, x1, y1, b) {
    const w = Math.min(x1, b.x1) - Math.max(x0, b.x0);
    const h = Math.min(y1, b.y1) - Math.max(y0, b.y0);
    return w > 0 && h > 0 ? w * h : 0;
  }

  function placeLabels(ctx, items, W, H, dotObstacles, session) {
    items.sort((a, b) => {
      const aa = a.always ? 1 : 0, bb = b.always ? 1 : 0;
      if (aa !== bb) return bb - aa;
      if (a.priority !== b.priority) return b.priority - a.priority;
      if ((b.eqPx || 0) !== (a.eqPx || 0)) return (b.eqPx || 0) - (a.eqPx || 0);
      return a.key.localeCompare(b.key);
    });

    const placed = session.placed;
    const drawList = session.drawList;
    const stats = session.stats;

    for (const item of items) {
      ctx.font = item.font;
      const tw = ctx.measureText(item.text).width;
      const bw = Math.ceil(tw + (item.useBox ? item.padX * 2 : 4));
      const bh = item.boxH;
      if (item.minSizeOk && !item.always && !item.minSizeOk(bw)) {
        stats.sizeFiltered++;
        continue;
      }
      const padX = item.useBox ? 2.5 : 5;
      const padY = item.useBox ? 2 : 3.5;
      const ax = item.ax, ay = item.ay, r = item.r || 0;
      let offsets;
      if (item.offsetMode === "point") {
        const gap = r + 5;
        offsets = [
          [gap, -bh / 2], [-gap - bw, -bh / 2], [-bw / 2, -gap - bh], [-bw / 2, gap],
          [gap * 0.8, -gap - bh * 0.85], [gap * 0.8, gap * 0.7],
          [-gap * 0.8 - bw, -gap - bh * 0.85], [-gap * 0.8 - bw, gap * 0.7],
          [gap + 20, -bh / 2], [-gap - 20 - bw, -bh / 2], [-bw / 2, -gap - 20 - bh], [-bw / 2, gap + 20],
          [-bw / 2, -bh / 2],
        ];
      } else {
        offsets = [
          [-bw / 2, -bh / 2], [-bw / 2, -bh / 2 - 18], [-bw / 2, -bh / 2 + 18],
          [-bw / 2, -bh / 2 - 34], [-bw / 2, -bh / 2 + 34],
          [-bw / 2 - bw * 0.28, -bh / 2], [-bw / 2 + bw * 0.28, -bh / 2],
          [-bw / 2 - bw * 0.28, -bh / 2 - 18], [-bw / 2 + bw * 0.28, -bh / 2 + 18],
        ];
      }

      let best = null, bestScore = Infinity;
      for (let idx = 0; idx < offsets.length; idx++) {
        const bx = ax + offsets[idx][0], by = ay + offsets[idx][1];
        const x0 = bx - padX, y0 = by - padY, x1 = bx + bw + padX, y1 = by + bh + padY;
        const strictIn = bx >= 6 && by >= 6 && bx + bw <= W - 6 && by + bh <= H - 6;
        const looseIn = bx + bw >= 24 && bx <= W - 24 && by + bh >= 12 && by <= H - 12;
        if (!item.always && !strictIn) continue;
        if (item.always && !looseIn) continue;

        let hitBlocked = false;
        const blocked = session.blockedRects || [];
        for (let bi = 0; bi < blocked.length; bi++) {
          const br = blocked[bi];
          if (!(x1 <= br.x0 || x0 >= br.x1 || y1 <= br.y0 || y0 >= br.y1)) { hitBlocked = true; break; }
        }
        if (!item.always && hitBlocked) continue;

        let ovCount = 0, ovArea = 0;
        for (let k = 0; k < placed.length; k++) {
          const a = overlapAreaRect(x0, y0, x1, y1, placed[k]);
          if (a > 0) { ovCount++; ovArea += a; }
        }
        let dotPen = 0;
        const ccx = bx + bw / 2, ccy = by + bh / 2, halfW = bw / 2, halfH = bh / 2;
        for (let k = 0; k < dotObstacles.length; k++) {
          const d = dotObstacles[k];
          if (Math.abs(d.sx - ccx) > halfW + d.r || Math.abs(d.sy - ccy) > halfH + d.r) continue;
          const nx = clamp(d.sx, bx, bx + bw), ny = clamp(d.sy, by, by + bh);
          const dd = Math.hypot(d.sx - nx, d.sy - ny);
          if (dd < d.r) dotPen += 6000 + (d.r - dd) * 800;
        }

        if (!item.always) {
          if (ovCount > 0) continue;
          const sc = dotPen + idx * 150;
          if (sc < bestScore) { bestScore = sc; best = { bx, by, bw, bh }; }
        } else {
          const sc = (strictIn ? 0 : 5e6) + (hitBlocked ? 3e6 : 0) + ovCount * 1e7 + ovArea * 50 + dotPen + idx * 150;
          if (sc < bestScore) { bestScore = sc; best = { bx, by, bw, bh }; }
        }
      }

      if (!best) {
        stats.collisionDropped++;
        continue;
      }
      const box = { x0: best.bx - padX, y0: best.by - padY, x1: best.bx + best.bw + padX, y1: best.by + best.bh + padY, always: !!item.always };
      placed.push(box);
      drawList.push({ item, bx: best.bx, by: best.by, bw: best.bw, bh: best.bh });
    }
  }

  function finalizeLabelLayout(ctx, session) {
    const { drawList, stats } = session;
    const normalBoxes = drawList.filter((d) => !d.item.always);
    for (let i = 0; i < normalBoxes.length; i++) {
      for (let j = i + 1; j < normalBoxes.length; j++) {
        const a = normalBoxes[i], b = normalBoxes[j];
        if (overlapAreaRect(a.bx, a.by, a.bx + a.bw, a.by + a.bh, { x0: b.bx, y0: b.by, x1: b.bx + b.bw, y1: b.by + b.bh }) > 0) {
          stats.nonAlwaysOverlaps++;
        }
      }
    }

    ctx.save();
    const paintOrder = drawList.slice().sort((a, b) => {
      const pa = a.item.always ? (a.item.isSelected ? 2 : 1) : 0;
      const pb = b.item.always ? (b.item.isSelected ? 2 : 1) : 0;
      return pa - pb;
    });
    for (const d of paintOrder) drawOneLabel(ctx, d);
    ctx.restore();

    stats.drawn = drawList.length;
    stats.labels = drawList.map((d) => ({ text: d.item.text, kind: d.item.kind, level: d.item.level || null, tier: d.item.tier || null, always: !!d.item.always }));
    return { drawList, stats };
  }

  function drawOneLabel(ctx, d) {
    const { item, bx, by, bw, bh } = d;
    ctx.font = item.font;
    if (item.useBox) {
      if (item.r > 0) {
        const nx = clamp(item.ax, bx, bx + bw), ny = clamp(item.ay, by, by + bh);
        const dist = Math.hypot(nx - item.ax, ny - item.ay);
        if (dist > item.r + 6.5) {
          const ux = (nx - item.ax) / dist, uy = (ny - item.ay) / dist;
          ctx.beginPath();
          ctx.moveTo(item.ax + ux * (item.r + 1), item.ay + uy * (item.r + 1));
          ctx.lineTo(nx, ny);
          ctx.strokeStyle = item.always ? "#ffd76e" : item.borderColor;
          ctx.lineWidth = 1;
          ctx.stroke();
        }
      }
      ctx.fillStyle = item.bgColor;
      ctx.fillRect(bx, by, bw, bh);
      ctx.strokeStyle = item.borderColor;
      ctx.lineWidth = item.always ? 1.5 : 1;
      ctx.strokeRect(bx + 0.5, by + 0.5, bw - 1, bh - 1);
      ctx.fillStyle = item.textColor;
      ctx.textBaseline = "middle";
      if (item.offsetMode === "area") {
        ctx.textAlign = "center";
        ctx.fillText(item.text, bx + bw / 2, by + bh / 2 + 0.5);
      } else {
        ctx.textAlign = "left";
        ctx.fillText(item.text, bx + item.padX, by + bh / 2 + 0.5);
      }
    } else {
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.lineJoin = "round";
      ctx.strokeStyle = item.haloColor;
      ctx.lineWidth = 3.6;
      ctx.strokeText(item.text, bx + bw / 2, by + bh / 2 + 0.5);
      ctx.fillStyle = item.textColor;
      ctx.fillText(item.text, bx + bw / 2, by + bh / 2 + 0.5);
    }
  }

  function collectAdminLabelItems(ctx, cam, W, H, st, dark) {
    const items = [];
    if (st.layers.admin_labels === false) return items;
    const mode = st.adminLabelLevel || "auto";
    let primaryLevel = mode;
    if (mode === "auto") primaryLevel = cam.scale < 0.00065 ? "province" : cam.scale < 0.0022 ? "prefecture" : "county";

    const styles = {
      province: {
        font: 'bold 13px "Songti SC", "STSong", "PingFang SC", serif',
        textColor: dark ? "#f7e4b8" : "#5b3d12",
        haloColor: dark ? "rgba(12, 24, 20, 0.90)" : "rgba(252, 246, 228, 0.95)",
        boxH: 20, priority: 55,
      },
      prefecture: {
        font: '600 12px "PingFang SC", "Hiragino Sans GB", sans-serif',
        textColor: dark ? "#e8f0e4" : "#26352c",
        haloColor: dark ? "rgba(14, 28, 24, 0.90)" : "rgba(252, 248, 236, 0.94)",
        boxH: 18, priority: 45,
      },
      county: {
        font: '11px "PingFang SC", "Hiragino Sans GB", sans-serif',
        textColor: dark ? "#dce8de" : "#3a463a",
        haloColor: dark ? "rgba(14, 28, 24, 0.88)" : "rgba(252, 248, 236, 0.92)",
        boxH: 17, priority: 35,
      },
    };

    const byKey = new Map();
    const pushFeature = (f, level, isSel, prioOverride) => {
      if (!f || !f.geometry) return;
      const adcode = String(f.properties?.adcode || "");
      const name = String(f.properties?.name || App.store.codeToName(adcode) || "");
      if (!adcode || !name) return;
      const b = geomBBox(f.geometry);
      if (!isSel && !intersectsWorldView(b, cam, W, H)) return;
      const meta = geomLabelMeta(f.geometry);
      if (!meta) return;
      const sx = (meta.x - cam.cx) * cam.scale + W / 2, sy = (cam.cy - meta.y) * cam.scale + H / 2;
      if (!isSel && (sx < -60 || sx > W + 60 || sy < -60 || sy > H + 60)) return;
      const key = "A|" + level + "|" + adcode;
      const stDef = styles[level] || styles.county;
      const eqPx = Math.sqrt(meta.area) * cam.scale;
      const spanPx = Math.max(meta.spanW * cam.scale, meta.spanH * cam.scale * 0.8);
      const selNow = isSel || (st.selectedAdmin && String(st.selectedAdmin.adcode) === adcode && st.selectedAdmin.level === level);
      const item = {
        key, kind: "admin", level, text: name,
        ax: sx, ay: sy, r: 0, offsetMode: "area",
        useBox: !!selNow,
        font: stDef.font, textColor: selNow ? "#fff6da" : stDef.textColor,
        bgColor: "rgba(46, 35, 12, 0.95)", borderColor: "#ffd76e", haloColor: stDef.haloColor,
        boxH: selNow ? 20 : stDef.boxH, padX: 6,
        priority: prioOverride !== undefined ? prioOverride : stDef.priority,
        always: !!selNow, isSelected: !!selNow,
        eqPx,
        minSizeOk: (bw) => eqPx >= 18 && spanPx >= 26 && spanPx >= Math.min(bw * 0.5, 64),
        admin: { level, adcode, name },
      };
      if (byKey.has(key)) {
        if (selNow) byKey.set(key, item);
      } else {
        byKey.set(key, item);
      }
    };

    if (primaryLevel === "province" || primaryLevel === "prefecture") {
      const pg = ensureGeo("geo/provinces_alb.json");
      if (pg && primaryLevel === "province") {
        for (const f of pg.features) pushFeature(f, "province", false);
      }
      if (primaryLevel === "prefecture") {
        if (pg) {
          for (const f of pg.features) {
            const ad = String(f.properties?.adcode || "");
            if (MUNI_SAR_TW_PROVS.has(ad)) pushFeature(f, "province", false, styles.province.priority - 8);
          }
        }
        const fg = ensureGeo("geo/prefectures_alb.json");
        if (fg) for (const f of fg.features) pushFeature(f, "prefecture", false);
      }
    } else if (primaryLevel === "county") {
      const provs = visibleProvinceCodes(cam, W, H);
      for (const pc of provs) {
        if (NON_MAINLAND_PC.has(pc)) continue;
        const cg = ensureGeo(`geo/counties_alb/${pc}.json`);
        if (cg) for (const f of cg.features) pushFeature(f, "county", false);
      }
    }

    const sa = st.selectedAdmin;
    if (sa && sa.adcode && sa.name) {
      const lv = sa.level, ad = String(sa.adcode);
      const key = "A|" + lv + "|" + ad;
      if (!byKey.has(key)) {
        let g = null;
        if (lv === "province") g = ensureGeo("geo/provinces_alb.json");
        else if (lv === "prefecture") g = ensureGeo("geo/prefectures_alb.json");
        else if (lv === "county") {
          const pc = ad.slice(0, 2) + "0000";
          if (!NON_MAINLAND_PC.has(pc)) g = ensureGeo(`geo/counties_alb/${pc}.json`);
        }
        if (g) {
          const f = g.features.find((ft) => String(ft.properties?.adcode) === ad);
          if (f) pushFeature(f, lv, true);
        }
      }
    }

    for (const it of byKey.values()) items.push(it);
    return items;
  }

  function drawMapLabels(ctx, cam, W, H, opts) {
    const st = S();
    const dark = st.theme !== "light";
    const adminItems = collectAdminLabelItems(ctx, cam, W, H, st, dark);
    const cityItems = [];
    let cityEligible = 0;

    const showCityLayer = opts.citiesLayerOn && st.layers.city_labels !== false && opts.showCityLabels !== false;
    if (showCityLayer) {
      const doc = C().citiesDoc;
      if (doc && doc.cities) {
        const primaryProvCaps = buildPrimaryProvCapitals(doc.cities);
        for (const c of doc.cities) {
          const sx = (c.x - cam.cx) * cam.scale + W / 2, sy = (cam.cy - c.y) * cam.scale + H / 2;
          if (sx < -20 || sx > W + 20 || sy < -20 || sy > H + 20) continue;
          const pol = cityLabelPolicy(c, primaryProvCaps);
          const isSel = c.id === st.selectedCityId, isHov = c.id === hoveredCityId;
          const eligible = isSel || isHov || opts.forceBadges || cam.scale >= pol.minScale;
          if (!eligible) continue;
          cityEligible++;
          const rk = CITY_TIER_RANK[c.tier_code] || 2;
          const r = cityDotRadius(rk, opts.forceBadges);
          const bigFont = isSel || isHov || rk >= 5;
          cityItems.push({
            key: "C|" + c.id, kind: "city", tier: c.tier_code, text: c.name,
            ax: sx, ay: sy, r, offsetMode: "point", useBox: true,
            font: bigFont ? 'bold 12px "PingFang SC", "Hiragino Sans GB", sans-serif' : rk === 4 ? '12px "PingFang SC", "Hiragino Sans GB", sans-serif' : '11px "PingFang SC", "Hiragino Sans GB", sans-serif',
            textColor: isSel || isHov ? "#fff6da" : "#fdf3d5",
            bgColor: isSel || isHov ? "rgba(46, 35, 12, 0.96)" : (dark ? "rgba(12, 24, 20, 0.80)" : "rgba(20, 36, 30, 0.86)"),
            borderColor: isSel || isHov ? "#ffd76e" : (dark ? "rgba(226, 193, 124, 0.32)" : "rgba(226, 193, 124, 0.50)"),
            boxH: rk >= 4 || isSel || isHov ? 18 : 16, padX: 5,
            priority: isSel ? 10000 : isHov ? 9990 : pol.lr,
            always: isSel || isHov, isSelected: isSel,
            city: c,
          });
        }
      }
    }

    const dotObstacles = (opts.cityDots || []).map((d) => ({ sx: d.sx, sy: d.sy, r: d.r + 2 }));
    const blockedRects = [];
    if (st.showScsInset && st.layers.scs_inset !== false) {
      if (!opts.noCollectToState) {
        const insetEl = App.util.$("#scs-inset"), mainEl = App.util.$("#map-canvas");
        if (insetEl && mainEl && !insetEl.hidden) {
          const ir = insetEl.getBoundingClientRect(), mr = mainEl.getBoundingClientRect();
          const x0 = ir.left - mr.left - 8, y0 = ir.top - mr.top - 8, x1 = ir.right - mr.left + 8, y1 = ir.bottom - mr.top + 8;
          if (x1 > 0 && x0 < W && y1 > 0 && y0 < H) blockedRects.push({ x0, y0, x1, y1 });
        }
      } else {
        blockedRects.push({ x0: W - 276, y0: H - 308, x1: W - 8, y1: H });
      }
    }
    const session = { placed: [], drawList: [], blockedRects, stats: { sizeFiltered: 0, collisionDropped: 0, drawn: 0, nonAlwaysOverlaps: 0, labels: [] } };

    // Phase 1: place city labels first so they own the space and are never displaced by duplicate admin names
    placeLabels(ctx, cityItems, W, H, dotObstacles, session);

    // Dedup: if a city's point label is drawn, suppress its duplicate prefecture (or municipality province) halo label;
    // prefectures without an NE city point (e.g. Suqian, Chuzhou) still show their admin name labels.
    const drawnPrefCodes = new Set();
    const drawnMuniProvCodes = new Set();
    for (const d of session.drawList) {
      const c = d.item.city;
      if (!c) continue;
      if (c.pref_code) drawnPrefCodes.add(String(c.pref_code));
      if (c.tier_code === "muni" || c.tier_code === "capital_muni") drawnMuniProvCodes.add(String(c.prov_code));
    }
    const filteredAdmin = adminItems.filter((ai) => {
      if (ai.always) return true;
      if (ai.level === "prefecture" && drawnPrefCodes.has(String(ai.admin.adcode))) return false;
      if (ai.level === "province" && drawnMuniProvCodes.has(String(ai.admin.adcode))) return false;
      return true;
    });
    placeLabels(ctx, filteredAdmin, W, H, dotObstacles, session);

    const { drawList, stats } = finalizeLabelLayout(ctx, session);

    if (!opts.noCollectToState) {
      lastLabelHits = drawList.map((d) => ({
        x0: d.bx, y0: d.by, x1: d.bx + d.bw, y1: d.by + d.bh,
        kind: d.item.kind, label: d.item.text,
        city: d.item.city || null, admin: d.item.admin || null,
      }));
      lastLabelStats = {
        cityEligible,
        cityDrawn: stats.labels.filter((l) => l.kind === "city").length,
        adminDrawn: stats.labels.filter((l) => l.kind === "admin").length,
        sizeFiltered: stats.sizeFiltered,
        collisionDropped: stats.collisionDropped,
        nonAlwaysOverlaps: stats.nonAlwaysOverlaps,
        labels: stats.labels,
      };
    }
  }

  function findLabelAtScreen(sx, sy) {
    for (let i = lastLabelHits.length - 1; i >= 0; i--) {
      const b = lastLabelHits[i];
      if (sx >= b.x0 && sx <= b.x1 && sy >= b.y0 && sy <= b.y1) return b;
    }
    return null;
  }

  function updateScaleBar() {
    const targetPx = 90;
    const meters = targetPx / camera.scale;
    const pow10 = Math.pow(10, Math.floor(Math.log10(meters)));
    const norm = meters / pow10;
    let niceM;
    if (norm >= 5) niceM = 5 * pow10;
    else if (norm >= 2) niceM = 2 * pow10;
    else niceM = pow10;
    const px = niceM * camera.scale;
    const lineEl = App.util.$("#scale-line");
    const labEl = App.util.$("#scale-label");
    if (lineEl) lineEl.style.width = Math.max(20, Math.round(px)) + "px";
    if (labEl) labEl.textContent = niceM >= 1000 ? (niceM / 1000) + " km" : niceM + " m";
  }

  function requestRender() {
    if (pendingRender) return;
    pendingRender = true;
    requestAnimationFrame(() => {
      pendingRender = false;
      renderNow();
    });
  }

  function renderNow() {
    if (!canvas || !C().hexL25) return;
    const wrap = canvas.parentElement.getBoundingClientRect();
    const W = Math.max(50, Math.round(wrap.width)), H = Math.max(50, Math.round(wrap.height));
    const dpr = Math.min(3, window.devicePixelRatio || 1);
    if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) {
      canvas.width = Math.round(W * dpr);
      canvas.height = Math.round(H * dpr);
    }

    const newTag = App.store.computeActiveTag(camera.scale);
    const prevTag = S().activeTag;
    if (newTag !== S().activeTag && S().gridMode === "auto") {
      S().activeTag = newTag;
      if (App.panels) App.panels.updateGridStatusLabel();
    }

    if (S().activeTag !== "L25") {
      const wx0 = camera.cx - W / 2 / camera.scale - 30000, wx1 = camera.cx + W / 2 / camera.scale + 30000;
      const wy0 = camera.cy - H / 2 / camera.scale - 30000, wy1 = camera.cy + H / 2 / camera.scale + 30000;
      const r = App.store.ensureTiles([wx0, wy0, wx1, wy1], S().activeTag);
      const pill = App.util.$("#map-loading-pill");
      if (pill) {
        if (r.pending > 0) {
          pill.hidden = false;
          pill.textContent = `正在加载精细网格分块（还需 ${r.pending} 块，已就绪 ${C().tiles.size} 块）…`;
        } else {
          pill.hidden = true;
        }
      }
    } else {
      const pill = App.util.$("#map-loading-pill");
      if (pill) pill.hidden = true;
    }

    drawScene(ctx, camera, W, H, { tag: S().activeTag, fieldId: S().fieldId, dpr });
    updateScaleBar();

    // Render SCS inset
    const showInset = st().showScsInset && st().layers.scs_inset !== false;
    const insetEl = App.util.$("#scs-inset");
    if (insetEl) insetEl.hidden = !showInset;
    if (showInset && scsCanvas) {
      const swrap = scsCanvas.parentElement.getBoundingClientRect();
      const sW = Math.max(80, Math.round(swrap.width)), sH = Math.max(80, Math.round(swrap.height));
      if (scsCanvas.width !== Math.round(sW * dpr) || scsCanvas.height !== Math.round(sH * dpr)) {
        scsCanvas.width = Math.round(sW * dpr);
        scsCanvas.height = Math.round(sH * dpr);
      }
      computeScsCamera(sW, sH);
      drawScene(scsCtx, scsCamera, sW, sH, { tag: "L25", fieldId: S().fieldId, dpr, isInset: true });
    }

    if (App.panels) App.panels.updateLegendAndBanner();
  }

  function st() { return S(); }

  function flyTo(x, y, targetScale, opts) {
    camera.cx = x;
    camera.cy = y;
    if (targetScale) camera.scale = targetScale;
    S().activeTag = App.store.computeActiveTag(camera.scale);
    if (App.panels) App.panels.updateGridStatusLabel();
    ensureVisibleSelectedAdminGeo();
    requestRender();
  }

  function ensureVisibleSelectedAdminGeo() {
    // pre-load prefectures geo when selectedAdmin is prefecture
    if (S().selectedAdmin && S().selectedAdmin.level === "prefecture" && !C().geo.get("geo/prefectures_alb.json")) {
      App.store.loadGeo("geo/prefectures_alb.json").then(() => requestRender()).catch(() => {});
    }
  }

  function zoomBy(factor, sx, sy) {
    const rect = canvas.getBoundingClientRect();
    const mx = sx !== undefined ? sx : rect.width / 2;
    const my = sy !== undefined ? sy : rect.height / 2;
    const [wx, wy] = screenToWorld(mx, my, camera, rect.width, rect.height);
    const minScale = 0.00002, maxScale = 0.15;
    camera.scale = clamp(camera.scale * factor, minScale, maxScale);
    camera.cx = wx - (mx - rect.width / 2) / camera.scale;
    camera.cy = wy + (my - rect.height / 2) / camera.scale;
    requestRender();
  }

  function findCityNearScreen(sx, sy, maxDistPx) {
    const doc = C().citiesDoc;
    if (!doc || !doc.cities) return null;
    const rect = canvas.getBoundingClientRect();
    let best = null, bd = maxDistPx * maxDistPx;
    for (const c of doc.cities) {
      const px = (c.x - camera.cx) * camera.scale + rect.width / 2;
      const py = (camera.cy - c.y) * camera.scale + rect.height / 2;
      const d = (px - sx) ** 2 + (py - sy) ** 2;
      if (d < bd) { bd = d; best = c; }
    }
    return best;
  }

  function findHexAtWorld(wx, wy, tag) {
    const useTag = tag || S().activeTag;
    const sideM = useTag === "L25" ? 25000 : useTag === "L12" ? 12500 : 6250;
    const blocks = App.store.getAvailableBlocks(useTag);
    let best = null, bestD = Infinity;
    for (const blk of blocks) {
      if (blk.b && (wx < blk.b[0] - sideM || wx > blk.b[2] + sideM || wy < blk.b[1] - sideM || wy > blk.b[3] + sideM)) continue;
      const cs = blk.c;
      for (let i = 0; i < cs.length; i++) {
        const dx = cs[i][0] - wx, dy = cs[i][1] - wy;
        const d2 = dx * dx + dy * dy;
        if (d2 < bestD) { bestD = d2; best = { blk, i, cx: cs[i][0], cy: cs[i][1] }; }
      }
    }
    // Hexagons tile space without gaps; distance from any point inside a hex to its center is at most s (circumradius).
    if (best && Math.sqrt(bestD) <= sideM * 1.08) return best;
    return null;
  }

  function selectHexFromVis(item) {
    if (!item) return;
    S().selectedHex = {
      tag: item.blk.tag,
      blockKey: item.blk.tileKey || "L25",
      rowIdx: item.i,
      cx: item.cx, cy: item.cy,
    };
    S().selectedCityId = null;
    requestRender();
    App.panels.showHexDetail(item.blk, item.i);
  }

  function setupInteractions() {
    const pointers = new Map();
    let dragStart = null, moved = false, pinchStartDist = 0, pinchStartScale = 1, pinchCenterWorld = null;

    canvas.addEventListener("pointerdown", (ev) => {
      canvas.focus({ preventScroll: true });
      try { canvas.setPointerCapture(ev.pointerId); } catch (e) { /* synthetic or already-released pointer */ }
      pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      if (pointers.size === 1) {
        dragStart = { x: ev.clientX, y: ev.clientY, cx: camera.cx, cy: camera.cy, t: performance.now() };
        moved = false;
      } else if (pointers.size === 2) {
        const pts = Array.from(pointers.values());
        pinchStartDist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
        pinchStartScale = camera.scale;
        const rect = canvas.getBoundingClientRect();
        const midX = (pts[0].x + pts[1].x) / 2 - rect.left, midY = (pts[0].y + pts[1].y) / 2 - rect.top;
        pinchCenterWorld = screenToWorld(midX, midY, camera, rect.width, rect.height);
      }
    });

    canvas.addEventListener("pointermove", (ev) => {
      if (pointers.has(ev.pointerId)) pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      if (pointers.size === 2) {
        const pts = Array.from(pointers.values());
        const dist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
        if (pinchStartDist > 0) {
          camera.scale = clamp(pinchStartScale * (dist / pinchStartDist), 0.00002, 0.15);
          const rect = canvas.getBoundingClientRect();
          const midX = (pts[0].x + pts[1].x) / 2 - rect.left, midY = (pts[0].y + pts[1].y) / 2 - rect.top;
          camera.cx = pinchCenterWorld[0] - (midX - rect.width / 2) / camera.scale;
          camera.cy = pinchCenterWorld[1] + (midY - rect.height / 2) / camera.scale;
          moved = true;
          requestRender();
        }
        return;
      }
      if (pointers.size === 1 && dragStart) {
        const dx = ev.clientX - dragStart.x, dy = ev.clientY - dragStart.y;
        if (Math.hypot(dx, dy) > 4) moved = true;
        if (moved) {
          camera.cx = dragStart.cx - dx / camera.scale;
          camera.cy = dragStart.cy + dy / camera.scale;
          requestRender();
          App.panels.updateStatusText(`中心经度/纬度区域平移中 · 缩放 1:${Math.round(1 / camera.scale)}`);
        }
        return;
      }
      // hover feedback (throttled by rAF)
      if (!moved) {
        const rect = canvas.getBoundingClientRect();
        const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
        if (!canvas._hoverThrottle) {
          canvas._hoverThrottle = true;
          requestAnimationFrame(() => {
            canvas._hoverThrottle = false;
            updateHoverStatus(mx, my);
          });
        }
      }
    });

    function endPointer(ev) {
      try { if (canvas.hasPointerCapture && canvas.hasPointerCapture(ev.pointerId)) canvas.releasePointerCapture(ev.pointerId); } catch (e) {}
      const hadPinch = pointers.size >= 2;
      pointers.delete(ev.pointerId);
      if (pointers.size === 0) {
        const isClick = !moved && !hadPinch && dragStart && (performance.now() - dragStart.t < 650);
        dragStart = null;
        moved = false;
        if (isClick) {
          const rect = canvas.getBoundingClientRect();
          handleMainClick(ev.clientX - rect.left, ev.clientY - rect.top);
        }
      }
    }
    canvas.addEventListener("pointerup", endPointer);
    canvas.addEventListener("pointercancel", (ev) => { pointers.delete(ev.pointerId); dragStart = null; moved = false; });
    canvas.addEventListener("pointerleave", () => {
      if (hoveredCityId !== null) { hoveredCityId = null; requestRender(); }
    });

    canvas.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
      const factor = Math.exp(-clamp(ev.deltaY, -240, 240) * 0.0016);
      zoomBy(factor, mx, my);
    }, { passive: false });

    canvas.addEventListener("dblclick", (ev) => {
      const rect = canvas.getBoundingClientRect();
      zoomBy(1.8, ev.clientX - rect.left, ev.clientY - rect.top);
    });

    // SCS inset click selects SCS hex
    scsCanvas.addEventListener("click", (ev) => {
      const rect = scsCanvas.getBoundingClientRect();
      const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
      const [wx, wy] = screenToWorld(mx, my, scsCamera, rect.width, rect.height);
      let best = null, bd = Infinity;
      for (const it of lastScsVisible) {
        const d = Math.hypot(it.cx - wx, it.cy - wy);
        if (d < bd) { bd = d; best = it; }
      }
      if (best && bd <= 25000 * 1.2) {
        S().selectedHex = { tag: "L25", blockKey: "L25", rowIdx: best.i, cx: best.cx, cy: best.cy };
        S().selectedCityId = null;
        // Also fly main map to SCS location when user clicks SCS inset? Keep main view & open detail; user can click locate
        requestRender();
        App.panels.showHexDetail(lastScsVisible.find((x) => x === best).blk, best.i, true);
      } else {
        App.util.toast("点击位置不在南海网格覆盖格内（南海岛礁外海域无网格或保留空值）");
      }
    });
  }

  function updateHoverStatus(mx, my) {
    const city = findCityNearScreen(mx, my, 11);
    const lh = city ? null : findLabelAtScreen(mx, my);
    const hoverCity = city || (lh && lh.kind === "city" ? lh.city : null);
    const nextHoverId = hoverCity ? hoverCity.id : null;
    if (nextHoverId !== hoveredCityId) {
      hoveredCityId = nextHoverId;
      requestRender();
    }
    if (hoverCity) {
      App.panels.updateStatusText(`城市：${hoverCity.name} · ${hoverCity.primary_function_name} · 点击查看城市档案`);
      canvas.style.cursor = "pointer";
      return;
    }
    if (lh && lh.kind === "admin" && lh.admin) {
      const lvName = lh.admin.level === "province" ? "省级" : lh.admin.level === "prefecture" ? "地级" : "县级";
      App.panels.updateStatusText(`${lvName}行政区：${lh.admin.name} · 点击选中并查看档案`);
      canvas.style.cursor = "pointer";
      return;
    }
    canvas.style.cursor = "grab";
    const rect = canvas.getBoundingClientRect();
    const [wx, wy] = screenToWorld(mx, my, camera, rect.width, rect.height);
    const hit = findHexAtWorld(wx, wy, S().activeTag);
    if (hit) {
      const val = App.store.getCellVal(hit.blk, hit.i, S().fieldId);
      const finfo = App.store.getFieldInfo(S().fieldId);
      App.panels.updateStatusText(`${hit.blk.tag} 格 中心(${App.store.getRowMeta(hit.blk.m[hit.i], "lon")}, ${App.store.getRowMeta(hit.blk.m[hit.i], "lat")}) · ${finfo.name_zh}: ${val === null ? "null 缺失" : App.util.fmtNum(val) + (finfo.unit ? " " + finfo.unit : "")}`);
    }
  }

  function selectCityOnMap(city) {
    S().selectedCityId = city.id;
    S().selectedHex = null;
    S().selectedAdmin = null;
    requestRender();
    App.panels.showCityDetail(city);
  }

  function handleMainClick(sx, sy) {
    const city = findCityNearScreen(sx, sy, 12);
    if (city) {
      selectCityOnMap(city);
      return;
    }
    const lh = findLabelAtScreen(sx, sy);
    if (lh && lh.kind === "city" && lh.city) {
      selectCityOnMap(lh.city);
      return;
    }
    if (lh && lh.kind === "admin" && lh.admin) {
      S().selectedCityId = null;
      S().selectedHex = null;
      S().selectedAdmin = { level: lh.admin.level, adcode: String(lh.admin.adcode), name: lh.admin.name };
      ensureVisibleSelectedAdminGeo();
      requestRender();
      App.panels.showAdminDetail(lh.admin.level, String(lh.admin.adcode));
      return;
    }
    const rect = canvas.getBoundingClientRect();
    const [wx, wy] = screenToWorld(sx, sy, camera, rect.width, rect.height);
    const hit = findHexAtWorld(wx, wy, S().activeTag);
    if (hit) {
      selectHexFromVis(hit);
    } else {
      App.util.toast("点击位置不在已加载六边形内（境外海域或精细网格分块尚在加载），可点击陆域格查看详情", "warn", 2400);
    }
  }

  function init() {
    canvas = App.util.$("#map-canvas");
    ctx = canvas.getContext("2d");
    scsCanvas = App.util.$("#scs-canvas");
    scsCtx = scsCanvas.getContext("2d");
    computeMainBounds();
    computeScsCamera(210, 236);
    makePatterns();
    fitMain();
    setupInteractions();
    window.addEventListener("resize", () => requestRender());
  }

  function drawExportMap(targetCtx, cam, W, H, opts) {
    drawScene(targetCtx, cam, W, H, Object.assign({ dpr: 1, drawPoints: true, drawOverlays: true, noCollectToState: true }, opts || {}));
  }

  function renderScsSubCanvas(subCanvas) {
    const subW = 238, subH = 246;
    subCanvas.width = subW; subCanvas.height = subH;
    computeScsCamera(subW, subH);
    const sctx = subCanvas.getContext("2d");
    drawScene(sctx, scsCamera, subW, subH, { tag: "L25", fieldId: S().fieldId, dpr: 1, isInset: true, noCollectToState: true });
  }

  return {
    init, requestRender, renderNow, camera, fitMain, flyTo, zoomBy, worldToScreen, screenToWorld,
    computeScsCamera, drawExportMap, renderScsSubCanvas, drawScene, selectHexFromVis, getMainBounds: () => mainBounds,
    findCityNearScreen: (sx, sy) => findCityNearScreen(sx, sy, 12),
    getLabelStats: () => lastLabelStats,
    getLabelHits: () => lastLabelHits,
  };
})();
