# Grid Alert — Weather-Driven Power Outage Prediction & Prioritization

Grid Alert is a working prototype for a city electricity utility during Pakistan's
rainy season. Citizens report outages, a prediction pipeline ranks areas by risk
and impact, and operators see where to act first and whether a fix helped.

> **All data is synthetic.** The city, areas, meters, weather, satellite signal,
> outages, reports, costs and model results are generated or illustrative. Nothing
> here is a real WAPDA forecast or utility record.

## What it does

- **Citizen reporting:** choose an area, share GPS or use the area fallback, enter
  a meter number, and track the report from **Received** to **Crew assigned** to
  **Resolved**.
- **Prediction and ranking:** estimate outage probability and expected duration,
  compute an impact score, rank hotspots, and recommend a cost-effective fix.
- **Operator dashboard:** map, live reports, storm simulator, area details, fix
  recommendations, SMS alert preview, and before/after evaluation.
- **Background pipeline:** refreshes predictions and reacts to new reports and
  fixes without a manual retrain.

## Tech stack

| Layer | Tools |
|---|---|
| Backend | Python 3.11+, FastAPI, Uvicorn |
| Database | SQLite via Python's built-in `sqlite3` |
| Data and ML | pandas, NumPy, scikit-learn, joblib |
| Frontend | HTML, CSS, vanilla JavaScript, Leaflet, Chart.js |
| Testing | pytest, httpx |

No Node.js build step and no CDN dependency; Leaflet and Chart.js are vendored
locally under `app/static/vendor/`.

## How it works

```text
Citizen report -> SQLite data -> prediction -> impact score
      -> recommendation -> fix -> monitoring -> model refresh
```

The backend predicts outage probability and expected duration, converts those
estimates into a priority score, and suggests a likely cause and fix. After a fix
is marked implemented, the app compares the periods before and after it.

## Project structure

```text
app/          FastAPI backend, prediction pipeline, model, scoring, static UI
scripts/      smoke_demo.py optional API check
tests/        pytest suite
run.py        one-command launcher
requirements.txt
```

## Run locally

Requires Python 3.11 or newer.

```bash
git clone https://github.com/sbilal-64/weather-driven-power-outage.git
cd weather-driven-power-outage

python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run.py
```

On Windows PowerShell, use `.venv\Scripts\python` instead of `.venv/bin/python`.

On first start, `run.py` generates `data/outage.db` and the model automatically.
Then open:

- Citizen page: <http://localhost:8000/report>
- Operator dashboard: <http://localhost:8000/dashboard>
- API docs: <http://localhost:8000/docs>

`run.py` listens on `0.0.0.0:8000`, so another device on the same Wi-Fi can open
`http://<laptop-LAN-IP>:8000/report` if the firewall allows port 8000.

### Reset data

```bash
.venv/bin/python -m app.datagen
```

This drops and recreates the local database, model and demo reports/fixes.

### Run tests

Tests regenerate the shared local database, so reset it before a demo:

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m app.datagen
```

Optional API check: start the app, then run `.venv/bin/python scripts/smoke_demo.py`
in another terminal.

## Demo flow

1. Open `/dashboard` to see the map, ranked areas and recommended fixes.
2. On `/report`, choose an area, enter a meter serial such as `MTR-1-001`, and submit.
3. Watch the report change from **Received** to **Crew assigned**.
4. Move the storm sliders to a severe setting; the map and ranking update. Use
   **Reset** to restore the baseline.
5. Select an area to inspect its risk, impact score, cause and recommended fix.
6. Mark a fix implemented, then **Fast-forward 14 days** to see the before/after
   chart and verdict.
7. Check the SMS alert preview and model panel.

## Notes and limitations

- **Synthetic evidence only:** results demonstrate the pipeline, not real outage
  forecasting accuracy.
- **Local prototype:** no authentication, multi-city support or distributed queue.
- **Restart behavior:** pending crew assignments are lost when the server stops.
- **Illustrative economics:** fix costs and expected reductions are assumptions,
  not WAPDA quotations.
- **PWA scope:** installable manifest, but no service worker or offline queue.
- **Demo helpers mutate local state:** fast-forward advances the simulated date.

## Documentation

- `SPEC.md` — product and technical requirements
- `REPORT_NOTES.md` — architecture, data flow, model metrics and assumptions
- `RUNBOOK.md` — environment and operating notes
- `PROGRESS.md` — build phases and verification history
