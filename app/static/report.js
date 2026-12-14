/* Grid Alert — citizen report page (SPEC.md sections 10, 13, 13b). */
(() => {
  "use strict";

  const POLL_MS = 5000;
  const STATUS_LABELS = {
    received: "Received",
    crew_assigned: "Crew assigned",
    resolved: "Resolved",
  };

  const $ = (id) => document.getElementById(id);
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");

  const state = {
    areas: [],
    selected: null,
    coords: null,
    reportId: null,
    status: null,
    timer: null,
    busy: false,
  };

  /* ---------- helpers ---------- */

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

  function countUp(element, value, decimals = 0) {
    const target = Number(value) || 0;
    if (reduced.matches) {
      element.textContent = target.toFixed(decimals);
      return;
    }
    const from = Number(element.textContent) || 0;
    const started = performance.now();
    const duration = 650;
    const frame = (now) => {
      const progress = Math.min((now - started) / duration, 1);
      const eased = 1 - Math.pow(1 - progress, 3);
      element.textContent = (from + (target - from) * eased).toFixed(decimals);
      if (progress < 1) requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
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
    if (!response.ok) {
      throw new Error(data.error || `Request failed (${response.status})`);
    }
    return data;
  }

  function setLink(mode, label) {
    const chip = $("link-chip");
    chip.dataset.state = mode;
    $("link-text").textContent = label || mode.toUpperCase();
  }

  function scan() {
    const bar = $("scan-bar");
    if (!bar) return;
    bar.classList.remove("active");
    void bar.offsetWidth;
    bar.classList.add("active");
  }

  function areaName(areaId) {
    const area = state.areas.find((item) => item.area_id === areaId);
    return area ? area.name : `Area ${areaId}`;
  }

  function zoneLabel(zoneType) {
    return zoneType
      .split("_")
      .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
      .join(" ");
  }

  function formatCause(value) {
    if (!value) return "Not known yet";
    return value.charAt(0).toUpperCase() + value.slice(1);
  }

  function setPollNote(mode) {
    const note = $("poll-note");
    if (mode === "done") {
      note.innerHTML = '<span class="dot dot-green"></span> Resolved — updates stopped';
    } else if (mode === "degraded") {
      note.innerHTML = '<span class="dot dot-magenta"></span> Connection lost — retrying';
    } else {
      note.innerHTML = '<span class="dot dot-cyan"></span> Updating automatically';
    }
  }

  function showFormError(message) {
    const box = $("form-error");
    box.textContent = message;
    box.hidden = false;
  }

  /* ---------- areas and coordinates ---------- */

  function setCoords(lat, lon, source) {
    state.coords = { lat: Number(lat), lon: Number(lon), source };
    $("coords").textContent = `${Number(lat).toFixed(5)}, ${Number(lon).toFixed(5)}`;
    $("geo-source").textContent = source === "gps" ? "Your location" : "Area centre";
  }

  function onAreaChange() {
    const areaId = Number($("area").value);
    const area = state.areas.find((item) => item.area_id === areaId);
    if (!area) return;
    state.selected = area;
    $("area-hint").textContent = `Area ${area.area_id}`;
    if (!state.coords || state.coords.source !== "gps") {
      setCoords(area.lat, area.lon, "centroid");
    }
  }

  async function loadAreas() {
    try {
      const areas = await api("/api/areas");
      state.areas = areas;
      const select = $("area");
      select.textContent = "";
      for (const area of areas) {
        const option = document.createElement("option");
        option.value = String(area.area_id);
        option.textContent = `${area.name} · ${zoneLabel(area.zone_type)}`;
        select.appendChild(option);
      }
      $("area-count").textContent = String(areas.length).padStart(2, "0");

      state.selected = areas[0] || null;
      if (state.selected) {
        select.value = String(state.selected.area_id);
        setCoords(state.selected.lat, state.selected.lon, "centroid");
        $("area-hint").textContent = `Area ${state.selected.area_id}`;
      }
      select.addEventListener("change", onAreaChange);
      setLink("online", "Connected");
      loadSimDate();
    } catch (error) {
      setLink("offline", "Offline");
      $("area-hint").textContent = "Unavailable";
      $("submit").disabled = true;
      toast(error.message, "error");
    }
  }

  async function loadSimDate() {
    try {
      const dashboard = await api("/api/dashboard");
      if (dashboard.sim_state && dashboard.sim_state.now_date) {
        $("now-date").textContent = dashboard.sim_state.now_date;
      }
    } catch (error) {
      /* the date is decoration only; the report flow does not depend on it */
    }
  }

  function nearestArea(lat, lon) {
    let best = null;
    let bestDistance = Infinity;
    for (const area of state.areas) {
      const distance = (area.lat - lat) ** 2 + (area.lon - lon) ** 2;
      if (distance < bestDistance) {
        bestDistance = distance;
        best = area;
      }
    }
    return best;
  }

  /* ---------- geolocation ---------- */

  function geoMessage(error) {
    if (!error) return "Location unavailable";
    if (error.code === 1) return "Location permission denied";
    if (error.code === 2) return "Location unavailable";
    if (error.code === 3) return "Location request timed out";
    return "Location unavailable";
  }

  function fallbackLocation(reason) {
    const area = state.selected;
    if (area) setCoords(area.lat, area.lon, "centroid");
    const note = $("geo-note");
    note.hidden = false;
    note.classList.add("warn");
    note.textContent = area
      ? `${reason}. We'll use the centre of ${area.name} instead — you can still report.`
      : `${reason}. Choose your area above — you can still report.`;
    toast("Location unavailable. Using the area centre instead.", "error");
  }

  function useLocation() {
    const button = $("locate");
    const label = button.querySelector("span");

    if (!navigator.geolocation) {
      fallbackLocation("Geolocation is not available in this browser");
      return;
    }

    button.disabled = true;
    label.textContent = "Finding location…";
    $("geo-note").hidden = true;

    navigator.geolocation.getCurrentPosition(
      (position) => {
        button.disabled = false;
        label.textContent = "Use my location";
        const { latitude, longitude } = position.coords;
        const nearest = nearestArea(latitude, longitude);
        if (nearest) {
          state.selected = nearest;
          $("area").value = String(nearest.area_id);
          $("area-hint").textContent = `Area ${nearest.area_id} · matched`;
        }
        setCoords(latitude, longitude, "gps");
        toast("Location added.", "ok");
      },
      (error) => {
        button.disabled = false;
        label.textContent = "Use my location";
        fallbackLocation(geoMessage(error));
      },
      { enableHighAccuracy: true, timeout: 6000, maximumAge: 60000 },
    );
  }

  /* ---------- receipt and polling ---------- */

  function setStatus(status, eta) {
    const badge = $("status-badge");
    badge.classList.remove("crew", "resolved");
    if (status === "crew_assigned") badge.classList.add("crew");
    if (status === "resolved") badge.classList.add("resolved");
    $("status-text").textContent = STATUS_LABELS[status] || String(status);

    const etaBox = $("eta");
    if (status === "crew_assigned" && eta != null) {
      etaBox.hidden = false;
      countUp($("eta-value"), eta, 1);
    } else {
      etaBox.hidden = true;
    }
  }

  function showReceipt(report) {
    const receipt = $("receipt");
    receipt.hidden = true;
    void receipt.offsetWidth;
    receipt.hidden = false;

    const timestamp = report.timestamp || "";
    $("conf-area").textContent = areaName(report.area_id);
    $("conf-cause").textContent = formatCause(report.cause_estimate);
    $("conf-time").textContent = timestamp.slice(11, 16) || "—";
    $("conf-hotspot").textContent = report.hotspot_flag ? "Several reports nearby" : "";
    $("conf-hotspot").classList.toggle("hot", Boolean(report.hotspot_flag));
    countUp($("report-id"), report.report_id);
    state.status = report.status;
    setStatus(report.status, report.eta_hours);
    setPollNote("live");
    receipt.scrollIntoView({
      behavior: reduced.matches ? "auto" : "smooth",
      block: "start",
    });
  }

  function updateReceipt(report) {
    const changed = report.status !== state.status;
    state.status = report.status;
    $("conf-cause").textContent = formatCause(report.cause_estimate);
    $("conf-hotspot").textContent = report.hotspot_flag ? "Several reports nearby" : "";
    $("conf-hotspot").classList.toggle("hot", Boolean(report.hotspot_flag));
    setStatus(report.status, report.eta_hours);

    if (!changed) return;
    if (report.status === "received") {
      setPollNote("live");
    }
    if (report.status === "crew_assigned") {
      const eta = report.eta_hours != null ? ` (estimated ${Number(report.eta_hours).toFixed(1)} h)` : "";
      toast(`Crew assigned${eta}`, "ok");
      setPollNote("live");
    }
    if (report.status === "resolved") {
      toast("Power restored. This report is now closed.", "ok");
      setPollNote("done");
      stopPolling();
    }
  }

  function stopPolling() {
    if (state.timer) {
      clearInterval(state.timer);
      state.timer = null;
    }
  }

  async function poll(reportId) {
    try {
      const report = await api(`/api/reports/${reportId}`);
      setLink("online", "Connected");
      scan();
      updateReceipt(report);
    } catch (error) {
      setLink("offline", "Reconnecting…");
      setPollNote("degraded");
    }
  }

  function startPolling(reportId) {
    stopPolling();
    state.reportId = reportId;
    poll(reportId);
    state.timer = setInterval(() => poll(reportId), POLL_MS);
  }

  /* ---------- submit ---------- */

  function setBusy(busy) {
    const button = $("submit");
    button.dataset.busy = busy ? "true" : "false";
    button.disabled = busy;
    $("cta-label").textContent = busy ? "Sending…" : "Report outage";
  }

  async function submit(event) {
    event.preventDefault();
    if (state.busy) return;

    $("form-error").hidden = true;
    const meter = $("meter").value.trim();

    if (!state.selected) {
      showFormError("Choose an area before reporting.");
      toast("Choose an area first", "error");
      return;
    }
    if (!meter) {
      showFormError("Enter the meter number printed on your meter.");
      $("meter").focus();
      toast("Meter number required", "error");
      return;
    }

    state.busy = true;
    setBusy(true);
    scan();

    try {
      const report = await api("/api/reports", {
        method: "POST",
        body: JSON.stringify({
          meter_serial: meter,
          lat: state.coords ? state.coords.lat : state.selected.lat,
          lon: state.coords ? state.coords.lon : state.selected.lon,
          area_id: state.selected.area_id,
          note: $("note").value.trim() || null,
        }),
      });
      setLink("online", "Connected");
      toast("Report sent. You can follow its status below.", "ok");
      showReceipt(report);
      startPolling(report.report_id);
      $("note").value = "";
    } catch (error) {
      setLink("offline", "Reconnecting…");
      showFormError(error.message);
      toast(error.message, "error");
    } finally {
      state.busy = false;
      setBusy(false);
    }
  }

  /* ---------- boot ---------- */

  $("report-form").addEventListener("submit", submit);
  $("locate").addEventListener("click", useLocation);
  $("meter").addEventListener("input", () => {
    $("form-error").hidden = true;
  });
  loadAreas();
})();
