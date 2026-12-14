/* Grid Alert — dashboard charts (SPEC.md section 13, 13b). Uses the local Chart.js build. */
(() => {
  "use strict";

  const INK = "#475467";
  const MUTED = "#667085";
  const BORDER = "#e2e5ea";
  const ACCENT = "#1f4fd8";
  const AMBER = "#b54708";

  const FEATURE_LABELS = {
    rainfall_mm: "Rainfall",
    temp_c: "Temperature",
    wind_kph: "Wind",
    humidity: "Humidity",
    line_age_years: "Line age",
    flood_flag: "Flood flag",
    reports_lag1: "Reports (previous day)",
    pop_density: "Population density",
    outages_past_30d: "Outages (last 30 days)",
    drop_pct_lag1: "Night-light drop",
    storm_flag: "Storm flag",
    infra_overhead: "Overhead lines",
    flood_prone: "Flood-prone area",
    criticality_weight: "Criticality",
  };

  if (window.Chart) {
    Chart.defaults.font.family =
      'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif';
    Chart.defaults.font.size = 11;
    Chart.defaults.color = MUTED;
    Chart.defaults.animation.duration = 300;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      Chart.defaults.animation.duration = 0;
    }
  }

  const fixMarker = {
    id: "fixMarker",
    afterDatasetsDraw(chart) {
      const index = chart.options.plugins.fixMarker && chart.options.plugins.fixMarker.index;
      if (index === undefined || index === null || index < 0) return;
      const { ctx, chartArea, scales } = chart;
      const x = scales.x.getPixelForValue(index);
      if (!Number.isFinite(x) || x < chartArea.left || x > chartArea.right) return;

      ctx.save();
      ctx.strokeStyle = ACCENT;
      ctx.lineWidth = 1.5;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(x, chartArea.top);
      ctx.lineTo(x, chartArea.bottom);
      ctx.stroke();
      ctx.setLineDash([]);

      const alignRight = x > chartArea.right - 96;
      ctx.fillStyle = ACCENT;
      ctx.font = '600 11px system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif';
      ctx.textAlign = alignRight ? "right" : "left";
      ctx.fillText("Fix implemented", x + (alignRight ? -6 : 6), chartArea.top + 11);
      ctx.restore();
    },
  };

  function shortDate(iso) {
    const [year, month, day] = iso.split("-").map(Number);
    return new Date(year, month - 1, day).toLocaleDateString("en-GB", {
      day: "numeric",
      month: "short",
    });
  }

  function initBeforeAfter(canvas) {
    return new Chart(canvas.getContext("2d"), {
      type: "bar",
      data: {
        labels: [],
        datasets: [
          {
            label: "Outages",
            data: [],
            backgroundColor: "rgba(31, 79, 216, 0.7)",
            hoverBackgroundColor: ACCENT,
            borderRadius: 4,
            barPercentage: 0.55,
            categoryPercentage: 0.8,
          },
          {
            label: "Reports",
            type: "line",
            data: [],
            borderColor: AMBER,
            backgroundColor: AMBER,
            borderWidth: 2,
            tension: 0.25,
            pointRadius: 2.5,
            pointHoverRadius: 4,
            fill: false,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: {
            position: "bottom",
            labels: { boxWidth: 10, boxHeight: 10, usePointStyle: true, color: INK },
          },
          tooltip: { padding: 8, boxPadding: 4 },
          fixMarker: { index: null },
        },
        scales: {
          x: {
            grid: { display: false },
            ticks: { color: MUTED },
            border: { color: BORDER },
          },
          y: {
            beginAtZero: true,
            ticks: { precision: 0, color: MUTED },
            grid: { color: BORDER },
            border: { display: false },
          },
        },
      },
      plugins: [fixMarker],
    });
  }

  function updateBeforeAfter(chart, data) {
    const weeks = data && data.weekly ? data.weekly : [];
    chart.data.labels = weeks.map((week) => shortDate(week.week_start));
    chart.data.datasets[0].data = weeks.map((week) => week.outages);
    chart.data.datasets[1].data = weeks.map((week) => week.reports);

    let index = null;
    const fixDate = data && data.fix ? data.fix.implemented_date : null;
    if (fixDate) {
      index = weeks.findIndex(
        (week) => fixDate >= week.week_start && fixDate <= week.week_end,
      );
      if (index < 0) index = null;
    }
    chart.options.plugins.fixMarker = { index };
    chart.update();
  }

  function initImportance(canvas) {
    return new Chart(canvas.getContext("2d"), {
      type: "bar",
      data: {
        labels: [],
        datasets: [
          {
            data: [],
            backgroundColor: "rgba(31, 79, 216, 0.65)",
            hoverBackgroundColor: ACCENT,
            borderRadius: 3,
            barPercentage: 0.7,
          },
        ],
      },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (item) => ` ${(Number(item.parsed.x) * 100).toFixed(1)}%`,
            },
          },
        },
        scales: {
          x: {
            beginAtZero: true,
            ticks: {
              color: MUTED,
              callback: (value) => `${Math.round(Number(value) * 100)}%`,
            },
            grid: { color: BORDER },
            border: { display: false },
          },
          y: {
            ticks: { color: INK },
            grid: { display: false },
            border: { display: false },
          },
        },
      },
    });
  }

  function updateImportance(chart, importances) {
    const entries = Object.entries(importances || {})
      .sort((left, right) => right[1] - left[1])
      .slice(0, 8);
    chart.data.labels = entries.map(([key]) => FEATURE_LABELS[key] || key);
    chart.data.datasets[0].data = entries.map(([, value]) => value);
    chart.update();
  }

  window.DashboardCharts = { initBeforeAfter, updateBeforeAfter, initImportance, updateImportance };
})();
