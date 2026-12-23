"use strict";
window.App = window.App || {};

App.charts = (function () {
  const { escHtml, fmtNum, clamp, showTooltip, hideTooltip } = App.util;

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function niceScale(minV, maxV, tickCount) {
    if (!Number.isFinite(minV) || !Number.isFinite(maxV)) return { lo: 0, hi: 1, ticks: [0, 0.5, 1] };
    if (minV === maxV) { minV -= 1; maxV += 1; }
    const span = maxV - minV;
    const rough = span / Math.max(1, (tickCount || 5));
    const mag = Math.pow(10, Math.floor(Math.log10(rough)));
    const norm = rough / mag;
    let stepMag;
    if (norm < 1.5) stepMag = 1;
    else if (norm < 3) stepMag = 2;
    else if (norm < 7) stepMag = 5;
    else stepMag = 10;
    const step = stepMag * mag;
    const lo = Math.floor(minV / step) * step;
    const hi = Math.ceil(maxV / step) * step;
    const ticks = [];
    for (let t = lo; t <= hi + step * 0.001; t += step) ticks.push(Number(t.toPrecision(12)));
    return { lo, hi, ticks };
  }

  const SERIES_COLORS = ["#e2c17c", "#7ec8e3", "#f08c6a", "#8ed49a", "#c59bf2", "#f2d368", "#8ee8d8", "#f59cc5"];

  // Draw multi-series line chart on canvas (CSS-sized). Handles high DPI and mouse hover tooltip.
  function drawLineChart(canvas, seriesList, opts) {
    const options = opts || {};
    const rect = canvas.getBoundingClientRect();
    const W = Math.max(320, Math.round(rect.width || canvas.clientWidth || 800));
    const H = Math.max(260, Math.round(rect.height || 420));
    const dpr = Math.min(3, window.devicePixelRatio || 1);
    if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) {
      canvas.width = Math.round(W * dpr);
      canvas.height = Math.round(H * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const bg = cssVar("--bg-input") || "#12221d";
    const fg = cssVar("--fg") || "#f2ead8";
    const fgMuted = cssVar("--fg-muted") || "#b5ae99";
    const gridCol = cssVar("--border") || "#355447";
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);

    const pad = { l: 64, r: 22, t: 34, b: 44 };
    const plotW = Math.max(40, W - pad.l - pad.r);
    const plotH = Math.max(40, H - pad.t - pad.b);

    const normMode = !!options.normalize100;
    // prepare series points sorted by year
    const prepared = seriesList.map((s, si) => {
      const pts = (s.points || [])
        .filter((p) => p && p[1] !== null && p[1] !== undefined && Number.isFinite(Number(p[1])))
        .map((p) => [Number(p[0]), Number(p[1])])
        .sort((a, b) => a[0] - b[0]);
      let base = null;
      if (normMode && pts.length) base = pts[0][1];
      const mapped = pts.map(([y, v]) => [y, (normMode && base !== 0 && base !== null) ? (v / base) * 100 : v, v]);
      return { name: s.name, unit: s.unit || "", color: s.color || SERIES_COLORS[si % SERIES_COLORS.length], pts: mapped };
    });

    const allY = [];
    const allX = [];
    prepared.forEach((s) => s.pts.forEach((p) => { allY.push(p[1]); allX.push(p[0]); }));

    if (!allX.length) {
      ctx.fillStyle = fgMuted;
      ctx.font = "14px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(options.emptyText || "所选指标在该对象上没有可绘制的多年非空数据（缺失保留为空值，不按0填补）", W / 2, H / 2);
      canvas._chartInfo = { empty: true };
      return { empty: true };
    }

    const xMin = Math.min(...allX), xMax = Math.max(...allX);
    const spanX = Math.max(1, xMax - xMin);
    const ys = niceScale(Math.min(...allY), Math.max(...allY), 5);
    const x0 = xMin - spanX * 0.03, x1 = xMax + spanX * 0.03;
    const sx = (yr) => pad.l + ((yr - x0) / (x1 - x0)) * plotW;
    const sy = (val) => pad.t + (1 - (val - ys.lo) / Math.max(1e-12, ys.hi - ys.lo)) * plotH;

    // grid lines & axes
    ctx.strokeStyle = gridCol;
    ctx.fillStyle = fgMuted;
    ctx.lineWidth = 1;
    ctx.font = "11px sans-serif";
    ctx.textAlign = "right";
    ys.ticks.forEach((t) => {
      const y = sy(t);
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
      ctx.fillText(fmtNum(t, 2), pad.l - 8, y + 4);
    });
    ctx.textAlign = "center";
    // year ticks (at most ~10 ticks)
    const yearStep = Math.max(1, Math.ceil(spanX / 9));
    for (let yr = Math.ceil(xMin / yearStep) * yearStep; yr <= xMax; yr += yearStep) {
      const x = sx(yr);
      ctx.strokeStyle = gridCol;
      ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, H - pad.b); ctx.stroke();
      ctx.fillText(String(yr), x, H - pad.b + 18);
    }
    ctx.strokeStyle = fgMuted;
    ctx.strokeRect(pad.l, pad.t, plotW, plotH);

    // draw series segments: break when year gap > maxGapYears (missing years never bridged or zero-filled)
    const maxGapYears = options.maxGapYears || 2.5;
    prepared.forEach((s) => {
      ctx.strokeStyle = s.color;
      ctx.lineWidth = 2;
      ctx.beginPath();
      for (let i = 1; i < s.pts.length; i++) {
        const [ya, va] = s.pts[i - 1];
        const [yb, vb] = s.pts[i];
        if (yb - ya <= maxGapYears) {
          ctx.moveTo(sx(ya), sy(va));
          ctx.lineTo(sx(yb), sy(vb));
        }
      }
      ctx.stroke();
      // markers
      s.pts.forEach(([yr, v]) => {
        ctx.beginPath();
        ctx.fillStyle = s.color;
        ctx.arc(sx(yr), sy(v), 3.2, 0, Math.PI * 2);
        ctx.fill();
      });
    });

    // legend top row
    let lx = pad.l + 4;
    ctx.textAlign = "left";
    ctx.font = "12px sans-serif";
    prepared.forEach((s) => {
      ctx.fillStyle = s.color;
      ctx.fillRect(lx, 12, 12, 4);
      ctx.fillStyle = fg;
      const label = s.name.length > 12 ? s.name.slice(0, 12) + "…" : s.name;
      ctx.fillText(label, lx + 16, 19);
      lx += 24 + ctx.measureText(label).width + 12;
    });

    if (normMode || options.yLabel) {
      ctx.fillStyle = fgMuted;
      ctx.font = "11px sans-serif";
      ctx.textAlign = "right";
      ctx.fillText(options.yLabel || "各序列首年 = 100（相对指数）", W - pad.r, pad.t - 6);
    }

    const info = { pad, W, H, x0, x1, sx, sy, ys, prepared, normMode };
    canvas._chartInfo = info;

    if (!canvas._hoverBound) {
      canvas._hoverBound = true;
      canvas.addEventListener("mousemove", (ev) => {
        const inf = canvas._chartInfo;
        if (!inf || inf.empty) return;
        const r = canvas.getBoundingClientRect();
        const mx = ev.clientX - r.left;
        if (mx < inf.pad.l || mx > inf.W - inf.pad.r) { hideTooltip(); return; }
        // find nearest x year among all points
        let bestYr = null, bestDist = Infinity;
        inf.prepared.forEach((s) => s.pts.forEach(([yr]) => {
          const d = Math.abs(inf.sx(yr) - mx);
          if (d < bestDist) { bestDist = d; bestYr = yr; }
        }));
        if (bestYr === null || bestDist > 40) { hideTooltip(); return; }
        const rowsHtml = inf.prepared.map((s) => {
          const hit = s.pts.find((p) => Math.abs(p[0] - bestYr) < 0.001);
          const txt = hit ? fmtNum(hit[2]) + " " + escHtml(s.unit) + (inf.normMode ? ` (指数 ${fmtNum(hit[1], 1)})` : "") : '<span style="color:#aaa">— 无该年值</span>';
          return `<div><span style="color:${s.color}">●</span> ${escHtml(s.name)}：${txt}</div>`;
        }).join("");
        // draw crosshair line on canvas by redrawing base image? Avoid flicker: overlay small marker on tooltip instead
        showTooltip(`<div style="font-weight:700;margin-bottom:3px">${bestYr} 年</div>${rowsHtml}`, ev.clientX, ev.clientY);
      });
      canvas.addEventListener("mouseleave", hideTooltip);
    }
    return info;
  }

  // Scatter chart with regression and Pearson r
  function computeRegression(points) {
    const n = points.length;
    if (n < 2) return { n, r: null, a: null, b: null, r2: null };
    let mx = 0, my = 0;
    for (const p of points) { mx += p.x; my += p.y; }
    mx /= n; my /= n;
    let sxx = 0, syy = 0, sxy = 0;
    for (const p of points) {
      const dx = p.x - mx, dy = p.y - my;
      sxx += dx * dx; syy += dy * dy; sxy += dx * dy;
    }
    if (sxx <= 0 || syy <= 0) return { n, r: null, a: null, b: null, r2: null };
    const b = sxy / sxx;
    const a = my - b * mx;
    const r = sxy / Math.sqrt(sxx * syy);
    return { n, r, a, b, r2: r * r };
  }

  function drawScatter(canvas, points, opts) {
    const options = opts || {};
    const rect = canvas.getBoundingClientRect();
    const W = Math.max(320, Math.round(rect.width || 800));
    const H = Math.max(260, Math.round(rect.height || 420));
    const dpr = Math.min(3, window.devicePixelRatio || 1);
    if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) {
      canvas.width = Math.round(W * dpr);
      canvas.height = Math.round(H * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = cssVar("--bg-input");
    ctx.fillRect(0, 0, W, H);

    const fg = cssVar("--fg"), fgMuted = cssVar("--fg-muted"), gridCol = cssVar("--border"), accent = cssVar("--accent");
    const pad = { l: 74, r: 24, t: 30, b: 52 };
    const plotW = W - pad.l - pad.r, plotH = H - pad.t - pad.b;

    const reg = computeRegression(points);
    if (points.length < 2) {
      ctx.fillStyle = fgMuted; ctx.font = "14px sans-serif"; ctx.textAlign = "center";
      ctx.fillText("有效 (非空 X 且非空 Y) 数据点不足 2 个，无法绘制散点（缺失未填 0）", W / 2, H / 2);
      canvas._scatterInfo = { empty: true, points: [] };
      return reg;
    }

    const xs = points.map((p) => p.x), ysArr = points.map((p) => p.y);
    const xScale = niceScale(Math.min(...xs), Math.max(...xs), 6);
    const yScale = niceScale(Math.min(...ysArr), Math.max(...ysArr), 5);
    const sx = (v) => pad.l + ((v - xScale.lo) / Math.max(1e-12, xScale.hi - xScale.lo)) * plotW;
    const sy = (v) => pad.t + (1 - (v - yScale.lo) / Math.max(1e-12, yScale.hi - yScale.lo)) * plotH;

    ctx.font = "11px sans-serif";
    ctx.strokeStyle = gridCol;
    ctx.fillStyle = fgMuted;
    xScale.ticks.forEach((t) => {
      const x = sx(t);
      ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, H - pad.b); ctx.stroke();
      ctx.textAlign = "center";
      ctx.fillText(fmtNum(t, 3), x, H - pad.b + 17);
    });
    yScale.ticks.forEach((t) => {
      const y = sy(t);
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
      ctx.textAlign = "right";
      ctx.fillText(fmtNum(t, 3), pad.l - 8, y + 4);
    });
    ctx.strokeStyle = fgMuted;
    ctx.strokeRect(pad.l, pad.t, plotW, plotH);

    // regression line (clipped to plot area)
    if (reg.b !== null && Number.isFinite(reg.b)) {
      ctx.save();
      ctx.beginPath(); ctx.rect(pad.l, pad.t, plotW, plotH); ctx.clip();
      ctx.strokeStyle = accent; ctx.lineWidth = 2; ctx.setLineDash([6, 4]);
      const xA = xScale.lo, xB = xScale.hi;
      ctx.beginPath();
      ctx.moveTo(sx(xA), sy(reg.a + reg.b * xA));
      ctx.lineTo(sx(xB), sy(reg.a + reg.b * xB));
      ctx.stroke();
      ctx.restore();
    }

    const screenPts = points.map((p) => {
      const px = sx(p.x), py = sy(p.y);
      if (py < pad.t - 2 || py > H - pad.b + 2 || px < pad.l - 2 || px > W - pad.r + 2) return null;
      ctx.beginPath();
      ctx.arc(px, py, points.length > 4000 ? 2.2 : 3.4, 0, Math.PI * 2);
      ctx.fillStyle = options.pointColor || "rgba(226,193,124,0.55)";
      ctx.fill();
      return { sx: px, sy: py, p };
    }).filter(Boolean);

    ctx.fillStyle = fg; ctx.font = "12px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(options.xLabel || "X", pad.l + plotW / 2, H - 12);
    ctx.save();
    ctx.translate(16, pad.t + plotH / 2); ctx.rotate(-Math.PI / 2);
    ctx.fillText(options.yLabel || "Y", 0, 0);
    ctx.restore();

    canvas._scatterInfo = { empty: false, points, screenPts, sx, sy, W, H, pad };

    if (!canvas._scatterBound) {
      canvas._scatterBound = true;
      let hoverPt = null;
      canvas.addEventListener("mousemove", (ev) => {
        const inf = canvas._scatterInfo;
        if (!inf || inf.empty) return;
        const r = canvas.getBoundingClientRect();
        const mx = ev.clientX - r.left, my = ev.clientY - r.top;
        let best = null, bd = 18 * 18;
        for (const sp of inf.screenPts) {
          const d = (sp.sx - mx) ** 2 + (sp.sy - my) ** 2;
          if (d < bd) { bd = d; best = sp; }
        }
        hoverPt = best;
        if (best) {
          canvas.style.cursor = "pointer";
          showTooltip(`<div style="font-weight:700">${escHtml(best.p.label || "数据点")}</div><div>X = ${fmtNum(best.p.x)}</div><div>Y = ${fmtNum(best.p.y)}</div>`, ev.clientX, ev.clientY);
        } else {
          canvas.style.cursor = "crosshair";
          hideTooltip();
        }
      });
      canvas.addEventListener("mouseleave", () => { hoverPt = null; hideTooltip(); });
      canvas.addEventListener("click", () => {
        if (hoverPt && options.onClick) options.onClick(hoverPt.p);
      });
    }
    return reg;
  }

  // Horizontal grouped comparison bars (each metric group normalized by max(|a|,|b|) to avoid cross-unit misreading)
  function drawCompareBars(canvas, items, labels) {
    const rect = canvas.getBoundingClientRect();
    const W = Math.max(320, Math.round(rect.width || 900));
    const rowH = 30;
    const H = Math.max(220, items.length * rowH + 50);
    canvas.style.height = H + "px";
    const dpr = Math.min(3, window.devicePixelRatio || 1);
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = cssVar("--bg-input");
    ctx.fillRect(0, 0, W, H);

    const fg = cssVar("--fg"), fgMuted = cssVar("--fg-muted"), accent = cssVar("--accent"), info = "#7ec8e3";
    const padL = Math.min(240, Math.round(W * 0.25)), padR = 24, barMaxW = (W - padL - padR) / 2 - 12;

    ctx.font = "12px sans-serif";
    ctx.textAlign = "left";
    ctx.fillStyle = info;
    ctx.fillRect(padL + 4, 10, 12, 10);
    ctx.fillStyle = fg; ctx.fillText(labels.a + "（条长按组内最大值归一）", padL + 20, 19);
    ctx.fillStyle = accent;
    ctx.fillRect(padL + 20 + ctx.measureText(labels.a).width + 70, 10, 12, 10);
    ctx.fillStyle = fg;
    ctx.fillText(labels.b, padL + ctx.measureText(labels.a).width + 100, 19);

    items.forEach((it, i) => {
      const y0 = 38 + i * rowH;
      const ma = Math.max(Math.abs(it.aVal || 0), Math.abs(it.bVal || 0));
      ctx.fillStyle = fg;
      ctx.font = "12px sans-serif";
      ctx.textAlign = "left";
      const shortLab = it.label.length > 16 ? it.label.slice(0, 15) + "…" : it.label;
      ctx.fillText(shortLab, 10, y0 + 14);

      if (it.aVal !== null) {
        const wA = ma > 0 ? (Math.abs(it.aVal) / ma) * barMaxW : 0;
        ctx.fillStyle = info;
        ctx.fillRect(padL, y0 + 1, wA, 11);
        ctx.fillStyle = fgMuted;
        ctx.font = "11px sans-serif";
        ctx.fillText(fmtNum(it.aVal), padL + wA + 4, y0 + 11);
      } else {
        ctx.fillStyle = fgMuted; ctx.fillText("—", padL, y0 + 11);
      }
      if (it.bVal !== null) {
        const wB = ma > 0 ? (Math.abs(it.bVal) / ma) * barMaxW : 0;
        ctx.fillStyle = accent;
        ctx.fillRect(padL, y0 + 15, wB, 11);
        ctx.fillStyle = fgMuted;
        ctx.fillText(fmtNum(it.bVal), padL + wB + 4, y0 + 25);
      } else {
        ctx.fillStyle = fgMuted; ctx.fillText("—", padL, y0 + 25);
      }
    });
  }

  return { drawLineChart, drawScatter, computeRegression, drawCompareBars, SERIES_COLORS };
})();
