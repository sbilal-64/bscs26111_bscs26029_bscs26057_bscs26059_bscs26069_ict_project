# PROGRESS

Running log of each phase. SPEC.md is the single source of truth.

## Environment (this machine)

- OS: Linux (Ubuntu 24.04), x86_64
- Python: 3.12.3 (`/usr/bin/python3.12`), inside `.venv`
- git: 2.43.0
- Branch: `master`

Exact commands on this OS (no shell activation needed):

```
.venv/bin/python -m app.datagen          # run a module
.venv/bin/python -m pytest -q            # run tests
.venv/bin/python run.py                  # start the app (from Phase 4)
```

## Phase 0 - Setup and scaffold

Done:
- OS checked; Python 3.12.3 and git 2.43.0 present (neither missing).
- `.gitignore` with `data/`, `__pycache__/`, `.venv/`, `*.joblib`, `.pytest_cache/`.
- `.venv` created, 9 spec dependencies installed and pinned in `requirements.txt`.
- Project folders per SPEC section 3, with stub modules containing docstrings.
- `app/config.py` with every constant from SPEC section 4 plus path constants
  (`BASE_DIR`, `DATA_DIR`, `STATIC_DIR`, `DB_PATH`, `MODEL_PATH`) so nothing is hardcoded.
- `app/db.py`: `get_conn()`, `query()`, `execute()`, `init_db()` creating all 11 tables
  from SPEC section 5, plus a seeded single `sim_state` row.
- `PROGRESS.md` and a `README.md` stub.
- Conventions: app modules are flat (`app/db.py` etc.), so they are imported as
  `from app import db` / `from . import config` inside the package. `scripts/` is
  resolved from the repo root; `run.py` will add the root to `sys.path`.

Known issues: none.

Verification:
- venv imports: fastapi, pandas, sklearn, PIL, httpx OK
- `init_db()` creates `data/outage.db` with all 11 tables (names/columns match SPEC section 5)
- `.venv/bin/python -m pytest -q` passes (1 placeholder test)

Note: `untitled-project` is the working folder; SPEC.md and RUNBOOK.md live here.
Branch is `master`, not `main` - left as-is since the repo was initialized this way.

## Phase 1 - Synthetic data generator

Done:
- `app/datagen.py`: seeded (`SEED=42`) generator run via `.venv/bin/python -m app.datagen`.
  Drops `data/outage.db`, recreates the schema, fills 36 areas, 720 meters, 3240 weather
  rows, 3240 satellite rows, ~322 outages, ~1060 reports, 2 seeded fixes and `sim_state`.
- Weather: 3-4 city-wide heavy spells of 2-4 days plus light rain and per-area variation;
  storm/flood flags per SPEC section 6 thresholds.
- Logistic outage model exactly as SPEC section 6; intercept tuned from -4.2 to -4.55
  (allowed by the spec) to land the overall rate at 9.9% / 322 events.
- Durations lognormal-ish by rain/overhead/line age, clipped 0.5-24 h; causes by dominant
  driver with jitter; satellite drops 30-80% on outage days, 0-8% noise otherwise.
- Reports: 1+Poisson(customers/1500) per outage with valid area meter serials; status
  derived from age (resolved / crew_assigned / received); hotspot flag set when an
  area-day has >= `CLUSTER_MIN_REPORTS` reports.
- Seeded historical fixes on day 50 for two overhead areas (transformer waterproofing,
  underground cabling), each halving-ish the outage probability from the catalog reduction;
  matching `fixes` rows and `areas.has_fix` set.
- `tests/test_datagen.py`: determinism (two runs identical), row counts, rate in 8-12%,
  report meter integrity, fixed areas improve after the fix date.

Files touched: `app/datagen.py`, `tests/test_datagen.py`, `PROGRESS.md`.

How to run:
```
.venv/bin/python -m app.datagen     # prints per-table counts, rate and the fixed-area check
.venv/bin/python -m pytest -q       # 5 passed
```

Verification: outage rate 9.9% (322/3240); 3240 weather and 3240 satellite rows, 36 areas;
0 reports with unknown meter serial; fixed areas 16.0% -> 5.0% and 8.0% -> 0.0%;
two separate process runs produce byte-identical summaries.

Ambiguities chosen (simplest option):
- Both seeded fixes were placed on areas that started as overhead so the two fix types make
  sense; `infra_type` is left unchanged (history is not rewritten).
- `impact_scores`, `recommendations` and `model_runs` stay empty by design until Phases 2-3
  fill them; the generator only owns the Phase 1 tables listed in SPEC section 6.
- `hotspot_flag` is computed per area-day (>= `CLUSTER_MIN_REPORTS` reports) as the closest
  seeded approximation of the runtime clustering rule.

Known issues: none.
Note: the project folder was renamed to `Weather Driven Power Outage`; the git repo moved with it.

## Phase 2 - Risk model

Done:
- `app/model.py`: `build_features()` (leakage-free area-day frame), `time_split()` (last 20
  days = test), `train(trigger)`, `load_or_train()`, `predict_current()`.
- Features exactly as SPEC section 7: day-D forecast weather, `drop_pct_lag1`,
  `reports_lag1`, `outages_past_30d` (days D-30..D-1, day D excluded) and static area
  attributes. Same-day satellite and same-day reports are never features.
- Probability model: `GradientBoostingClassifier(max_depth=1, n_estimators=400,
  learning_rate=0.05)`; duration model: `GradientBoostingRegressor` on outage rows only.
  The depth-1 booster was chosen on a validation slice inside the training window
  (val AUC 0.852 vs 0.841 default); the data-generating process is additive, so stumps fit it
  without overfitting the lag features.
- Metrics (AUC, precision, recall, duration MAE, feature importances as JSON) are written to
  `model_runs`; the bundle is saved with joblib to `data/model.joblib` (478 KB).
- `predict_current()` uses the latest weather day per area, lag-1 satellite drop, reports in
  the last 24h (the simulated current day) and outages in the past 30 days, and applies the
  `sim_state` override by replacing rain/wind city-wide and recomputing storm/flood flags.
- `tests/test_model.py`: one row per area with prob in [0,1] and duration > 0; heavy-rain
  override raises the mean probability.

Files touched: `app/model.py`, `tests/test_model.py`, `app/datagen.py`, `PROGRESS.md`.

How to run:
```
.venv/bin/python -c "from app import model; model.train('manual')"
.venv/bin/python -m pytest -q        # 7 passed
```

Verification: AUC 0.764 (> 0.75), precision 0.613, recall 0.339, duration MAE 2.00 h;
predict_current() returns 36 rows (prob 0.020-0.059, duration >= 1.15 h); heavy-rain
override lifts the mean probability from 0.037 to 0.656 and reset restores it.

Phase 1 data change (needed to make the Phase 2 acceptance reachable):
- The committed Phase 1 weather put every rain spell in the first ~40 days, so the last 20
  days (the test split) had no storms at all. The oracle AUC for that window was 0.609, i.e.
  no model could reach 0.75 without leakage.
- `datagen.py`: rain spells are now spread over the whole season (last spell lands in the
  final 20 days); the two seeded fixed areas are chosen deterministically as the highest-risk
  overhead areas instead of at random (random picks stopped improving once a late storm
  existed); the intercept moved from -4.55 to -4.85 (module constant `LOGIT_INTERCEPT`).
- Phase 1 acceptance re-verified: rate 9.4% (306/3240), 3240 weather and satellite rows,
  0 orphan reports, fixed areas 22.0% -> 12.5% and 12.0% -> 2.5%, all 5 datagen tests pass.

Ambiguities chosen (simplest option):
- "Reports in the last 24h" is the simulated current day, since the simulation has no clock
  time (`sim_state.now_date`).
- `outages_past_30d` is computed as a positional 30-day rolling sum per area, which assumes
  one contiguous weather row per area per day (guaranteed by the generator and by the
  UNIQUE(date, area_id) constraint).
- `train()` logs wall-clock `trained_at`; the simulated date stays in `sim_state.now_date`.

Known issues:
- AUC 0.764 clears the 0.75 bar by a thin margin; the ceiling for this test window is 0.769
  because of the noise term in the generator, so further tuning will not move it much.
- Duration MAE is 2.0 h on a 0.5-24 h target.

## Phase 3 - Impact, recommendations, continuous pipeline

Done:
- `app/scoring.py`: `normalize()` (min-max to 0-100), `tier_for()` (TIER_THRESHOLDS: <33 low,
  <66 medium, else high) and `compute_impact(predictions, areas)` with the SPEC section 8
  formula, `expected_outage_hours = prob * duration`, rank 1 = worst (ties broken by area_id).
- `app/recommend.py`: fix catalog by tier, the underground + high-tier edge case (drainage
  upgrade, PKR 4,000,000, 50%), `estimate_cause()` (dominant driver, same rules as the
  generator: flooding / wind damage / transformer overload / aging infrastructure),
  `benefit_cost()`, `est_resolution_hours()` and `build_recommendations()` (priority = rank).
- `app/pipeline.py`: `refresh(trigger)` under a lock, refit rules (>= REFIT_MIN_NEW_EVENTS new
  outage rows since the last fit, or REFIT_INTERVAL_MIN elapsed), snapshot write that replaces
  the previous `impact_scores` / `recommendations` rows, `last_updated()`,
  `start_background_loop()` (periodic refresh every PIPELINE_INTERVAL_SEC in a daemon thread)
  and `request_refresh()` (debounced "event" refresh). No routes are wired yet.
- `app/model.py`: `_current_features()` renamed to `current_features()` so the pipeline can
  read current conditions through a public function.
- `tests/test_scoring.py`: impact formula, normalization, tier boundaries, catalog rules,
  underground edge case through `build_recommendations()`, cause rules, baseline spread.

Files touched: `app/scoring.py`, `app/recommend.py`, `app/pipeline.py`, `app/model.py`,
`tests/test_scoring.py`, `PROGRESS.md`.

How to run:
```
.venv/bin/python -c "from app import pipeline; pipeline.refresh('manual')"
.venv/bin/python -m pytest -q        # 19 passed
```

Verification:
- `refresh('manual')` writes 36 impact_scores and 36 recommendations rows, ranks 1..36,
  impact_norm 0-100, snapshot replaced on every refresh (no accumulation).
- Baseline tiers spread over all three: 2 high, 3 medium, 31 low (norms 100, 80.1, 62.5, 41.0,
  33.5, then <= 29.2).
- Heavy-rain override changes the ranking (top 5 from [34, 3, 11, 5, 9] to [34, 3, 14, 11, 5])
  and reset restores the baseline ranking.
- Refit rules checked on a scratch copy of the database: first refresh fits, an immediate
  second refresh does not, one new outage row makes the next refresh fit again.
- Background loop starts once (no duplicate thread); three `request_refresh()` calls inside the
  debounce window produce exactly one "event" refresh.
- Underground edge case: no underground area currently lands in the high tier at baseline or
  under the storm override, so the rule is covered by the crafted-frame test plus a live guard
  in the baseline test (any high-tier underground area must get the drainage fix).

Ambiguities chosen (simplest option):
- "New observed events since last fit" is `COUNT(*) FROM outages` compared with `n_events` of
  the latest `model_runs` row (the generator keeps one outage row per area-day, so the two
  counts match).
- "Replace the latest snapshot" is implemented as delete-all + insert, so only the current
  snapshot is stored; `last_updated()` reads `MAX(computed_at)` from `impact_scores`.
- "Fix in place" (SPEC section 8) is not stored: `recommendations` has no column for it, so it
  belongs with the tracking/dashboard phase.
- Cause estimate uses the generator's dominant-driver scores without the generator's random
  jitter, so it is deterministic for a given set of conditions.

Known issues:
- Tier split is right-skewed (31 of 36 areas low). The formula and the min-max normalization
  are fixed by SPEC section 8 and `customers / pop_density` is heavy-tailed, so the top areas
  compress the rest; the ranking itself stays well graded.
- Under a storm override the tier counts barely move (2 high / 4 medium / 30 low) because the
  override lifts every area's probability together; the ranking order still changes.

## Phase 3b - Fixed-reference impact normalization

Done:
- `app/scoring.py`: `impact_raw` unchanged; `impact_norm = clip(100 * sqrt(raw / ref_max), 0, 100)`
  against FIXED reference bounds (`ref_min = 0`, `ref_max` = largest `impact_raw` across all
  areas under the reference severe storm 90 mm / 60 kph). `compute_raw()` was split out of
  `compute_impact()`, which now takes `ref_max`; `load_reference()` / `save_reference()` own the
  stored reference (`data/impact_ref.json`).
- `app/pipeline.py`: `_refit_due()` also returns True when no reference is stored, so the
  reference is recomputed and stored only inside a refit (`model.train()` then
  `save_reference(_reference_max(areas))`), never on a plain refresh.
- `app/model.py`: `current_features(override)` and `predict_current(override)` accept a forced
  `(rainfall_mm, wind_kph)` scenario, used for the reference storm without touching `sim_state`.
- `app/config.py`: `TIER_THRESHOLDS = (10.6, 17.0)` (tuned once), `IMPACT_REF_STORM = (90.0, 60.0)`,
  `IMPACT_REF_PATH`.
- `SPEC.md` section 8 updated (approved deviation): fixed reference bounds, sqrt compression,
  thresholds tuned for a 70/20/10 baseline split. Section 4 still lists `(33, 66)` and was left
  untouched because only section 8 was approved for the update.
- `tests/test_scoring.py`: fixed-reference normalization (including clipping), tier boundaries
  read from `config.TIER_THRESHOLDS`, baseline share assertions, a test that the stored reference
  equals the severe-storm maximum and is not rewritten by a plain refresh, and a heavy-rain test
  (top score rises, medium+high >= 40%, reset restores the baseline).

Files touched: `app/scoring.py`, `app/pipeline.py`, `app/model.py`, `app/config.py`, `SPEC.md`,
`tests/test_scoring.py`, `PROGRESS.md`.

How to run:
```
.venv/bin/python -c "from app import pipeline; pipeline.refresh('manual')"
.venv/bin/python -m pytest -q        # 21 passed
```

Verification:
- Baseline split: 25 low (69%) / 7 medium (19%) / 4 high (11%); norms 4.4-27.1; ranks 1..36.
- Heavy-rain override (95 mm / 70 kph): 36 high, medium+high 100% (>= 40%); the top area rises
  from 27.1 to 100.
- Reference storm (90 mm / 60 kph): 34 high / 2 medium; norms 15.6-100.
- Reset restores the baseline snapshot exactly; ranks 1..36 hold in every snapshot.
- The reference file is unchanged by a refresh that does not refit (covered by a test).

Ambiguities chosen (simplest option):
- The square root is applied: under the reference storm the top area is about 9x the median, and
  linear scaling would squeeze the whole baseline into 0-7 of the 0-100 scale.
- A missing reference file forces one refit, so the "only on refit" rule holds even right after
  this change (the existing model artifact predates the reference).
- The stored reference keeps the scenario values next to `ref_max` for readability.

Known issues:
- Under an override stronger than the reference storm (e.g. 95 mm / 70 kph) most areas clip at
  100, so the score saturates and only the ranking separates the top areas. Raising
  `IMPACT_REF_STORM` to the top of the dashboard slider range would remove the clipping.
- Thresholds were tuned once against the current model; a refit that shifts the baseline
  predictions will move the split slightly away from 70/20/10.

## Phase 4 - API, report lifecycle, fix tracking

Done:
- `app/main.py`: every route in SPEC section 12 plus `/report` and `/dashboard`; the lifespan
  startup starts the pipeline background loop. All API errors are JSON with an `error` message
  (a validation handler turns FastAPI's error list into one readable sentence).
- Report flow (SPEC section 10): area resolution (meter serial, then `area_id`, then nearest area
  by lat/lon), status `received`, cause estimate from current weather plus the satellite
  night-light check, hotspot flag at `CLUSTER_MIN_REPORTS` reports inside `CLUSTER_WINDOW_H`, a
  citizen `outages` row deduped per area-day, delayed crew assignment after `DISPATCH_DELAY_SEC`
  with the ETA from the area's recommendation, and a debounced pipeline refresh.
- `app/tracking.py`: `record_fix()`, `list_fixes()`, `before_after()` (window stats, outages per
  100 mm rain, average impact, weekly chart series, verdict persisted to `fixes.verdict`) and the
  demo helper `fast_forward(days)`, which appends weather, satellite, outages and reports for N
  days honoring fix effects and advances `sim_state.now_date`.
- `run.py`: generates `data/outage.db` when it is missing, then serves uvicorn on 0.0.0.0:8000.
- `app/static/report.html` and `app/static/dashboard.html`: placeholders until the frontend phase.
- `SPEC.md` section 4: `TIER_THRESHOLDS` updated to the current `(10.6, 17.0)`.
- `tests/test_api.py`: report lifecycle (received -> crew_assigned -> resolved), readable 422s,
  coordinate-based area resolution and the dashboard payload.

Files touched: `app/main.py`, `app/tracking.py`, `run.py`, `app/static/report.html`,
`app/static/dashboard.html`, `tests/test_api.py`, `SPEC.md`, `PROGRESS.md`.

How to run:
```
.venv/bin/python run.py          # generates the data if missing, serves on 0.0.0.0:8000
.venv/bin/python -m pytest -q    # 25 passed
```

Verification (server started in the background, stopped afterwards):
- POST /api/reports with `MTR-1-001` -> 201 `received`, then `crew_assigned` with `eta_hours` 2.0
  after the 8 s dispatch delay.
- Invalid payloads -> 422 with `Send a meter serial, an area_id or GPS coordinates (lat and lon)`
  and `Invalid input: lat: Input should be a valid number...`.
- GET /api/dashboard -> 36 ranking rows, 36 recommendations, `last_updated` and the model summary.
- POST /api/simulate/weather (90/60) changed the ranking (top 5 from [34, 3, 11, 5, 9] to
  [34, 3, 14, 11, 5]); reset restored it.
- Seeded fixes: area 34 -> `effective` (6.024 -> 0.0 outages per 100 mm), area 23 ->
  `needs_review` (no outages in the before window).
- POST /api/fixes (area 3) -> before/after `monitoring`; POST /api/demo/fast-forward {days: 14}
  -> `needs_review` with a 26.3% weather-adjusted drop and `now_date` advanced to 2026-10-12.
- Hotspot: three reports in one area inside the window flagged the third one.
- Every route swept with the test client; `/report` and `/dashboard` return 200.
- `run.py` verified from a missing database: it regenerated the 36 areas and served the app.
- The database was regenerated after the acceptance run so Phase 5 starts from the deterministic
  Phase 1 dataset (`data/` is gitignored and regenerable).

Ambiguities chosen (simplest option):
- Report timestamps use the simulated date plus the wall-clock time, so they feed the model's
  "reports in the last 24h" feature and the cluster window.
- Cause estimate = the recommendation's dominant-driver rule, overridden with
  `transformer overload` when the latest satellite drop is above 25% and the weather is calm
  (an outage the weather does not explain).
- The citizen outage row uses the area's expected duration from the current snapshot and is
  skipped when the area-day already has an outage.
- An unknown meter serial falls through to `area_id` / GPS, as the resolution order implies; it
  only returns 422 when nothing else resolves the area.
- Verdict: `monitoring` only when the after window has fewer than `BEFORE_AFTER_WINDOW_DAYS`
  days; with enough data but no comparable rate (no rain, or a zero before-rate) it is
  `needs_review`.
- "Average impact" in before/after is the mean daily realized impact
  (`customers / pop_density * outage hours * criticality_weight`), because the snapshot table
  only keeps the latest scores.
- Fast-forward weather mirrors the generator's rules with one heavy spell inside the window so
  the weather-adjusted rate is always computable; fix effects use the latest fix per area and
  unknown fix types get no reduction.
- Crew assignment runs in an in-process timer.

Known issues:
- The dispatch timer and the background loop live in the process, so pending crew assignments
  are lost when the server restarts.
- Fast-forward is a demo helper that permanently advances `sim_state.now_date`; the tier
  thresholds tuned in Phase 3b were validated on the original 90-day baseline.
- Static pages are placeholders; the PWA manifest, icons and vendor libraries come with the
  frontend phase.

## Phase 5 - Citizen report page

Done:
- `SPEC.md` section 13b "Design brief" added (theme, palette, avoid list, techniques, animation,
  dynamics, mobile rules, size budget); it was not in the file yet.
- `app/static/style.css`: shared design system — palette CSS variables, fixed grid + scanline
  background, clipped-corner panels built from two clipped layers (1px neon edge plus inner
  fill), monospace readouts, uppercase index labels, inline-SVG icon sizing, button press/glow
  states, pulsing status badge, staggered reveal, toast and scan-bar animations, and a
  `prefers-reduced-motion` block.
- `app/static/report.html` + `app/static/report.js`: phone-first single column with safe-area
  padding and a sticky REPORT OUTAGE button; inline SVG sprite (no emoji); area dropdown from
  `/api/areas`; "use my location" with centroid fallback; meter serial and note fields;
  confirmation receipt with a count-up report id; live polling every 5 s
  (received -> crew assigned with ETA -> resolved), toasts, scan effects and error states.
- `app/static/manifest.json`, `icon-192.png`, `icon-512.png` (Pillow): `display: standalone`,
  `start_url: /report`, `theme_color`/`background_color` `#07090d`, 512 icon also maskable.

Files touched: `app/static/style.css`, `app/static/report.html`, `app/static/report.js`,
`app/static/manifest.json`, `app/static/icon-192.png`, `app/static/icon-512.png`, `SPEC.md`,
`PROGRESS.md`.

How to run:
```
.venv/bin/python run.py     # then open http://localhost:8000/report
```

Verification (headless Chromium at 360x740 and 390x844):
- Console clean (0 page errors, 0 failed requests); no horizontal overflow (`scrollWidth` 360 at
  360 px wide, clean at 320/390/768/1024/1440).
- Submit with a valid meter serial -> receipt with status RECEIVED, then CREW ASSIGNED with ETA
  2.0H after the 8 s dispatch, then RESOLVED after an operator action (badge turns green, polling
  stops).
- Geolocation denial -> "Location permission denied. Using GREEN TOWN centroid — you can still
  report." and the centroid coordinates are kept, so the report still submits.
- Manifest parses in the browser: display standalone, start_url /report, icons 192/512, theme
  `#07090d`; both icons return 200 with the declared pixel sizes.
- Page weight: style.css 16 KB, report.js 12 KB, report.html 7 KB, icons 6/21 KB.

Ambiguities chosen (simplest option):
- No service worker: the brief and acceptance only require a valid manifest, and a cache layer
  would complicate the demo; iOS Safari's "Add to Home Screen" works from the share sheet.
- The simulated date in the top strip comes from one `/api/dashboard` read at load; nothing is
  computed client-side.
- The meter serial wins over the selected area (SPEC section 10), so the receipt can show a
  different area than the dropdown — the receipt always shows the resolved area.
- "Optimistic UI" is limited to the transmitting state and disabled submit; the receipt appears
  only after the server confirms the report.
- Lighthouse is not installed (it would need a download), so the manifest was checked against
  Chrome's installability requirements programmatically and by parsing it inside Chromium.

Known issues:
- Count-up numbers rely on `requestAnimationFrame` and snap to the final value when reduced
  motion is on.
- Geolocation uses a 6 s timeout; on a phone over plain HTTP the browser blocks GPS, so the
  centroid fallback is the normal path (README note comes with the docs phase).
- The dashboard page is still a placeholder; `style.css` already carries the shared components
  it will need.

## Phase 5 restyle - plain utility-app design

Done:
- Replaced `SPEC.md` section 13b with the plain/trustworthy design brief (light theme, one blue
  accent, system fonts, sentence-case copy, subtle motion, same dashboard language for Phase 6).
- Rewrote `app/static/style.css` from scratch: `#f6f7f9` page, white cards with a 1px `#e2e5ea`
  border and 10px radius, `#1f4fd8` accent, muted amber/blue/green status colours, system font
  stack, 48px inputs at 16px, one sticky primary button, 150-250ms transitions and a
  `prefers-reduced-motion` block. Removed every neon, glow, gradient, grid/scanline, clipped
  corner and monospace all-caps style.
- Rewrote `app/static/report.html` markup and copy ("Report an outage", "Meter number",
  "Your location", plain footer disclaimer); kept every element id and the inline SVG icons.
- Updated only the copy and display formatting in `app/static/report.js` (status labels, link
  labels, hints, toasts, cause capitalisation, area/zone names, a guard for the removed scan bar).
  No API call, request body, polling or geolocation logic changed.
- Regenerated the PWA icons as a white bolt on `#1f4fd8` and set manifest/page `theme-color` and
  `background_color` to `#f6f7f9`.

Files touched: `SPEC.md`, `app/static/style.css`, `app/static/report.html`, `app/static/report.js`,
`app/static/manifest.json`, `app/static/icon-192.png`, `app/static/icon-512.png`, `PROGRESS.md`.

Verification (headless Chromium):
- 0 page errors and 0 failed requests at 360x740; no horizontal overflow at 320/360/390/768/1024/1440.
- Submit -> "Received" -> "Crew assigned (estimated 2.0 h)" -> "Resolved"; badge colours, ETA,
  toast and the "updates stopped" note all switch correctly; polling stops on resolve.
- Geolocation denial shows the amber notice and still submits with the area centre.
- Manifest parses in the browser: standalone, start_url `/report`, icons 192/512, theme `#f6f7f9`.
- `pytest` still green (25 passed) - no backend changes.

Ambiguities chosen:
- The connection indicator and the "Simulated grid · 36 areas · data as of ..." line stay: they
  are honest status/data notes, not decoration.
- Status text lives in `STATUS_LABELS`; changing those strings is copy, so it was done in JS while
  leaving the state machine untouched.
- `style.css` keeps dashboard-friendly tokens but the dashboard page itself was not touched.

## Phase 6 - Operator dashboard

Done:
- `app/static/dashboard.html`, `dashboard.css`, `dashboard.js`, `dashboard-charts.js`: light admin
  view in the same visual language as the citizen page (white cards, one blue accent, neutral
  table, tier chips, light map, system type).
- Header with last-updated (auto-refresh), simulated date and the "Synthetic data" badge; stat
  row; Leaflet map with tier-coloured circle markers sized by customers and popups with score +
  fix; ranked table (36 rows) with recommended fix, cost, benefit/cost and "Mark fix" buttons;
  live reports feed with status, hotspot pill and "Mark resolved"; storm simulator capped at
  90 mm / 60 kph with reset; area detail with the Chart.js before/after chart, a fix marker line,
  verdict and demo fast-forward; model panel with last fit, AUC/precision/recall/MAE and a
  feature-importance bar chart; alerts panel (areas above 60% risk, else the top three).
- Leaflet 1.9.4 and Chart.js 4.4.7 downloaded into `app/static/vendor/` and loaded locally, no
  CDN. Circle markers only, so no marker image assets; if tiles fail a note appears and the
  circles stay on the plain map background.
- Polls `/api/dashboard` and `/api/reports` every 5 s (plus `/api/fixes`). Existing endpoints
  only - the backend is unchanged.

Files touched: `app/static/dashboard.html`, `app/static/dashboard.css`, `app/static/dashboard.js`,
`app/static/dashboard-charts.js`, `app/static/vendor/leaflet.js`, `app/static/vendor/leaflet.css`,
`app/static/vendor/chart.umd.js`, `PROGRESS.md`.

How to run:
```
.venv/bin/python run.py     # http://localhost:8000/dashboard
```

Verification (headless Chromium, 1440 and 390):
- Console clean at 1440 (0 page errors, 0 failed requests); no horizontal overflow at
  390/768/1024/1440.
- 36 table rows and 36 markers; the top rows ("High: Krishan Nagar / Shadman Colony / Kot
  Lakhpat") match the map colours; marker popup shows "High risk · impact 27.4 · Shift to
  underground cabling".
- Storm 90 mm / 60 kph: high-risk count 4 -> 34, impacts up to 100, order changes (Kot Lakhpat
  7 -> 3), map turns red; reset restores the baseline.
- A citizen report (Green Town, MTR-1-005) appeared at the top of the feed within one poll.
- Mark fix -> "Fix recorded on 2026-09-28, 1 day of after-data" -> fast-forward 14 days ->
  before/after chart with the fix marker and a verdict ("Effective", 0.58 -> 0.00 per 100 mm),
  and the table row shows the fix state.

Ambiguities chosen:
- Alerts: areas above 60% take precedence; when none are (the storm override peaks around 45%),
  the top three ranked areas are shown with a note so the panel is never empty.
- Clicking a map circle also selects the area, keeping map, table and detail panel in sync.
- The table scrolls inside a 580 px container with a sticky header.
- Test data is left in place: the acceptance run recorded fixes on areas 3 and 7 and advanced the
  simulated date to 2026-10-26 (two 14-day fast-forwards). Regenerate `data/outage.db` for a
  clean baseline.

Known issues:
- `dashboard.js` is ~780 lines, over the 400-line guideline in SPEC section 14. Splitting it
  further would need a shared-state refactor, so it is flagged rather than done in this phase.
- Vendored Chart.js (206 KB) and Leaflet (148 KB) are within the 300 KB per-file budget that
  excludes vendor libraries.

## Phase 7 - Integration

Done:
- `scripts/smoke_demo.py`: seven PASS/FAIL API checks for SPEC section 16 using only `httpx`;
  configurable with `--base-url` or `BASE_URL`. Verifies dashboard data, received -> crew assigned,
  automatic report/ranking update, storm re-ranking/reset, benefit/cost choice, fix + fast-forward
  + verdict and alerts. It resets the simulator after each run.
- `app/static/dashboard.js`: selecting an area without a fix no longer fetches its nonexistent
  before/after endpoint, avoiding expected 404 console errors while keeping the empty state.
- `tests/test_api.py`: dispatch timer execution is isolated inside the test client, and the test
  calls the same `_assign_crew` callback explicitly. Prevents delayed writes from racing the
  datagen tests' SQLite regeneration; production dispatch is unchanged.
- Final headless Chromium replay exercised the citizen report and every dashboard interaction in
  one session with console listeners enabled: zero page errors, console errors or failed requests.
- `cloudflared` is not installed. For Ubuntu 24.04, the optional install command is:
  `curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb -o /tmp/cloudflared.deb && sudo apt install /tmp/cloudflared.deb`
  Then, with the app running: `cloudflared tunnel --url http://localhost:8000`.
- LAN IP: `192.168.1.3`. On the same Wi-Fi: `http://192.168.1.3:8000/report`; GPS needs HTTPS,
  so plain HTTP uses the area-centre fallback. All verification servers were stopped.

Files touched: `scripts/smoke_demo.py`, `app/static/dashboard.js`, `tests/test_api.py`,
`PROGRESS.md`. No dependencies or backend API changes; SPEC.md unchanged.

How to run:
```
.venv/bin/python run.py
# in a second terminal:
.venv/bin/python scripts/smoke_demo.py
.venv/bin/python -m pytest -q
```
Run pytest before starting the app because the test suite regenerates the shared local database.
Pass `--base-url http://127.0.0.1:8001` when testing another server.

Verification: `7/7 demo steps passed`; `25 passed`; full browser flow clean at phone and desktop.
Alerts returned an empty valid list at baseline (no probability above 0.6); the browser preview
uses its top-three fallback.

Known issues: smoke and browser acceptance intentionally create reports/fixes and advance the
local simulated date. Regenerate with `.venv/bin/python -m app.datagen` for a fresh demo.
The existing Starlette/httpx deprecation warning remains and does not affect test results.

## Phase 9 - Docs

Done:
- `README.md`: completed per SPEC section 14 with the synthetic-data notice, setup,
  run commands, seven-step demo walkthrough, text architecture diagram and component
  overview, limitations and future work, plus a Deployment and storage section based
  on SPEC section 17 (Cloudflare Pages constraint, optional tunnel, real hosting,
  disk footprint).
- `REPORT_NOTES.md`: report-ready notes covering system architecture, data flow,
  synthetic-data assumptions, leakage-safe model design, the latest recorded model
  metrics and feature importances, impact scoring, fix catalog and costs, continuous
  pipeline, feedback loop, limitations, future work and reproduction commands.
- Metrics were read from the newest `model_runs` row in the local database, not
  copied from earlier prose: run 1, 3,240 rows, 306 events, AUC 0.7636, precision
  0.6129, recall 0.3393, duration MAE 1.9957 h. Dataset counts were also queried from
  SQLite (36 areas, 720 meters, 3,240 weather/satellite rows, 1,045 reports, 2 fixes).
- The README records that pytest regenerates the shared local database and should be
  run before starting the app; `scripts/smoke_demo.py` is documented separately.
- Corrected two report-note claims during review: the dashboard displays benefit/cost
  but has no automatic "best value" selector, and simulator changes refresh
  synchronously while reports/fixes use the three-second debounce.

Files touched: `README.md`, `REPORT_NOTES.md`, `PROGRESS.md`. No code, dependencies,
schema or SPEC.md changes.

How to review:
```
sed -n '1,240p' README.md
sed -n '1,460p' REPORT_NOTES.md
```

Verification: all required README and report sections present; internal documentation
paths checked; `git diff --check` clean; no application code changed. Metrics are a
snapshot of the latest local `model_runs` row and will change if the model is retrained.

Known issues: the final report should quote the newest `model_runs` row at submission
time; the documented run used trigger `test`, because the local database was last
refitted by the test workflow.

## Phase 10 - Silent demo video

Done:
- Created `scripts/make_demo.py`, with browser-stage helpers and scene
  choreography in `scripts/demo_scenes.py` and the injected overlay markup in
  `scripts/demo_stage.html`. It resets the synthetic database, starts and stops
  its own app server, records each scene as a separate headless-Chromium clip,
  normalizes to 1920x1080/30fps, and joins them with 0.5s ffmpeg crossfades.
- Created `demo/demo.mp4`: 113 seconds, H.264, 1920x1080, 30fps, video-only (no
  audio). Scenes: title, problem, citizen report, operator overview, storm
  simulator peak and reset, area recommendations with Krishan Nagar in place and
  Hayatabad under review, medium-tier fix evaluation, alerts/model panel and
  closing card.
- Added a demo stage with a neutral background, injected cursor and click ripple,
  smooth cursor movement, bottom captions of eight words or fewer, and a 1.12x
  display enlargement for the 390x844 phone viewport. The location fallback notice
  and toast are enlarged/widened only for the recording; the notice is removed after
  submission so no half-clipped banner appears. No application code was changed.
- Existing system Playwright/Chromium was reused; no dependency was added to
  `requirements.txt` or the app venv. The recorder checks for ffmpeg and refuses to
  run if the port is already serving.

Files touched: `scripts/make_demo.py`, `scripts/demo_scenes.py`,
`scripts/demo_stage.html`, `demo/demo.mp4`, `PROGRESS.md`. `SPEC.md` and all
application code are unchanged.

How to run:
```
python3 scripts/make_demo.py
```
Stop any existing server on port 8000 first. The script resets the data before and
after recording and removes its temporary clips. Use `--use-running-server` to
iterate against a live server, or `--keep-work` to retain raw clips.

Verification: `ffprobe` reports 113.0s, 1920x1080, 30fps, one H.264 video stream and
no audio; representative frames checked for all eight scenes, the status transition,
the storm peak and reset, and the final closing card. The stopped server and reset
database were confirmed afterwards (36 areas, 1,045 seeded reports, 2 seeded fixes,
baseline weather/date).

Known issues: the map basemap needs network access for OpenStreetMap tiles. Model
metrics shown in the video are a snapshot from the demo run and will change if the
pipeline refits. The video is generated by the local recording run and is not
byte-for-byte deterministic.

## Phase 11 - Team guide

Done:
- Wrote `TEAM_GUIDE.md` in plain language for teammates without an ML background.
  The final version uses short everyday examples and deliberately omits exact data
  counts, metrics, formulas, thresholds and file-by-file code listings. It covers
  the three-sentence project summary, problem and idea, the eight-step flow, the
  three product areas, a 15-row quick glossary (AUC, precision, recall, MAE, PWA,
  SQLite, API, model, gradient boosting and more), nine explained terms, honest
  limits, the seven-step demo, ten viva questions, and exact run commands.
- The underlying `data/outage.db` and latest `model_runs` row were checked before
  simplifying the text, but their figures are intentionally not printed in the
  guide because the requested audience needs the plain explanation, not the data.
- Exported `TEAM_GUIDE.docx` with pandoc 3.1.3 and `TEAM_GUIDE.pdf` through
  WeasyPrint 70.0. The PDF is 3 A4 pages with a title block, section styling,
  code blocks and page numbers.

Files touched: `TEAM_GUIDE.md`, `TEAM_GUIDE.pdf`, `TEAM_GUIDE.docx`,
`PROGRESS.md`. No application code, tests, schema, dependencies or `SPEC.md`
changes.

Verification: all nine requested sections present; 15-term quick glossary; 10 viva
questions; no exact data counts or metrics remain in the guide; `pdfinfo` reports
3 A4 pages; the DOCX archive is valid. The guide's text is a snapshot of the
prototype and the underlying numbers can change after retraining.

Known issues: the docx uses pandoc's default Word styling; the styled PDF is the
formatted reading copy. The local database has a pipeline run from the earlier
data check, but its figures are not quoted in the simplified guide.
