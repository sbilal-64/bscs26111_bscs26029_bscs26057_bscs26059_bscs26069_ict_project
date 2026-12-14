# Report Notes — Grid Alert

Technical notes for the written report on the Weather-Driven Power Outage
Prediction & Prioritization System.

> **Synthetic data notice:** every area, meter, weather observation, satellite
> reading, outage, citizen report, fix and cost in this project is synthetic or
> illustrative. The model metrics below show that the prototype pipeline works on
> its generated dataset; they are not evidence of real-world forecasting accuracy.

## 1. Purpose and scope

The prototype supports three linked activities:

1. Citizens report an outage and can follow its status.
2. A continuously running pipeline predicts outage probability and expected
   duration, converts those into an impact score, ranks areas and recommends a
   cost-effective fix.
3. Operators monitor hotspots, reports and fixes, and compare an area before and
   after a fix.

It is a single-city, single-process demonstration. It does not connect to WAPDA,
a real weather feed, a real satellite product or an SMS gateway.

## 2. System architecture

```text
Citizen page (/report)                 Operator dashboard (/dashboard)
  report.html + report.js                dashboard.html + dashboard.js
             |                                      |
             +------------------+-------------------+
                                |
                     FastAPI routes in app/main.py
        reports, areas, dashboard, fixes, simulation, alerts
                                |
          +---------------------+----------------------+
          |                     |                      |
    app/pipeline.py       app/tracking.py         app/db.py
    refresh, loop,        fixes, before/after,    SQLite helpers
    debounce              verdict, fast-forward   and schema
          |                     |
    app/model.py          app/scoring.py + app/recommend.py
    predict/train         impact, tiers, catalog, benefit/cost
          |                     |
          +---------- data/outage.db ---------------+
                      data/model.joblib

    app/datagen.py creates the seeded synthetic base dataset.
```

**Runtime.** `run.py` generates the database if missing and starts uvicorn on
`0.0.0.0:8000`. FastAPI's startup lifespan starts the pipeline's daemon
background loop.

**Backend.** The backend is Python with FastAPI and stdlib `sqlite3`; there is no
ORM. Prediction uses scikit-learn and the two fitted models are saved with joblib.
The API returns JSON, and errors are returned as JSON with a readable `error`
message.

**Frontend.** The two pages are plain HTML/CSS/vanilla JavaScript served by
FastAPI. Leaflet 1.9.4 and Chart.js 4.4.7 are stored locally under
`app/static/vendor/`, with no CDN or build step. The dashboard polls
`/api/dashboard` and `/api/reports` every five seconds. The citizen receipt polls
its report every five seconds until it is resolved.

**Storage.** `data/outage.db` holds the 11 tables defined in SPEC.md section 5:
`areas`, `meters`, `weather`, `satellite`, `outages`, `outage_reports`,
`impact_scores`, `recommendations`, `fixes`, `model_runs` and `sim_state`.
`data/model.joblib` holds the fitted probability and duration models.
`data/impact_ref.json` stores the fixed impact normalization reference.

## 3. Data flow

1. **Base data generation.** `python -m app.datagen` drops and recreates the
   database, then generates 36 areas, 20 meters per area, 90 days of weather and
   satellite observations, synthetic outages, synthetic citizen reports, two
   historical fixes and the simulator state.
2. **Feature construction.** `model.build_features()` joins each area-day's
   forecast weather with previous-day satellite drop and report count, the previous
   30 days' outages and static area attributes. The current-day outage is the label
   and is never a feature.
3. **Training.** The last 20 days form a time-based test set. The probability
   classifier and duration regressor are fitted on the earlier rows, metrics are
   logged to `model_runs`, and the bundle is saved to `data/model.joblib`.
4. **Current prediction.** `predict_current()` builds one feature row per area for
   the simulated current date. It uses current/latest weather, lagged satellite and
   report signals, recent outages and any active storm override.
5. **Scoring.** `scoring.compute_impact()` calculates expected outage hours, raw
   impact, a fixed-reference normalized score, a tier and a descending rank.
6. **Recommendation.** `recommend.build_recommendations()` estimates a cause,
   selects a catalog fix, computes cost-effectiveness and resolution-time estimate.
7. **Snapshot.** `pipeline.refresh()` replaces the previous 36-row snapshots in
   `impact_scores` and `recommendations`. The dashboard reads that latest snapshot.
8. **New report or fix.** A citizen report is resolved to an area, stored, and
   appended to `outages` (deduped per area-day); it also schedules a debounced
   refresh. A fix is stored in `fixes`, marks the area as fixed and triggers a
   refresh.
9. **Monitoring.** The before/after endpoint compares the 14 days before and after
   the latest fix, computes a weather-adjusted outage rate and persists a verdict.
10. **Demo fast-forward.** The demo helper appends synthetic days and reports,
    advances the simulated date and triggers another refresh, making the
    before/after view populate immediately.

## 4. Synthetic data assumptions

The base data is deterministic using `SEED = 42`, `N_AREAS = 36`,
`N_DAYS = 90` and `DATA_START = 2026-07-01`.

- **City and areas.** The fictional city lies inside the bounding box
  `(31.40, 74.20, 31.60, 74.45)`. Each area has a feeder, centroid, zone type,
  population density, customer count, criticality weight, infrastructure type, line
  age and flood susceptibility. The intended zone mix is roughly 60% residential,
  20% commercial, 12% industrial and 8% hospital zone. Customers range from 800 to
  6,000, population density from 3,000 to 25,000 people/km², line age from 3 to 40
  years, about 60% of areas are overhead and about 30% are flood-prone.
- **Weather.** The season contains three or four city-wide heavy rain spells plus
  per-area variation. A storm is flagged above 50 mm rain or 55 kph wind; a flood is
  flagged above 70 mm rain only in a flood-prone area.
- **Outages.** Area-day outage probability uses a logistic model with a seeded
  noise term:

  ```text
  logit = -4.85
          + 0.035 * rainfall_mm
          + 0.03 * max(wind_kph - 30, 0)
          + 0.9 * (flood_prone and rainfall_mm > 40)
          + 0.7 * (overhead infrastructure)
          + 0.04 * line_age_years
          + 0.5 * storm_flag
          + Normal(0, 0.75)
  p = sigmoid(logit)
  ```

  The intercept was tuned to keep the synthetic outage rate in the specified 8–12%
  range. The current local database contains **306 outages across 3,240 area-days,
  or 9.4%**. Duration is lognormal-like, increases with rain, overhead lines and
  line age, and is clipped to 0.5–24 hours.
- **Satellite.** Night-light baseline radiance depends on zone type. On outage days
  the simulated drop is 30–80%; on non-outage days it is 0–8% noise. A drop above
  25% sets the synthetic outage flag.
- **Reports.** Each synthetic outage produces `1 + Poisson(customers / 1500)`
  citizen reports using real meter serials from that area. The current database has
  **1,045 reports**.
- **Historical fixes.** Two overhead areas receive seeded fixes around day 50
  (implemented date `2026-08-20`): one transformer waterproofing fix and one
  underground-cabling fix. Their post-fix outage probability is reduced according to
  the catalog, so the before/after feature works on first launch.
- **Costs and causes.** Fix costs, reduction percentages and population/asset
  parameters are project assumptions, not utility data. Cause labels are generated
  from the dominant synthetic driver.

These choices deliberately make a demonstrable system. They also mean the learned
model reflects the assumed generating rules; no result should be presented as a
finding about Lahore's or Pakistan's actual grid.

## 5. Prediction model and recorded metrics

Two scikit-learn models are trained on area-day rows:

- **Outage probability:** `GradientBoostingClassifier(max_depth=1,
  n_estimators=400, learning_rate=0.05, random_state=42)`.
- **Expected duration:** `GradientBoostingRegressor(random_state=42)`, trained only
  on observed outage rows.

Features are `rainfall_mm`, `wind_kph`, `humidity`, `temp_c`, `storm_flag`,
`flood_flag`, `drop_pct_lag1`, `reports_lag1`, `outages_past_30d`,
`infra_overhead`, `line_age_years`, `flood_prone`, `pop_density` and
`criticality_weight`.

The evaluation is a time split: the last 20 days (720 area-days) are held out as a
test set. This is stricter than a random split for a time-ordered dataset. Same-day
satellite and same-day reports are excluded from the features to avoid label
leakage; only their previous-day values are used.

### Latest recorded metrics

The following values were read directly from the newest row in the local
`model_runs` table when these notes were written. They were not estimated or copied
from an earlier draft.

| Field | Recorded value |
|---|---|
| `run_id` | 1 |
| `trained_at` | 2026-12-13T17:04:11 |
| `trigger` | test |
| `n_rows` | 3,240 area-days |
| `n_events` | 306 outages |
| AUC | **0.7636** |
| Precision | **0.6129** (61.3%) |
| Recall | **0.3393** (33.9%) |
| Duration MAE | **1.9957 hours** |

Precision, recall and AUC are calculated on the held-out last 20 days at the
classifier's default 0.5 threshold. AUC measures ranking quality; precision is the
share of predicted outages that were actual outages; recall is the share of actual
outages that were detected. The duration MAE is the mean absolute error on actual
test-set outage durations.

AUC clears the project's 0.75 target narrowly. Recall is low at the fixed 0.5
threshold, so the system should be understood as a prioritization prototype, not a
production alarm. The latest run's `trigger` is `test` because the local database
was last refitted through the test workflow; it uses the same training function as a
periodic or event-triggered refit.

### Recorded feature importances

| Feature | Importance | Share |
|---|---:|---:|
| `rainfall_mm` | 0.4795 | 48.0% |
| `temp_c` | 0.4058 | 40.6% |
| `wind_kph` | 0.0437 | 4.4% |
| `humidity` | 0.0204 | 2.0% |
| `line_age_years` | 0.0196 | 2.0% |
| `flood_flag` | 0.0153 | 1.5% |
| `reports_lag1` | 0.0068 | 0.7% |
| `pop_density` | 0.0056 | 0.6% |
| `outages_past_30d` | 0.0018 | 0.2% |
| `drop_pct_lag1` | 0.0014 | 0.1% |
| `storm_flag` | 0.0000 | 0.0% |
| `infra_overhead` | 0.0000 | 0.0% |
| `flood_prone` | 0.0000 | 0.0% |
| `criticality_weight` | 0.0000 | 0.0% |

The classifier assigns most split importance to rainfall and temperature. This
reflects the synthetic generator and the shallow boosted stumps, not a causal claim.
The dashboard displays these importances as a small bar chart.

To reproduce the query on the current database:

```bash
.venv/bin/python -c "from app import db; print(dict(db.query('SELECT run_id, trained_at, n_rows, n_events, auc, precision, recall, duration_mae_h FROM model_runs ORDER BY run_id DESC LIMIT 1')[0]))"
```

Running the tests or retraining can append later `model_runs` rows; use the latest
row at the time of writing the report rather than treating this snapshot as permanent.

## 6. Impact score

For each area:

```text
expected_outage_hours = outage_prob * expected_duration_h
impact_raw = (customers_affected / pop_density)
             * expected_outage_hours
             * criticality_weight
```

`customers_affected` is the area's customer count; `criticality_weight` is 1.0 for
residential, 1.5 for commercial, 2.0 for industrial and 3.0 for hospital zones.

Normalization uses a **fixed reference**, not the current snapshot:

```text
ref_min = 0
ref_max = largest impact_raw across all areas under a 90 mm / 60 kph storm
impact_norm = clip(100 * sqrt(impact_raw / ref_max), 0, 100)
```

The reference is recomputed and stored only when the model is refitted. The square
root prevents a few extreme areas from flattening the rest of the scale. Areas are
ranked by descending `impact_raw`, with rank 1 as the worst area. Tiers come from
`TIER_THRESHOLDS = (10.6, 17.0)`:

- **low:** normalized impact below 10.6
- **medium:** 10.6 to below 17.0
- **high:** 17.0 and above

In the local snapshot at documentation time the split was 25 low, 7 medium and
4 high. Because normalization uses a fixed severe-storm reference, the scores move
visibly when the storm simulator raises the city-wide conditions; areas can clip at
100 under conditions stronger than the reference storm.

## 7. Fix catalog, causes and cost-effectiveness

The prices below are **illustrative assumptions**, not quotations. The expected
reduction is the assumed reduction in outage impact used in cost-effectiveness.

| Impact tier | Recommended fix | Cost (PKR) | Expected reduction |
|---|---|---:|---:|
| Low | Hardware monitoring and routine inspection | 150,000 | 15% |
| Medium | Better transformers, waterproofing and rewiring | 2,500,000 | 45% |
| High | Shift to underground cabling | 18,000,000 | 80% |

Special rule: if an area is already underground and is in the high tier, the
recommendation is **Drainage and waterproofing upgrade**, costing PKR 4,000,000 with
an assumed 50% reduction.

For every area the system also estimates a cause using rule scores for flooding,
wind damage, transformer overload and aging infrastructure, selecting the dominant
driver from current weather, infrastructure and area attributes.

```text
benefit_cost = (impact_norm * expected_reduction_pct / 100)
               / (cost_pkr / 1,000,000)

est_resolution_hours = round(1 + 0.5 * expected_duration_h)
```

`benefit_cost` is therefore normalized impact gained per PKR million spent, and
`priority` equals the impact rank. It lets an operator compare a cheap low-tier
inspection with an expensive high-tier cable upgrade without treating the largest
project as automatically best. The dashboard shows this value beside the cost and
recommended fix so the trade-off is visible in the ranked table.

## 8. Continuous pipeline and feedback loop

`pipeline.refresh(trigger)` runs under a lock:

1. Load areas, current weather, satellite/report lag signals, outages, fixes and any
   simulator override.
2. Refit when at least one new outage event has arrived since the last fit, when ten
   minutes have elapsed, or when no impact reference exists. Training writes a new
   `model_runs` row.
3. Predict current probability and duration for all 36 areas.
4. Compute impact, tiers, ranks and recommendations.
5. Replace the previous `impact_scores` and `recommendations` snapshots and update
   the pipeline's last-updated timestamp.

A startup background thread runs a refresh every 30 seconds. A new report or fix
schedules a debounced refresh three seconds later. Storm simulator weather and reset
call `refresh("simulator")` synchronously, so the ranking changes as soon as the
slider request completes. The dashboard's five-second polling then picks up the new
snapshot without a manual reload.

**Citizen feedback loop.** A report resolves to an area by meter serial first, then
explicit area, then nearest coordinates. It is stored as `received`, contributes a
citizen outage row and raises the report count used by the next refit. After eight
seconds an in-process timer assigns a crew and an ETA. Only an operator action marks
it resolved; the citizen receipt polls until then.

**Fix feedback loop.** Marking a fix writes a `fixes` row at the current simulated
date and sets `areas.has_fix`. The before/after endpoint compares outage and report
counts, rainfall and weather-adjusted outages per 100 mm over the 14 days before and
after. A drop of at least 30% yields `effective`; a smaller drop yields
`needs_review`; insufficient after-data yields `monitoring`. The demo fast-forward
generates future synthetic days that honor the fix reduction and advances the
simulated date, allowing the verdict and Chart.js series to be demonstrated.

The system therefore has two feedback paths: reports become new labelled outage
events for later model refits, and implemented fixes generate measured before/after
verdicts for maintenance decisions. At present, the verdict is stored and displayed,
but the planned "proven fix type" badge is not yet propagated into the
recommendation rows; that remains a future integration item.

## 9. Operator and citizen interfaces

- `/report` handles area selection, meter input, optional GPS (with an area-centre
  fallback) and live status polling. A web app manifest and icons make it
  installable; it has no service worker or offline queue.
- `/dashboard` shows a Leaflet circle map, a neutral ranked table, live reports and
  resolution controls, storm sliders capped at 90 mm / 60 kph, the area detail with
  a Chart.js before/after series and fix marker, model metrics/importances, and an
  SMS-style alerts preview.
- Alerts are generated for areas above 0.6 probability. If no area crosses that
  threshold, the dashboard shows a clearly labelled top-three fallback so the panel
  is not empty.

## 10. Limitations

1. **The evidence is synthetic.** The model is evaluated against generator labels.
   AUC, precision and recall do not transfer to real utility operations without
   real historical data and validation.
2. **Recall is limited.** At the default threshold the latest run detected about
   one third of actual test-window outages, which is weak for an alarm system but
   acceptable for an academic prioritization prototype.
3. **One city, one process.** SQLite, the in-process background thread and the
   crew-assignment timer are simple and reliable for a laptop demo, not for
   concurrent production use. Pending assignments are lost on restart.
4. **No authentication or multi-tenancy.** Every operator action is unauthenticated;
   report resolution and fix recording have no audit trail or roles.
5. **Costs and reductions are assumptions.** The catalog is illustrative and was not
   derived from WAPDA engineering estimates.
6. **Demo operations mutate state.** Fast-forward advances the simulated calendar and
   adds synthetic days. Regenerate the dataset for a clean recording.
7. **Geolocation depends on HTTPS or localhost.** On a phone over plain LAN HTTP the
   page uses the selected area's centroid, which is a deliberate fallback rather than
   precise GPS.
8. **The impact formula reflects project assumptions.** Dividing customers by
   population density and multiplying by criticality is the agreed plan's impact
   proxy, not a measured economic loss model.

## 11. Future work

- Validate against real, anonymised WAPDA feeder and outage records, with a proper
  temporal backtest and probability calibration.
- Integrate real NASA Black Marble night-light data through a free Earthdata Login
  account and HDF5 processing.
- Add a real SMS gateway for citizen alerts and operator notifications.
- Replace polling and in-process timers with a queue/streaming pipeline, durable
  workers and scheduled retraining.
- Move to PostgreSQL and isolate the pipeline from the web process for real hosting.
- Add authentication, audit logs, role-based controls and operator confirmation
  workflows.
- Track model drift, alert precision and fix outcomes over time; promote proven fix
  types into recommendations.
- Build a native app only if the installable web page proves insufficient.

## 12. Reproduction commands

```bash
# Create a fresh deterministic dataset.
.venv/bin/python -m app.datagen

# Train and inspect the latest metrics.
.venv/bin/python -c "from app import model; model.train('report')"

# Run the test suite (it regenerates the shared local dataset).
.venv/bin/python -m pytest -q

# Start the app, then in another terminal run the API demo checks.
.venv/bin/python run.py
.venv/bin/python scripts/smoke_demo.py
```
