/* Grid Alert — operator dashboard (SPEC.md sections 12, 13, 13b). */
(() => {
  "use strict";

  const POLL_MS = 5000;
  const MAX_RAIN = 90;
  const MAX_WIND = 60;
  const ALERT_PROBABILITY = 0.6;
  const TIER_COLORS = { low: "#12805c", medium: "#f79009", high: "#f04438" };
  const STATUS_LABELS = {
    received: "Received",
    crew_assigned: "Crew assigned",
    resolved: "Resolved",
  };

  const $ = (id) => document.getElementById(id);
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");

  const state = {
    ranking: [],
    recs: new Map(),
    reports: [],
    fixes: [],
    fixByArea: new Map(),
    model: null,
    sim: null,
    selected: null,
    detail: null,
    markers: new Map(),
    map: null,
    charts: { beforeAfter: null, importance: null },
    detailChartKey: "",
    lastUpdated: null,
    lastReportId: null,
    firstRender: true,
    inFlight: false,
    reloadQueued: false,
    simTimer: null,
    simBusy: false,
    simPendingAction: null,
    simTouched: false,
    busy: { fix: false, report: false, forward: false },
  };

  /* ---------- helpers ---------- */

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function cap(value) {
    const text = String(value || "");
    return text ? text.charAt(0).toUpperCase() + text.slice(1) : text;
  }

  function zoneLabel(value) {
    return String(value || "")
      .split("_")
      .map((word) => cap(word))
      .join(" ");
  }

  function fmtInt(value) {
    if (value === null || value === undefined) return "—";
    return Number(value).toLocaleString("en-US");
  }

  function fmtNum(value, digits = 1) {
    if (value === null || value === undefined) return "—";
    return Number(value).toFixed(digits);
  }

  function pct(value) {
    if (value === null || value === undefined) return "—";
    return `${(Number(value) * 100).toFixed(1)}%`;
  }

  function fmtClock(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "—";
    return date.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function fmtStamp(sqlTimestamp) {
    if (!sqlTimestamp) return "—";
    const [datePart, timePart = "00:00"] = sqlTimestamp.split(" ");
    const [year, month, day] = datePart.split("-").map(Number);
    const when = new Date(year, month - 1, day).toLocaleDateString("en-GB", {
      day: "numeric",
      month: "short",
    });
    return `${when}, ${timePart.slice(0, 5)}`;
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    let data = {};
    try {
      data = await response.json();
    } catch (error) {
      data = {};
    }
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
  }

  function toast(message, kind = "info") {
    const box = $("toasts");
    const element = document.createElement("div");
    element.className = `toast ${kind}`;
    element.textContent = message;
    box.appendChild(element);
    setTimeout(() => {
      element.classList.add("leaving");
      setTimeout(() => element.remove(), 220);
    }, 3600);
  }

  function tierChip(tier) {
    return `<span class="tier ${tier}">${cap(tier)}</span>`;
  }

  function verdictChip(verdict) {
    if (verdict === "effective") return '<span class="verdict effective">Effective</span>';
    if (verdict === "needs_review") return '<span class="verdict needs_review">Needs review</span>';
    return '<span class="verdict monitoring">Monitoring</span>';
  }

  function statusChip(status) {
    return `<span class="status ${status}"><span class="status-dot"></span>${STATUS_LABELS[status] || cap(status)}</span>`;
  }

  function areaName(areaId) {
    const row = state.ranking.find((item) => item.area_id === areaId);
    return row ? row.name : `Area ${areaId}`;
  }

  function setConnection(ok) {
    $("live-dot").className = `conn-dot ${ok ? "ok" : "warn"}`;
    $("conn-text").textContent = ok ? "Live" : "Reconnecting…";
  }

  /* ---------- data ---------- */

  async function loadAll() {
    if (state.inFlight) {
      state.reloadQueued = true;
      return;
    }
    state.inFlight = true;
    try {
      const [dashboard, reports, fixes] = await Promise.all([
        api("/api/dashboard"),
        api("/api/reports?limit=50"),
        api("/api/fixes"),
      ]);

      state.ranking = dashboard.ranking || [];
      state.recs = new Map((dashboard.recommendations || []).map((row) => [row.area_id, row]));
      state.reports = reports || [];
      state.fixes = fixes || [];
      state.fixByArea = new Map();
      for (const fix of state.fixes) {
        if (!state.fixByArea.has(fix.area_id)) state.fixByArea.set(fix.area_id, fix);
      }
      state.model = dashboard.model;
      state.sim = dashboard.sim_state;
      state.lastUpdated = dashboard.last_updated ? new Date(dashboard.last_updated) : null;

      if (state.selected === null && state.ranking.length) {
        state.selected = state.ranking[0].area_id;
      }

      $("error-bar").hidden = true;
      renderAll();
      syncSimControls();
      setConnection(true);
      state.firstRender = false;

      if (state.selected !== null && state.detail === null) {
        selectArea(state.selected);
      }
    } catch (error) {
      setConnection(false);
      if (state.firstRender) {
        $("error-bar").hidden = false;
        $("error-text").textContent = error.message;
      }
    } finally {
      state.inFlight = false;
      if (state.reloadQueued) {
        state.reloadQueued = false;
        loadAll();
      }
    }
  }

  /* ---------- header and stats ---------- */

  function renderHeader() {
    $("last-updated").textContent = state.lastUpdated ? fmtClock(state.lastUpdated) : "—";
    $("sim-date").textContent = state.sim ? state.sim.now_date : "—";
    updateAgo();
  }

  function updateAgo() {
    if (!state.lastUpdated) return;
    const seconds = Math.max(0, Math.round((Date.now() - state.lastUpdated.getTime()) / 1000));
    $("updated-ago").textContent =
      seconds < 90 ? `${seconds} s ago` : `${Math.round(seconds / 60)} min ago`;
  }

  function renderStats() {
    const high = state.ranking.filter((row) => row.tier === "high").length;
    const open = state.reports.filter((row) => row.status !== "resolved").length;
    $("stat-high").textContent = String(high);
    $("stat-open").textContent = String(open);
    $("stat-fixed").textContent = String(state.fixByArea.size);
    $("stat-auc").textContent = state.model && state.model.auc ? fmtNum(state.model.auc, 3) : "—";
  }

  /* ---------- map ---------- */

  function initMap() {
    if (!window.L) {
      $("map-note").textContent = "Map library failed to load — area data is still in the table.";
      $("map-note").hidden = false;
      return;
    }
    state.map = L.map("map", {
      center: [31.468, 74.405],
      zoom: 11,
      zoomControl: true,
      attributionControl: true,
    });

    const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    });
    let tileErrors = 0;
    tiles.on("tileerror", () => {
      tileErrors += 1;
      if (tileErrors >= 3) $("map-note").hidden = false;
    });
    tiles.addTo(state.map);
  }

  function markerRadius(customers, min, max) {
    if (max === min) return 10;
    return 7 + 9 * Math.sqrt((customers - min) / (max - min));
  }

  function renderMap() {
    if (!state.map) return;
    const customers = state.ranking.map((row) => row.customers);
    const min = Math.min(...customers);
    const max = Math.max(...customers);

    for (const row of state.ranking) {
      const rec = state.recs.get(row.area_id);
      const radius = markerRadius(row.customers, min, max);
      const color = TIER_COLORS[row.tier] || TIER_COLORS.low;
      const selected = row.area_id === state.selected;

      let marker = state.markers.get(row.area_id);
      if (!marker) {
        marker = L.circleMarker([row.lat, row.lon], {
          radius,
          color,
          weight: 2,
          fillColor: color,
          fillOpacity: 0.22,
        }).addTo(state.map);
        marker.bindPopup("", { closeButton: true, minWidth: 180 });
        marker.on("click", () => selectArea(row.area_id));
        state.markers.set(row.area_id, marker);
      }

      marker.setRadius(radius);
      marker.setStyle({
        color,
        fillColor: color,
        fillOpacity: selected ? 0.4 : 0.2,
        weight: selected ? 3 : 2,
      });
      marker.setPopupContent(
        `<strong>${escapeHtml(row.name)}</strong><br>` +
          `${cap(row.tier)} risk · impact ${fmtNum(row.impact_norm)}<br>` +
          `${escapeHtml(rec ? rec.suggested_fix : "No recommendation")}`,
      );
    }
  }

  /* ---------- ranked table ---------- */

  function fixStateChip(fix) {
    if (fix.verdict === "effective") return '<span class="fix-state effective">Fix in place</span>';
    if (fix.verdict === "needs_review") return '<span class="fix-state review">Needs review</span>';
    return '<span class="fix-state monitoring">Monitoring</span>';
  }

  function renderTable() {
    const body = $("ranking-body");
    if (!state.ranking.length) {
      body.innerHTML = '<tr><td colspan="12" class="empty">Loading areas…</td></tr>';
      return;
    }

    $("table-count").textContent = `${state.ranking.length} areas · ranked by impact`;

    body.innerHTML = state.ranking
      .map((row) => {
        const rec = state.recs.get(row.area_id);
        const fix = state.fixByArea.get(row.area_id);
        const action = fix
          ? fixStateChip(fix)
          : `<button class="btn btn-secondary btn-sm" type="button" data-fix="${row.area_id}">Mark fix</button>`;
        const selected = row.area_id === state.selected ? " selected" : "";
        return `<tr data-area="${row.area_id}" class="${selected}">
          <td class="num">${row.rank}</td>
          <td class="strong">${escapeHtml(row.name)}</td>
          <td>${zoneLabel(row.zone_type)}</td>
          <td class="num">${pct(row.outage_prob)}</td>
          <td class="num">${fmtNum(row.expected_duration_h)} h</td>
          <td class="num">${fmtNum(row.impact_norm)}</td>
          <td>${tierChip(row.tier)}</td>
          <td>${cap(rec ? rec.cause : "—")}</td>
          <td class="fix-cell">${escapeHtml(rec ? rec.suggested_fix : "—")}</td>
          <td class="num">${rec ? fmtInt(rec.cost_pkr) : "—"}</td>
          <td class="num">${rec ? fmtNum(rec.benefit_cost, 2) : "—"}</td>
          <td class="action-cell">${action}</td>
        </tr>`;
      })
      .join("");
  }

  /* ---------- reports feed ---------- */

  function renderReports() {
    const list = $("reports-list");
    if (!state.reports.length) {
      list.innerHTML = '<li class="empty">No reports yet.</li>';
      return;
    }

    const latest = state.reports.slice(0, 12);
    $("reports-count").textContent = `${state.reports.length} recent reports`;

    list.innerHTML = latest
      .map((report) => {
        const isNew = !state.firstRender && state.lastReportId !== null && report.report_id > state.lastReportId;
        const hotspot = report.hotspot_flag
          ? '<span class="pill hotspot">Hotspot</span>'
          : "";
        const action =
          report.status === "resolved"
            ? ""
            : `<button class="btn btn-secondary btn-sm" type="button" data-resolve="${report.report_id}">Mark resolved</button>`;
        return `<li class="feed-item${isNew ? " is-new" : ""}">
          <div class="report-main">
            <div class="report-title">${escapeHtml(areaName(report.area_id))} ${hotspot}</div>
            <div class="report-meta">${statusChip(report.status)} · ${fmtStamp(report.timestamp)} · ${cap(report.cause_estimate || "unknown")}</div>
          </div>
          ${action}
        </li>`;
      })
      .join("");

    if (state.reports.length) {
      state.lastReportId = Math.max(...state.reports.map((report) => report.report_id));
    }
  }

  /* ---------- alerts ---------- */

  function alertMessage(row) {
    const level = row.outage_prob > ALERT_PROBABILITY ? "High" : "Elevated";
    return (
      `${level} outage risk expected in ${row.name} in the next 24h ` +
      `(rank ${row.rank}, ${pct(row.outage_prob)} risk)`
    );
  }

  function renderAlerts() {
    const list = $("alert-list");
    if (!state.ranking.length) {
      list.innerHTML = '<div class="empty">No risk areas yet.</div>';
      return;
    }

    const above = state.ranking.filter((row) => row.outage_prob > ALERT_PROBABILITY);
    const chosen = above.length ? above : state.ranking.slice(0, 3);
    $("alert-note").textContent = above.length
      ? `${above.length} area${above.length === 1 ? "" : "s"} above 60% risk`
      : "No area above 60% risk — showing the three highest-risk areas";

    list.innerHTML = chosen
      .map(
        (row) => `<div class="sms">
          <div class="sms-head"><span>To: registered customers</span><span>${pct(row.outage_prob)} risk</span></div>
          <p>${escapeHtml(alertMessage(row))}</p>
        </div>`,
      )
      .join("");
  }

  /* ---------- model panel ---------- */

  function renderModel() {
    const model = state.model;
    if (!model) {
      $("model-meta").textContent = "No model fit yet — the pipeline is still warming up.";
      $("model-stats").innerHTML = "";
      return;
    }

    $("model-meta").textContent =
      `Last fit ${fmtClock(model.trained_at)} · trigger: ${model.trigger} · ` +
      `${fmtInt(model.n_events)} observed events`;

    $("model-stats").innerHTML = [
      ["AUC", fmtNum(model.auc, 3)],
      ["Precision", fmtNum(model.precision, 2)],
      ["Recall", fmtNum(model.recall, 2)],
      ["Duration MAE", `${fmtNum(model.duration_mae_h)} h`],
    ]
      .map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`)
      .join("");

    if (!state.charts.importance) {
      state.charts.importance = DashboardCharts.initImportance($("importance-chart"));
    }
    DashboardCharts.updateImportance(state.charts.importance, model.feature_importances);
  }

  /* ---------- storm simulator ---------- */

  function sliderValues() {
    return {
      rain: Math.min(MAX_RAIN, Number($("rain").value) || 0),
      wind: Math.min(MAX_WIND, Number($("wind").value) || 0),
    };
  }

  function updateSliderOutputs() {
    const { rain, wind } = sliderValues();
    $("rain-value").textContent = `${rain} mm`;
    $("wind-value").textContent = `${wind} kph`;
  }

  function setSimStatus(message, tone = "") {
    const element = $("sim-status");
    element.textContent = message;
    element.className = `sim-status ${tone}`;
  }

  function syncSimControls() {
    if (!state.sim || state.simTouched) return;
    const active = Boolean(state.sim.override_active);
    $("rain").value = String(active ? Math.min(MAX_RAIN, state.sim.rainfall_mm) : 0);
    $("wind").value = String(active ? Math.min(MAX_WIND, state.sim.wind_kph) : 0);
    updateSliderOutputs();
    setSimStatus(
      active
        ? `Storm override active · ${$("rain").value} mm · ${$("wind").value} kph`
        : "Baseline conditions",
      active ? "active" : "",
    );
  }

  function onSliderInput() {
    state.simTouched = true;
    updateSliderOutputs();
    clearTimeout(state.simTimer);
    state.simTimer = setTimeout(applyStorm, 300);
  }

  async function applyStorm() {
    const { rain, wind } = sliderValues();
    if (rain === 0 && wind === 0) {
      await resetStorm();
      return;
    }
    if (state.simBusy) {
      state.simPendingAction = "apply";
      return;
    }

    state.simBusy = true;
    setSimStatus("Applying storm and re-ranking…", "busy");
    try {
      await api("/api/simulate/weather", {
        method: "POST",
        body: JSON.stringify({ rainfall_mm: rain, wind_kph: wind }),
      });
      state.simTouched = false;
      await loadAll();
      toast(`Storm applied — ${rain} mm rain, ${wind} kph wind`, "ok");
    } catch (error) {
      toast(error.message, "error");
      setSimStatus("Could not apply the storm", "warn");
    } finally {
      state.simBusy = false;
      runPendingSimAction();
    }
  }

  async function resetStorm() {
    if (state.simBusy) {
      state.simPendingAction = "reset";
      return;
    }
    state.simBusy = true;
    setSimStatus("Resetting to baseline…", "busy");
    try {
      await api("/api/simulate/reset", { method: "POST" });
      state.simTouched = false;
      $("rain").value = "0";
      $("wind").value = "0";
      updateSliderOutputs();
      await loadAll();
      toast("Weather reset to baseline", "ok");
    } catch (error) {
      toast(error.message, "error");
    } finally {
      state.simBusy = false;
      runPendingSimAction();
    }
  }

  function runPendingSimAction() {
    const pending = state.simPendingAction;
    state.simPendingAction = null;
    if (pending === "apply") applyStorm();
    if (pending === "reset") resetStorm();
  }

  /* ---------- area detail ---------- */

  async function selectArea(areaId, force = false) {
    if (state.busy.forward) return;
    state.selected = areaId;
    renderTable();
    renderMap();
    renderDetail();

    if (!force && state.detail && state.detail.area_id === areaId) return;
    if (!state.fixByArea.has(areaId)) {
      state.detail = null;
      renderDetail();
      return;
    }

    try {
      const data = await api(`/api/areas/${areaId}/before-after`);
      if (state.selected !== areaId) return;
      state.detail = data;
    } catch (error) {
      if (state.selected !== areaId) return;
      state.detail = null;
    }
    renderDetail();
  }

  function renderDetail() {
    const row = state.ranking.find((item) => item.area_id === state.selected);
    if (!row) {
      $("detail-name").textContent = "Area detail";
      $("detail-tier").innerHTML = "";
      $("detail-sub").textContent = "Select an area from the table or the map.";
      $("detail-kv").innerHTML = "";
      $("detail-result").textContent = "";
      $("detail-verdict").innerHTML = "";
      $("chart-wrap").hidden = true;
      $("chart-empty").hidden = false;
      $("mark-fix-btn").disabled = true;
      return;
    }

    const rec = state.recs.get(row.area_id);
    const fix = state.fixByArea.get(row.area_id);
    const detail = state.detail && state.detail.area_id === row.area_id ? state.detail : null;

    $("detail-name").textContent = row.name;
    $("detail-tier").innerHTML = tierChip(row.tier);
    const fixInPlace = rec && rec.cost_pkr === null && rec.benefit_cost === null;
    if (!rec) {
      $("detail-sub").textContent = "No recommendation for this area yet.";
    } else if (fixInPlace) {
      $("detail-sub").textContent = rec.suggested_fix;
    } else {
      $("detail-sub").textContent =
        `Recommended: ${rec.suggested_fix} · PKR ${fmtInt(rec.cost_pkr)} · ` +
        `est. ${fmtNum(rec.est_resolution_hours, 0)} h to resolve`;
    }

    $("detail-kv").innerHTML = [
      ["Outage risk", pct(row.outage_prob)],
      ["Expected duration", `${fmtNum(row.expected_duration_h)} h`],
      ["Impact score", fmtNum(row.impact_norm)],
      ["Fix date", fix ? fix.implemented_date : "Not fixed"],
    ]
      .map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`)
      .join("");

    $("mark-fix-btn").disabled = Boolean(fix) || state.busy.fix;
    $("mark-fix-btn").textContent = fix ? "Fix already recorded" : "Mark fix implemented";

    const wrap = $("chart-wrap");
    const empty = $("chart-empty");
    const result = $("detail-result");
    const verdict = $("detail-verdict");

    if (detail && detail.weekly && detail.weekly.length) {
      const wasHidden = wrap.hidden;
      wrap.hidden = false;
      empty.hidden = true;
      verdict.innerHTML = verdictChip(detail.verdict);

      const before = detail.before || {};
      const after = detail.after || {};
      if (detail.verdict === "monitoring") {
        const days = after.days || 0;
        result.textContent =
          `Fix recorded on ${detail.fix.implemented_date}. ` +
          `${days} day${days === 1 ? "" : "s"} of after-data so far — fast-forward to simulate the monitoring window.`;
      } else {
        result.textContent =
          `Weather-adjusted outages per 100 mm: ${fmtNum(before.outages_per_100mm, 2)} before → ` +
          `${fmtNum(after.outages_per_100mm, 2)} after` +
          (detail.reduction_pct !== null && detail.reduction_pct !== undefined
            ? ` (${fmtNum(detail.reduction_pct, 1)}% reduction).`
            : ".");
      }

      if (!state.charts.beforeAfter) {
        state.charts.beforeAfter = DashboardCharts.initBeforeAfter($("before-after-chart"));
      }
      const key = [
        detail.fix ? detail.fix.fix_id : "",
        detail.verdict,
        detail.weekly.map((week) => `${week.outages}/${week.reports}`).join(","),
      ].join(":");
      if (state.detailChartKey !== key) {
        state.detailChartKey = key;
        DashboardCharts.updateBeforeAfter(state.charts.beforeAfter, detail);
      }
      if (wasHidden) state.charts.beforeAfter.resize();
    } else {
      wrap.hidden = true;
      empty.hidden = false;
      verdict.innerHTML = "";
      result.textContent = fix
        ? `Fix recorded on ${fix.implemented_date}. Not enough after-data yet — mark it and fast-forward to see the before/after chart.`
        : "No fix recorded for this area yet. Mark the recommended fix to start monitoring.";
      if (state.charts.beforeAfter && state.detailChartKey !== "") {
        state.detailChartKey = "";
        DashboardCharts.updateBeforeAfter(state.charts.beforeAfter, null);
      }
    }
  }

  /* ---------- actions ---------- */

  async function markFix(areaId) {
    const rec = state.recs.get(areaId);
    if (!rec || state.busy.fix || state.fixByArea.has(areaId)) return;

    state.busy.fix = true;
    try {
      await api("/api/fixes", {
        method: "POST",
        body: JSON.stringify({
          area_id: areaId,
          fix_type: rec.suggested_fix,
          cost_pkr: rec.cost_pkr,
        }),
      });
      toast(`Fix recorded for ${areaName(areaId)}`, "ok");
      await loadAll();
      await selectArea(areaId, true);
    } catch (error) {
      toast(error.message, "error");
    } finally {
      state.busy.fix = false;
      renderDetail();
    }
  }

  async function resolveReport(reportId) {
    if (state.busy.report) return;
    state.busy.report = true;
    try {
      await api(`/api/reports/${reportId}/status`, {
        method: "POST",
        body: JSON.stringify({ status: "resolved" }),
      });
      toast(`Report #${reportId} marked resolved`, "ok");
      await loadAll();
    } catch (error) {
      toast(error.message, "error");
    } finally {
      state.busy.report = false;
    }
  }

  async function fastForward() {
    if (state.busy.forward) return;
    state.busy.forward = true;
    const button = $("fast-forward-btn");
    button.disabled = true;
    button.textContent = "Generating 14 days…";
    let generated = false;

    try {
      const result = await api("/api/demo/fast-forward", {
        method: "POST",
        body: JSON.stringify({ days: 14 }),
      });
      toast(`Simulated ${result.days} more days — now ${result.now_date}`, "ok");
      generated = true;
      await loadAll();
    } catch (error) {
      toast(error.message, "error");
    } finally {
      state.busy.forward = false;
      button.disabled = false;
      button.textContent = "Demo: fast-forward 14 days";
    }

    if (generated && state.selected !== null) {
      await selectArea(state.selected, true);
    } else {
      renderDetail();
    }
  }

  /* ---------- render everything ---------- */

  function renderAll() {
    renderHeader();
    renderStats();
    renderMap();
    renderTable();
    renderReports();
    renderAlerts();
    renderModel();
    renderDetail();
  }

  /* ---------- events ---------- */

  function bindEvents() {
    $("ranking-body").addEventListener("click", (event) => {
      const fixButton = event.target.closest("[data-fix]");
      if (fixButton) {
        event.stopPropagation();
        markFix(Number(fixButton.dataset.fix));
        return;
      }
      const row = event.target.closest("tr[data-area]");
      if (row) selectArea(Number(row.dataset.area));
    });

    $("reports-list").addEventListener("click", (event) => {
      const button = event.target.closest("[data-resolve]");
      if (button) resolveReport(Number(button.dataset.resolve));
    });

    $("rain").addEventListener("input", onSliderInput);
    $("wind").addEventListener("input", onSliderInput);
    $("reset-weather").addEventListener("click", resetStorm);
    $("mark-fix-btn").addEventListener("click", () => {
      if (state.selected !== null) markFix(state.selected);
    });
    $("fast-forward-btn").addEventListener("click", fastForward);

    $("retry").addEventListener("click", () => {
      state.firstRender = true;
      loadAll();
    });
  }

  function boot() {
    initMap();
    bindEvents();
    updateSliderOutputs();
    setInterval(updateAgo, 1000);
    setInterval(() => {
      if (!document.hidden) loadAll();
    }, POLL_MS);
    loadAll();
  }

  boot();
})();
