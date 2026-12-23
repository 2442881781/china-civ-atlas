"use strict";
window.App = window.App || {};

App.util = (function () {
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function escHtml(s) {
    if (s === null || s === undefined) return "";
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtNum(v, maxDigits) {
    if (v === null || v === undefined || (typeof v === "number" && !Number.isFinite(v))) return "—";
    if (typeof v !== "number") {
      const n = Number(v);
      if (!Number.isFinite(n)) return escHtml(v);
      v = n;
    }
    const abs = Math.abs(v);
    if (abs === 0) return "0";
    let digits = maxDigits;
    if (digits === undefined) {
      if (abs >= 100000) digits = 0;
      else if (abs >= 1000) digits = 1;
      else if (abs >= 10) digits = 2;
      else if (abs >= 0.1) digits = 2;
      else digits = 3;
    }
    return v.toLocaleString("zh-CN", { maximumFractionDigits: digits, minimumFractionDigits: 0 });
  }

  function toast(msg, type, durationMs) {
    const host = $("#toast-host");
    if (!host) return;
    const div = document.createElement("div");
    div.className = "toast" + (type === "error" ? " toast-error" : type === "warn" ? " toast-warn" : "");
    div.textContent = msg;
    host.appendChild(div);
    const ttl = durationMs || 3400;
    setTimeout(() => {
      if (div.parentNode) div.parentNode.removeChild(div);
    }, ttl);
  }

  function showTooltip(html, clientX, clientY) {
    const tt = $("#chart-tooltip");
    if (!tt) return;
    tt.innerHTML = html;
    tt.hidden = false;
    const pad = 14;
    const rect = tt.getBoundingClientRect();
    let x = clientX + pad;
    let y = clientY + pad;
    if (x + rect.width > window.innerWidth - 8) x = clientX - rect.width - pad;
    if (y + rect.height > window.innerHeight - 8) y = clientY - rect.height - pad;
    tt.style.left = Math.max(6, x) + "px";
    tt.style.top = Math.max(6, y) + "px";
  }

  function hideTooltip() {
    const tt = $("#chart-tooltip");
    if (tt) tt.hidden = true;
  }

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => {
      if (a.parentNode) a.parentNode.removeChild(a);
      URL.revokeObjectURL(url);
    }, 800);
  }

  function csvCell(v) {
    if (v === null || v === undefined) return "";
    const s = String(v);
    if (/[",\r\n]/.test(s)) return '"' + s.replace(/"/g, '""') + '"';
    return s;
  }

  function downloadCSV(filename, headers, rows) {
    const lines = [headers.map(csvCell).join(",")];
    for (const r of rows) {
      lines.push(r.map(csvCell).join(","));
    }
    // UTF-8 BOM so Excel opens Chinese headers correctly
    const content = "\ufeff" + lines.join("\r\n");
    downloadBlob(new Blob([content], { type: "text/csv;charset=utf-8" }), filename);
  }

  function debounce(fn, ms) {
    let timer = null;
    return function (...args) {
      clearTimeout(timer);
      timer = setTimeout(() => fn.apply(this, args), ms);
    };
  }

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function hexToRgb(hex) {
    const h = hex.replace("#", "").trim();
    if (h.length === 3) {
      return [parseInt(h[0] + h[0], 16), parseInt(h[1] + h[1], 16), parseInt(h[2] + h[2], 16)];
    }
    const n = parseInt(h.slice(0, 6), 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  // Linear color ramp interpolator with 64 quantized buckets for fast batched canvas fills
  function makeColorScale(paletteHexArr, steps) {
    const nSteps = steps || 64;
    const rgbList = paletteHexArr.map(hexToRgb);
    const buckets = [];
    for (let i = 0; i < nSteps; i++) {
      const t = i / (nSteps - 1);
      const pos = t * (rgbList.length - 1);
      const j0 = Math.floor(pos);
      const j1 = Math.min(rgbList.length - 1, j0 + 1);
      const f = pos - j0;
      const c0 = rgbList[j0];
      const c1 = rgbList[j1];
      const r = Math.round(c0[0] + (c1[0] - c0[0]) * f);
      const g = Math.round(c0[1] + (c1[1] - c0[1]) * f);
      const b = Math.round(c0[2] + (c1[2] - c0[2]) * f);
      buckets.push(`rgb(${r},${g},${b})`);
    }
    return {
      buckets,
      css: (t) => {
        const tt = Number.isFinite(t) ? clamp(t, 0, 1) : 0;
        return buckets[clamp(Math.round(tt * (nSteps - 1)), 0, nSteps - 1)];
      },
      idx: (t) => clamp(Math.round((Number.isFinite(t) ? clamp(t, 0, 1) : 0) * (nSteps - 1)), 0, nSteps - 1),
    };
  }

  // Safe minimal markdown renderer: escapes HTML first, then transforms markdown constructs
  function renderMarkdown(md) {
    const raw = String(md || "").replace(/\r\n?/g, "\n");
    const lines = raw.split("\n");
    let html = [];
    let inCode = false;
    let codeBuf = [];
    let inList = false;
    let tableBuf = [];

    function flushTable() {
      if (!tableBuf.length) return;
      const rows = tableBuf.map((ln) => ln.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim()));
      tableBuf = [];
      if (!rows.length) return;
      let h = '<div class="table-scroll"><table class="data-table"><thead><tr>';
      const isSep = (arr) => arr.every((c) => /^:?-{2,}:?$/.test(c));
      let startIdx = 0;
      if (rows.length >= 2 && isSep(rows[1])) {
        h += rows[0].map((c) => `<th class="no-sort col-name">${inline(c)}</th>`).join("") + "</tr></thead><tbody>";
        startIdx = 2;
      } else {
        h += "</tr></thead><tbody>";
      }
      for (let i = startIdx; i < rows.length; i++) {
        h += "<tr>" + rows[i].map((c) => `<td class="col-name">${inline(c)}</td>`).join("") + "</tr>";
      }
      h += "</tbody></table></div>";
      html.push(h);
    }

    function inline(s) {
      let out = escHtml(s);
      out = out.replace(/`([^`]+)`/g, (_, c) => `<code>${c}</code>`);
      out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
      out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
      return out;
    }

    for (const ln of lines) {
      if (/^```/.test(ln.trim())) {
        flushTable();
        if (inList) { html.push("</ul>"); inList = false; }
        if (inCode) {
          html.push("<pre><code>" + escHtml(codeBuf.join("\n")) + "</code></pre>");
          codeBuf = [];
          inCode = false;
        } else {
          inCode = true;
        }
        continue;
      }
      if (inCode) { codeBuf.push(ln); continue; }
      if (ln.trim().startsWith("|")) {
        if (inList) { html.push("</ul>"); inList = false; }
        tableBuf.push(ln);
        continue;
      }
      flushTable();
      const t = ln.trim();
      if (!t) {
        if (inList) { html.push("</ul>"); inList = false; }
        continue;
      }
      const mh = /^(#{1,4})\s+(.*)$/.exec(t);
      if (mh) {
        if (inList) { html.push("</ul>"); inList = false; }
        const lvl = Math.min(4, mh[1].length);
        html.push(`<h${lvl}>${inline(mh[2])}</h${lvl}>`);
        continue;
      }
      const ml = /^[-*]\s+(.*)$/.exec(t);
      if (ml) {
        if (!inList) { html.push("<ul>"); inList = true; }
        html.push("<li>" + inline(ml[1]) + "</li>");
        continue;
      }
      if (inList) { html.push("</ul>"); inList = false; }
      html.push("<p>" + inline(t) + "</p>");
    }
    if (inCode) html.push("<pre><code>" + escHtml(codeBuf.join("\n")) + "</code></pre>");
    flushTable();
    if (inList) html.push("</ul>");
    return html.join("\n");
  }

  function normTransformJS(x, t) {
    if (x === null || x === undefined || !Number.isFinite(Number(x))) return null;
    const v = Number(x);
    let out = null;
    if (t.type === "linear") {
      const den = Number(t.ref) - Number(t.min);
      if (den === 0) return null;
      out = 100 * (v - Number(t.min)) / den;
    } else if (t.type === "log1p") {
      const scale = Number(t.scale), ref = Number(t.ref);
      if (scale <= 0 || ref <= 0 || v < 0) return null;
      out = 100 * Math.log1p(Math.max(0, v) / scale) / Math.log1p(ref / scale);
    }
    if (out === null || !Number.isFinite(out)) return null;
    return clamp(out, 0, 100);
  }

  function fmtWithUnit(v, unit, digits) {
    if (v === null || v === undefined || !Number.isFinite(Number(v))) return "—";
    return fmtNum(Number(v), digits) + (unit ? " " + unit : "");
  }

  function gradeClass(g) {
    const s = String(g || "");
    if (s.startsWith("A")) return "grade-a";
    if (s.startsWith("B")) return "grade-b";
    if (s.startsWith("C")) return "grade-c";
    return "grade-null";
  }

  return {
    $, $$, escHtml, fmtNum, toast, showTooltip, hideTooltip, downloadBlob, downloadCSV,
    debounce, clamp, makeColorScale, renderMarkdown, normTransformJS, fmtWithUnit, gradeClass,
  };
})();
