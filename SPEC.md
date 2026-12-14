# SPEC.md: Weather-Driven Power Outage Prediction & Prioritization System

ICT Group Activity (BSCS). Single source of truth for the whole build. Read it fully before any task. Do not change requirements; if something is ambiguous, pick the simplest option, note it in `PROGRESS.md`, and continue.

---

## 1. Goal

A prototype for Pakistan's weather-driven power outages (especially the rainy season):

1. **Citizen reporting app** (mobile-first web page, installable as a PWA): users report outages with GPS, area and meter serial number.
2. **Prediction and prioritization backend**: continuously running pipeline that ingests reports, weather and (simulated) satellite night-light data, predicts outage probability and expected duration per area, scores impact, ranks hotspots and recommends the most cost-effective fix.
3. **Operator dashboard**: hotspot map, ranked list, recommended fixes with cost, live reports, and before/after monitoring of implemented fixes.

**All data is SYNTHETIC** (WAPDA does not release real data). The UI footer and README must say so.

Demo-first: it must work end to end on a laptop and look good in a 3-4 minute screen recording. Simple and working beats clever.

## 2. Stack (fixed)

- Python 3.11+, FastAPI, uvicorn, SQLite (stdlib `sqlite3`, no ORM), pandas, numpy, scikit-learn, joblib
- Also in `requirements.txt`: `pytest`, `httpx` (FastAPI test client), `pillow` (generates the PWA icons)
- Frontend: plain HTML/CSS/vanilla JS served by FastAPI from `app/static/`. Leaflet for the map and Chart.js for charts, **downloaded by the agent into `app/static/vendor/` and referenced locally** (no CDN dependency; use circle markers so Leaflet needs no image assets). Map tiles may load from OpenStreetMap; if they fail, the area circles must still render on a plain background. No build step, no frameworks.
- No Docker. No auth. No external paid APIs.
- The agent performs all setup itself (venv, installs, git, folders, running tests and the server). See RUNBOOK.md.

## 3. Project structure

```
outage-system/
  SPEC.md  RUNBOOK.md  PROGRESS.md  README.md  requirements.txt  run.py  .gitignore
  app/
    __init__.py
    config.py        # all constants below
    db.py            # connection helper, schema creation, query helpers
    datagen.py       # synthetic data generator (CLI: python -m app.datagen)
    model.py         # features, training, prediction, metrics
    scoring.py       # impact score, normalization, tiers
    recommend.py     # cause estimate, fix catalog, cost-effectiveness
    pipeline.py      # refresh orchestration + background loop
    tracking.py      # fixes, before/after, verdicts, fast-forward demo
    main.py          # FastAPI app, routes, startup (starts background loop)
    static/
      report.html  report.js  dashboard.html  dashboard.js  style.css
      manifest.json  icon-192.png  icon-512.png
      vendor/          # leaflet + chart.js files (local copies)
  data/              # outage.db, model.joblib (gitignored)
  scripts/           # smoke_demo.py
  tests/
```

Run: `python run.py` (generates the data if `data/outage.db` is missing, then starts uvicorn on host `0.0.0.0` port 8000 so a phone on the same Wi-Fi can reach it). Pages: `/report`, `/dashboard`. The agent calls the venv's Python directly (`.venv/bin/python` or `.venv\Scripts\python`) instead of relying on shell activation.

## 4. Config (`app/config.py`)

```
SEED = 42
N_AREAS = 36
N_DAYS = 90
DATA_START = "2026-07-01"          # monsoon season; "today" in the simulation = last day
METERS_PER_AREA = 20
CITY_BBOX = (31.40, 74.20, 31.60, 74.45)   # lat_min, lon_min, lat_max, lon_max (fictional city, map realism only)
CRITICALITY = {"residential":1.0, "commercial":1.5, "industrial":2.0, "hospital_zone":3.0}
TIER_THRESHOLDS = (10.6, 17.0)     # normalized impact: <10.6 low, <17.0 medium, else high (tuned for a 70/20/10 baseline split)
PIPELINE_INTERVAL_SEC = 30         # periodic refresh
PIPELINE_DEBOUNCE_SEC = 3          # refresh shortly after a new report/fix
REFIT_MIN_NEW_EVENTS = 1           # refit model when >= this many new observed events since last fit (demo-friendly)
REFIT_INTERVAL_MIN = 10            # also refit at least this often
DISPATCH_DELAY_SEC = 8             # simulated crew assignment delay
CLUSTER_MIN_REPORTS = 3            # reports in same area within CLUSTER_WINDOW_H => hotspot flag
CLUSTER_WINDOW_H = 2
BEFORE_AFTER_WINDOW_DAYS = 14
EFFECTIVE_REDUCTION_PCT = 30       # fix is "effective" if weather-adjusted outage rate drops >= this
```

## 5. Database schema (SQLite)

Create all tables in `db.py` (`init_db()`); `datagen` drops and recreates them.

- **areas**: `area_id` PK, `name`, `feeder_id`, `lat`, `lon`, `zone_type` (residential/commercial/industrial/hospital_zone), `pop_density` (people/km2), `customers`, `criticality_weight`, `infra_type` (overhead/underground), `line_age_years`, `flood_prone` (0/1), `has_fix` (0/1)
- **meters**: `meter_serial` PK, `area_id`, `feeder_id`
- **weather**: `id` PK, `date`, `area_id`, `temp_c`, `rainfall_mm`, `wind_kph`, `humidity`, `storm_flag`, `flood_flag`. One row per area per day.
- **satellite**: `id` PK, `date`, `area_id`, `baseline_radiance`, `current_radiance`, `drop_pct`, `outage_flag`. (Simulated Black Marble night-light signal.)
- **outages** (observed events, training ground truth): `outage_id` PK, `area_id`, `date`, `start_ts`, `duration_hours`, `cause`, `customers_affected`, `source` ('synthetic'/'citizen')
- **outage_reports**: `report_id` PK, `meter_serial`, `lat`, `lon`, `area_id`, `timestamp`, `note`, `source` ('synthetic'/'citizen'), `status` (received/crew_assigned/resolved), `cause_estimate`, `eta_hours`, `hotspot_flag`, `resolved_ts`
- **impact_scores**: `id` PK, `computed_at`, `area_id`, `outage_prob`, `expected_duration_h`, `expected_outage_hours`, `customers_affected`, `criticality_weight`, `impact_raw`, `impact_norm`, `tier`, `rank`
- **recommendations**: `id` PK, `computed_at`, `area_id`, `cause`, `tier`, `suggested_fix`, `cost_pkr`, `expected_reduction_pct`, `benefit_cost`, `priority`, `est_resolution_hours`
- **fixes**: `fix_id` PK, `area_id`, `fix_type`, `cost_pkr`, `implemented_date`, `verdict`, `notes`
- **model_runs**: `run_id` PK, `trained_at`, `trigger`, `n_rows`, `n_events`, `auc`, `precision`, `recall`, `duration_mae_h`, `feature_importances` (JSON)
- **sim_state**: single row: `rainfall_mm`, `wind_kph`, `override_active` (0/1), `now_date`. Used by the storm simulator.

## 6. Synthetic data (`datagen.py`)

Seeded (`SEED`), deterministic. Fictional city: 36 areas in `CITY_BBOX`, plausible generic names, mixed zone types (~60% residential, 20% commercial, 12% industrial, 8% hospital_zone). Customers 800-6000 per area, pop_density 3000-25000, line_age 3-40 years, ~60% overhead, ~30% flood_prone. 20 meters per area with serials like `MTR-<area_id>-<nnn>`.

**Weather** (90 days, rainy season): daily per area, with a city-wide rain pattern (3-4 heavy rain spells of 2-4 days, otherwise light/none) plus per-area variation. Wind spikes with storms. `storm_flag` if rain > 50 mm or wind > 55 kph; `flood_flag` if rain > 70 mm and area flood_prone.

**Outages** (ground truth, area-day level), logistic probability:
```
logit = -4.2 + 0.035*rain + 0.03*max(wind-30,0) + 0.9*(flood_prone and rain>40)
        + 0.7*(overhead) + 0.04*line_age + 0.5*storm_flag + noise
p = sigmoid(logit)
```
Tune constants so the overall outage rate is about 8-12% of area-days (~300 events). Duration (hours) is lognormal-ish, increasing with rain, overhead and age, clipped to 0.5-24. Cause: flooding, wind damage, transformer overload, aging infrastructure (by dominant driver).

**Satellite**: baseline radiance by zone type; on outage days `drop_pct` 30-80% (scaled by duration), otherwise 0-8% noise; `outage_flag` if drop > 25%.

**Reports**: each outage generates 1+Poisson(customers/1500) synthetic reports with timestamps in the first hours, valid meter serials of that area.

**Historical fixes (seeded)**: 2 areas get a fix around day 50 (one `transformer_waterproofing`, one `underground_cabling`). After the fix date their outage probability is multiplied by (1 - reduction) from the fix catalog. Insert matching `fixes` rows. This makes the before/after view work immediately.

Print a summary at the end (counts, outage rate, per-table rows).

## 7. Risk model (`model.py`)

Two models, scikit-learn:
- **Probability**: `GradientBoostingClassifier` (or RandomForest): P(outage in area on day D).
- **Duration**: `GradientBoostingRegressor`: expected duration in hours, trained on outage rows only.

Features (area-day): `rainfall_mm, wind_kph, humidity, temp_c, storm_flag, flood_flag` (day D, treated as forecast), `drop_pct_lag1` (previous-day satellite drop), `reports_lag1` (previous-day report count), `outages_past_30d`, static: `infra_overhead, line_age_years, flood_prone, pop_density, criticality_weight`.

No label leakage: same-day satellite and same-day reports must NOT be training features.

Training: time-based split (last ~20 days = test). Log AUC, precision, recall, duration MAE to `model_runs` plus feature importances. Save with joblib. Functions: `train(trigger)`, `predict_current()` (returns per-area prob and expected duration using current conditions from section 9), `load_or_train()`.

Live features for prediction: current weather (latest day or simulator override), lag-1 satellite drop, `reports_lag1` replaced by reports in the last 24h from `outage_reports`, outages in past 30d.

## 8. Impact score and recommendations

**Impact** (`scoring.py`), straight from the project plan:
```
impact_raw = (customers_affected / pop_density) * expected_outage_hours * criticality_weight
```
- `customers_affected` = area customers; `expected_outage_hours` = `outage_prob * expected_duration_h`
- `impact_norm` uses FIXED reference bounds, not the current snapshot, so a city-wide storm visibly moves the scores: `ref_min = 0` and `ref_max` = the largest `impact_raw` across all areas under a reference severe storm (rainfall 90 mm, wind 60 kph); `impact_norm = clip(100 * sqrt(impact_raw / ref_max), 0, 100)`. The square root is applied because the top area is about nine times the median under the reference storm and would otherwise flatten everything else. The reference is recomputed and stored only when the model is refit, never on a plain refresh.
- Rank descending by `impact_raw` (rank 1 = worst)
- Tier from `TIER_THRESHOLDS` (tuned once to `(10.6, 17.0)` so the baseline split is about 70% low / 20% medium / 10% high): low / medium / high

**Fix catalog** (`recommend.py`; costs are illustrative assumptions, say so in the UI/report):

| Tier | Fix | Cost (PKR) | Expected reduction |
|---|---|---|---|
| low | Hardware monitoring and routine inspection | 150,000 | 15% |
| medium | Better transformers, waterproofing and rewiring | 2,500,000 | 45% |
| high | Shift to underground cabling | 18,000,000 | 80% |

Rules:
- If an area is already `underground` and tier is high, recommend `Drainage and waterproofing upgrade` (PKR 4,000,000, 50%) instead.
- Cause estimate = rule-based from current conditions and area attributes (flooding / wind damage / transformer overload / aging infrastructure). Shown next to the fix.
- `benefit_cost = (impact_norm * expected_reduction_pct/100) / (cost_pkr / 1,000,000)`; also output `priority` (impact rank) and `est_resolution_hours = round(1 + 0.5*expected_duration_h)`.
- Areas with a fix implemented and verdict "effective" are shown as "fix in place".

## 9. Continuous pipeline (`pipeline.py`)

The model is a continuously running pipeline fed by incoming data; there is no manual "retrain" button anywhere in the UI.

`refresh(trigger)`:
1. Load current state (weather, satellite, reports, outages, fixes, sim override).
2. Refit the model if >= `REFIT_MIN_NEW_EVENTS` new observed events since last fit, or if `REFIT_INTERVAL_MIN` has elapsed. Log to `model_runs`.
3. `predict_current()`, then impact scores, ranks, tiers, then recommendations. Write `impact_scores` and `recommendations` (replace the latest snapshot).
4. Record `last_updated`.

Background loop started in FastAPI startup: runs `refresh("periodic")` every `PIPELINE_INTERVAL_SEC`, and `refresh("event")` `PIPELINE_DEBOUNCE_SEC` after a new report or fix (debounced). Use a lock so refreshes never overlap. Expose `POST /api/pipeline/run` only for tests.

**Storm simulator**: `POST /api/simulate/weather {rainfall_mm, wind_kph}` sets a city-wide override in `sim_state` and triggers an immediate refresh, so the ranking changes live. `POST /api/simulate/reset` clears it.

## 10. Reports and lifecycle

`POST /api/reports` body: `{meter_serial, lat, lon, area_id (optional), note (optional)}`.
- Area resolution: meter serial lookup first, else `area_id`, else nearest area by lat/lon. Invalid input returns 422 with a readable message.
- Store with status `received`. Cause estimate from weather and satellite check for that area. If >= `CLUSTER_MIN_REPORTS` reports in that area within `CLUSTER_WINDOW_H`, set `hotspot_flag`.
- Insert/append an observed `outages` row (source 'citizen', deduped per area-day) so the next refit sees it.
- After `DISPATCH_DELAY_SEC`, auto-set status `crew_assigned` with `eta_hours` from the area's recommendation. Resolution only by operator action (`POST /api/reports/{id}/status`).
- Trigger a debounced pipeline refresh.

**Short term** (hours): priority and crew dispatch with a status the citizen can see. **Long term** (weeks): accumulated reports drive predictive maintenance recommendations.

## 11. Fix tracking and monitoring (`tracking.py`)

- `POST /api/fixes {area_id, fix_type, cost_pkr}` records a fix on today's simulated date and sets `areas.has_fix`.
- `GET /api/areas/{id}/before-after`: for the `BEFORE_AFTER_WINDOW_DAYS` before and after the fix date: outage count, report count, total rainfall, **outages per 100 mm rain** (weather-adjusted), average impact. Verdict: `effective` if the weather-adjusted rate dropped >= `EFFECTIVE_REDUCTION_PCT`, else `needs_review` (flag for the specialized task force); `monitoring` if there is not enough after-data.
- `POST /api/demo/fast-forward {days}` (demo only): generates N more synthetic days (weather, outages, reports, satellite) honoring fix effects, advances `now_date`, so a new fix can be shown being monitored. Clearly mark as demo helper.
- Verdicts feed back: fix types with `effective` verdicts get a "proven" badge in recommendations.

## 12. API summary

```
GET  /api/areas                      POST /api/reports
GET  /api/reports?limit=50           GET  /api/reports/{id}
POST /api/reports/{id}/status        GET  /api/dashboard   (ranking + recs + last_updated + model summary)
GET  /api/areas/{id}                 GET  /api/areas/{id}/before-after
POST /api/fixes                      GET  /api/fixes
POST /api/simulate/weather           POST /api/simulate/reset
GET  /api/model/metrics              GET  /api/alerts   (bonus)
POST /api/pipeline/run  (tests)      POST /api/demo/fast-forward  (demo only)
GET  /report   GET  /dashboard
```

`/api/alerts` (bonus): messages like "High outage risk expected in <area> in the next 24h" for areas with probability above 0.6, shown in a dashboard "Alerts (SMS preview)" panel. Mock only.

## 13. Frontend

**`/report` (citizen app)**: phone-first, single column, large touch targets. "Use my location" button (browser geolocation; on failure or denial fall back to the chosen area's centroid), area dropdown (from `/api/areas`), meter serial input, optional note, big "Report outage" button. After submit: confirmation with report id and a live status badge (received, crew assigned with ETA, resolved) that polls every 5 s. PWA: `manifest.json`, icons, theme color, `display: standalone`, "Add to Home Screen" works. Geolocation needs HTTPS or localhost; README explains using a tunnel (e.g. cloudflared/ngrok) to test on a phone.

**`/dashboard` (operators)**:
- Header: title, "Last updated" timestamp (auto-refresh every 5 s), "Synthetic data" badge
- Map (Leaflet): areas as circles colored by tier, sized by customers, popup with score and fix
- Ranked table: rank, area, zone type, outage probability, expected hours, impact (0-100), tier, cause, recommended fix, cost (PKR), benefit/cost, "Mark fix implemented" button
- Live reports feed with status, hotspot badge, and "Mark resolved" button
- Storm simulator: rainfall and wind sliders (+ reset), re-ranks live
- Area detail panel: before/after chart (Chart.js: weekly outages/reports with a marker on the fix date), verdict badge
- Model panel: last fit time, AUC, feature importances (small bar chart), pipeline status
- Alerts (SMS preview) panel
- Clean, readable styling; no external design frameworks needed

## 13b. Design brief

Look: plain, practical, trustworthy, like a real utility company or banking app. It must NOT look AI-generated or themed.

- Light theme. Background `#f6f7f9`, white cards with a 1px `#e2e5ea` border, 10px radius, soft shadow at most. One accent color, a deep blue (`#1f4fd8`). Status colors muted: amber, green, red.
- System font stack only. Normal sentence-case labels and plain-language copy ("Report an outage", "Your meter number"). 16px+ inputs.
- Do NOT use: neon, glow, gradients, glassmorphism, scanlines or grid backgrounds, clipped corners, monospace all-caps labels, "//" or sector/uplink wording, emoji, decorative badges, hero blocks.
- Use: clear spacing, one strong primary button, simple inline SVG icons, honest empty/loading/error states.
- Motion: subtle only. 150-250ms transitions, status badge change, toast slide-in, new rows fade in, numbers update smoothly. Honor `prefers-reduced-motion`.
- Mobile: single column, 44px+ touch targets, safe-area padding, no horizontal scroll, sticky primary button, works at 360px wide. PWA `theme-color` matches the page.
- Dashboard (Phase 6): the same visual language, a clean data-dense admin look with a neutral table, tier chips (low/medium/high), and a light map.

## 14. Quality bar

- Type hints and short docstrings on public functions; no giant files (> 400 lines)
- Never hardcode absolute paths; use `config.py`
- API errors are JSON with a clear message
- Tests (pytest): impact formula and normalization, tier boundaries, fix catalog rules (underground edge case), report area resolution, datagen determinism, API smoke test for `/api/reports` and `/api/dashboard`
- `README.md`: what it is, synthetic data notice, setup, run commands, demo script steps, architecture diagram (text), limitations and future work (real NASA Black Marble via free Earthdata login, SMS gateway, streaming pipeline, native app, WAPDA data integration)

## 15. Out of scope (do not build)

Authentication, real NASA/WAPDA/SMS integration, native mobile app, a manual "retrain" button, payments, multi-city support, Docker/CI, any paid API.

## 16. Demo flow this system must support

1. Dashboard open: hotspot map, ranking, recommendations.
2. On the phone: file a report (GPS, area, meter serial); status shows received, then crew assigned.
3. Dashboard shows the report appear and rankings update on their own (continuous pipeline), with a new "Last updated".
4. Drag the storm slider: ranking changes live.
5. Open an area: recommended fix and cost, benefit/cost ordering.
6. Mark a fix implemented, fast-forward 14 days, show before/after and verdict.
7. Show alerts preview (bonus).

## 17. Hosting, deployment and storage

- **No hosting is required for the course.** Run it locally and record the demo video. The deliverable is the repo plus the video.
- **Cloudflare Pages is not suitable on its own**: it serves static files, while this project needs a running Python server (FastAPI), a writable SQLite file and a background loop. A static copy of the frontend on Pages would have no backend to talk to.
- **To share a live link from the laptop (optional)**: a free Cloudflare quick tunnel (`cloudflared tunnel --url http://localhost:8000`) gives a temporary HTTPS URL. It needs the `cloudflared` program installed and the laptop to stay on. HTTPS also makes phone GPS work. Without it, a phone on the same Wi-Fi can open `http://<laptop-LAN-IP>:8000/report`, but browsers block GPS on plain HTTP, so the report page falls back to the area centroid (this is why that fallback exists).
- **To deploy for real (future work)**: any host that runs a Python web service with a persistent disk (Render, Railway, Fly.io or a small VPS). Plan: set the start command to `python run.py`, mount a volume for `data/`, or swap SQLite for Postgres. Free tiers change often, so check current terms first.
- **Storage footprint**: the database is a few MB (about 3,300 weather rows, 3,300 satellite rows, a few hundred outages and reports), the model file under 2 MB, source code under 1 MB. The virtual environment (scikit-learn, pandas, numpy) is the largest item at a few hundred MB. Everything fits comfortably in 1 GB. `data/` and `.venv/` are gitignored.
- **Future setup items**: real NASA Black Marble data needs a free Earthdata Login account and HDF5 processing; SMS alerts need a gateway account; a native app needs Flutter or React Native tooling. None are needed now.
