"use strict";
window.App = window.App || {};

(function () {
  const U = App.util;
  const S = () => App.store.state;
  const C = () => App.store.cache;

  let searchHits = [];
  let searchActiveIdx = 0;

  function updateLoadProgress(done, total, label) {
    const pct = Math.round((done / total) * 100);
    const bar = U.$("#load-progress-bar");
    const track = U.$("#load-progress-track");
    const txt = U.$("#load-status-text");
    if (bar) bar.style.width = pct + "%";
    if (track) track.setAttribute("aria-valuenow", String(pct));
    if (txt) txt.textContent = `已加载 ${done}/${total} 项核心数据：${label}…`;
  }

  function showLoadError(err) {
    const box = U.$("#load-error-box");
    const txt = U.$("#load-error-text");
    if (box && txt) {
      box.hidden = false;
      const isFile = window.location.protocol === "file:";
      txt.textContent = isFile
        ? "浏览器禁止 file:// 页面通过 fetch 读取本地 JSON 数据。请在项目根目录运行：python3 -m http.server 8080 --directory web ，然后浏览器访问 http://localhost:8080 。"
        : `数据加载失败：${err && err.message ? err.message : String(err)}。请确认本地静态服务器正在运行且 web/data/ 已由 pipeline/build_web.py 生成完整。`;
    }
    const st = U.$("#load-status-text");
    if (st) st.textContent = "加载未完成（请查看下方解决指引）";
  }

  // ---------------- Search ----------------

  function setupSearch() {
    const inp = U.$("#global-search");
    const box = U.$("#search-results");
    if (!inp || !box) return;

    function runSearch() {
      const q = inp.value.trim().toLowerCase();
      if (!q || !C().searchIndex) {
        box.hidden = true;
        inp.setAttribute("aria-expanded", "false");
        return;
      }
      const kindRank = { province: 0, prefecture: 1, county: 2, city: 3 };
      const hits = [];
      for (const it of C().searchIndex) {
        const nm = (it.name || "").toLowerCase(), sh = (it.short || "").toLowerCase(), ac = it.adcode || "";
        if (nm.includes(q) || sh.includes(q) || ac.includes(q)) {
          let s = 3;
          if (nm === q || sh === q || ac === q) s = 0;
          else if (nm.startsWith(q) || sh.startsWith(q)) s = 1;
          else s = 2;
          hits.push({ it, score: s });
        }
      }
      hits.sort((a, b) => (a.score - b.score) || ((kindRank[a.it.kind] ?? 4) - (kindRank[b.it.kind] ?? 4)) || String(a.it.name).length - String(b.it.name).length);
      searchHits = hits.slice(0, 18).map((h) => h.it);
      searchActiveIdx = searchHits.length ? 0 : -1;

      if (!searchHits.length) {
        box.innerHTML = '<div class="search-empty">未找到匹配的省/市/县或主要城市名称，可尝试简称、全称或 6 位区划码。</div>';
      } else {
        const kindLab = { province: "省级", prefecture: "地级", county: "县级", city: "城市" };
        box.innerHTML = searchHits.map((it, idx) =>
          `<button type="button" class="search-item${idx === searchActiveIdx ? " active" : ""}" role="option" aria-selected="${idx === searchActiveIdx}" data-search-pos="${idx}">
            <span class="search-item-main">${U.escHtml(it.name)}${it.short && it.short !== it.name && it.kind === "city" ? `<span class="muted"> · ${U.escHtml(it.short)}</span>` : ""}</span>
            <span class="search-item-meta">${U.escHtml(kindLab[it.kind] || it.kind)} ${U.escHtml(it.region || "")}</span>
          </button>`
        ).join("");
      }
      box.hidden = false;
      inp.setAttribute("aria-expanded", "true");
    }

    inp.addEventListener("input", runSearch);
    inp.addEventListener("focus", () => { if (inp.value.trim()) runSearch(); });

    inp.addEventListener("keydown", (ev) => {
      if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
        if (box.hidden || !searchHits.length) return;
        ev.preventDefault();
        searchActiveIdx = (searchActiveIdx + (ev.key === "ArrowDown" ? 1 : -1) + searchHits.length) % searchHits.length;
        U.$$(".search-item", box).forEach((el, i) => el.classList.toggle("active", i === searchActiveIdx));
      } else if (ev.key === "Enter") {
        if (!box.hidden && searchHits.length) {
          ev.preventDefault();
          pickSearchItem(searchHits[Math.max(0, searchActiveIdx)]);
        }
      } else if (ev.key === "Escape") {
        box.hidden = true;
        inp.setAttribute("aria-expanded", "false");
        inp.blur();
        ev.stopPropagation();
      }
    });

    box.addEventListener("mousedown", (ev) => {
      // use mousedown preventDefault to keep input focus clean and avoid click blur race
      ev.preventDefault();
      const btn = ev.target.closest("[data-search-pos]");
      if (!btn) return;
      const idx = Number(btn.dataset.searchPos);
      if (searchHits[idx]) pickSearchItem(searchHits[idx]);
    });

    document.addEventListener("click", (ev) => {
      if (!ev.target.closest(".search-box")) {
        box.hidden = true;
        inp.setAttribute("aria-expanded", "false");
      }
    });
  }

  function pickSearchItem(it) {
    const inp = U.$("#global-search");
    const box = U.$("#search-results");
    inp.value = it.name;
    box.hidden = true;
    inp.setAttribute("aria-expanded", "false");

    if (it.kind === "city" && it.city_id) {
      const c = C().cityById.get(it.city_id);
      if (c) {
        App.map.flyTo(c.x, c.y, Math.max(App.map.camera.scale, 0.0024));
        App.panels.showCityDetail(c);
      }
      return;
    }
    if (it.kind === "province" || it.kind === "prefecture" || it.kind === "county") {
      const lv = it.kind;
      App.panels.locateAdminOnMap(lv, it.adcode).then(() => {
        App.panels.showAdminDetail(lv, it.adcode);
      });
    }
  }

  // ---------------- Global Event Delegation ----------------

  function setupEventDelegation() {
    document.addEventListener("click", (ev) => {
      const actionEl = ev.target.closest("[data-action]");
      if (actionEl) {
        const action = actionEl.dataset.action;
        if (App.panels.handleAction(action, actionEl)) return;
        switch (action) {
          case "zoom-in": App.map.zoomBy(1.4); return;
          case "zoom-out": App.map.zoomBy(1 / 1.4); return;
          case "reset-camera": App.map.fitMain(); App.map.requestRender(); U.toast("已复位到全国主视图（南海诸岛见右下角独立附图框）"); return;
          case "toggle-theme": {
            S().theme = S().theme === "dark" ? "light" : "dark";
            document.documentElement.setAttribute("data-theme", S().theme);
            App.map.requestRender();
            return;
          }
          case "toggle-left-collapse": {
            U.$("#left-panel").classList.toggle("collapsed");
            setTimeout(() => App.map.requestRender(), 40);
            return;
          }
          case "reload-page": window.location.reload(); return;
          case "copy-serve-cmd": {
            const cmd = U.$("#serve-cmd").textContent;
            if (navigator.clipboard) navigator.clipboard.writeText(cmd).then(() => U.toast("已复制启动命令")).catch(() => {});
            return;
          }
          default: break;
        }
      }

      const viewBtn = ev.target.closest("[data-view-id]");
      if (viewBtn) {
        const vid = viewBtn.dataset.viewId;
        App.panels.handleViewChange(vid);
        // sync hillshade checkbox when entering terrain view
        if (vid === "terrain") {
          S().layers.hillshade = true;
          const cb = U.$('[data-layer="hillshade"]');
          if (cb) cb.checked = true;
        }
        return;
      }

      const gmBtn = ev.target.closest("[data-grid-mode]");
      if (gmBtn) {
        App.panels.handleGridMode(gmBtn.dataset.gridMode);
        return;
      }

      const jumpBtn = ev.target.closest("[data-jump-admin]");
      if (jumpBtn) {
        const ac = jumpBtn.dataset.jumpAdmin;
        App.panels.locateAdminOnMap("province", ac).then(() => App.panels.showAdminDetail("province", ac));
        return;
      }

      const tabBtn = ev.target.closest("[data-modal-tab]");
      if (tabBtn) {
        App.panels.handleModalTab(tabBtn.dataset.modalTab);
        return;
      }

      const miniBtn = ev.target.closest("[data-mini-series]");
      if (miniBtn && S().selectedHex) {
        // re-render mini chart for current hex from selected ref
        const body = U.$("#inspector-body");
        // find block containing selected hex
        const tag = S().selectedHex.tag;
        let foundBlk = null, foundI = -1;
        if (tag === "L25") {
          foundBlk = { tag: "L25", c: C().hexL25.c, m: C().hexL25.m, v: C().hexL25.v };
          for (let i = 0; i < foundBlk.c.length; i++) {
            if (Math.hypot(foundBlk.c[i][0] - S().selectedHex.cx, foundBlk.c[i][1] - S().selectedHex.cy) < 1) { foundI = i; break; }
          }
        } else {
          for (const b of App.store.getAvailableBlocks(tag)) {
            for (let i = 0; i < b.c.length; i++) {
              if (Math.hypot(b.c[i][0] - S().selectedHex.cx, b.c[i][1] - S().selectedHex.cy) < 1) { foundBlk = b; foundI = i; break; }
            }
            if (foundI >= 0) break;
          }
        }
        if (foundBlk && foundI >= 0) App.panels.drawHexMiniChart(foundBlk, foundI, miniBtn.dataset.miniSeries);
      }
    });

    // Form controls
    document.addEventListener("change", (ev) => {
      const t = ev.target;
      if (t.id === "field-select") {
        App.panels.handleFieldChange(t.value);
      } else if (t.id === "legend-scale-mode") {
        S().legendScaleMode = t.value;
        App.map.requestRender();
      } else if (t.id === "admin-label-level") {
        S().adminLabelLevel = t.value;
        App.map.requestRender();
      } else if (t.matches("input[data-layer]")) {
        const key = t.dataset.layer;
        S().layers[key] = t.checked;
        if (key === "scs_inset") S().showScsInset = t.checked;
        if (key === "highlight_admin_mapped") S().highlightAdminMapped = t.checked;
        if (key === "admin_labels") {
          const sel = U.$("#admin-label-level");
          if (sel) sel.disabled = !t.checked;
        }
        App.map.requestRender();
      }
    });

    // Keyboard shortcuts (ignore when typing in inputs)
    document.addEventListener("keydown", (ev) => {
      const tag = (document.activeElement && document.activeElement.tagName || "").toLowerCase();
      const typing = tag === "input" || tag === "textarea" || tag === "select" || (document.activeElement && document.activeElement.isContentEditable);

      if (ev.key === "Escape") {
        if (!U.$("#modal-host").hidden) { App.panels.closeModal(); ev.preventDefault(); return; }
        const sr = U.$("#search-results");
        if (sr && !sr.hidden) { sr.hidden = true; ev.preventDefault(); return; }
        if (!U.$("#detail-drawer").hidden) { App.panels.closeInspector(); ev.preventDefault(); return; }
        S().selectedHex = null; S().selectedAdmin = null; S().selectedCityId = null;
        App.map.requestRender();
        return;
      }
      if (typing) return;

      if (ev.key === "/") {
        ev.preventDefault();
        U.$("#global-search").focus();
      } else if (ev.key === "+" || ev.key === "=") {
        ev.preventDefault(); App.map.zoomBy(1.3);
      } else if (ev.key === "-" || ev.key === "_") {
        ev.preventDefault(); App.map.zoomBy(1 / 1.3);
      } else if (ev.key.startsWith("Arrow") && U.$("#modal-host").hidden) {
        // arrow pan when map canvas or body focused
        const ae = document.activeElement;
        if (ae && ae !== document.body && ae.id !== "map-canvas") return;
        ev.preventDefault();
        const step = 300 / App.map.camera.scale;
        if (ev.key === "ArrowUp") App.map.camera.cy += step;
        else if (ev.key === "ArrowDown") App.map.camera.cy -= step;
        else if (ev.key === "ArrowLeft") App.map.camera.cx -= step;
        else if (ev.key === "ArrowRight") App.map.camera.cx += step;
        App.map.requestRender();
      }
    });
  }

  async function boot() {
    if (window.location.protocol === "file:") {
      const pw = U.$("#file-protocol-warning");
      if (pw) pw.hidden = false;
    }
    try {
      await App.store.loadCore(updateLoadProgress);
      // Show app shell BEFORE map init so canvas parent has non-zero layout size
      U.$("#loading-screen").hidden = true;
      U.$("#app").hidden = false;

      if (window.innerWidth <= 900) U.$("#left-panel").classList.add("collapsed");
      App.map.init();
      App.panels.renderViewGrid();
      App.panels.renderFieldSelect();
      if (S().viewId === "population" && S().fieldId === "pop_total") { S().legendScaleMode = "log-percentile"; const lm = U.$("#legend-scale-mode"); if (lm) lm.value = "log-percentile"; }
      App.panels.updateGridStatusLabel();
      setupSearch();
      setupEventDelegation();

      // Apply shared URL state if present; otherwise render default view
      const applied = await App.panels.applyHashState();
      App.map.requestRender();
      if (!applied) {
        App.panels.updateStatusText("就绪：全国 25km 六边形主图（滚轮放大自动切换 12.5km / 6.25km 网格）");
      }
      const mqNarrow = window.matchMedia("(max-width: 900px)");
      mqNarrow.addEventListener("change", (ev) => {
        U.$("#left-panel").classList.toggle("collapsed", ev.matches);
        App.map.requestRender();
      });
      window.__APP_READY = true;
    } catch (err) {
      console.error("Boot error:", err);
      showLoadError(err);
      window.__APP_ERROR = String(err && err.message ? err.message : err);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
