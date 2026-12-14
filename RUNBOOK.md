# RUNBOOK.md: Phase-by-phase prompts and model switching

How to use: run phases in order. Each phase = one fresh session (new `cmd` session or cleared context), switch the model with `/model`, paste the **Master rules** once, then paste that phase's prompt. Every prompt ends with a hard STOP so the agent does not drift into the next phase. The agent does every command, install and commit itself. When it stops, read its summary (and the YOU CHECK notes), switch models, and move on.

## 0. Setup: what you do vs what the agent does

**You do, once (about 5 minutes):**
1. Create an empty folder (for example `outage-system`) and put `SPEC.md` and `RUNBOOK.md` in it.
2. Open a terminal in that folder and start Command Code (`cmd`, or `cmdc` on Windows). If it is not installed yet: `npm i -g command-code`, then sign in.
3. Approve the agent's command prompts as they appear. If you want fewer prompts, look at the permissions settings in Command Code first.

That is all. From here you only paste prompts.

**The agent handles all of this, phase by phase:**

| When | Setup | Done by |
|---|---|---|
| Phase 0 | OS detection, Python 3.11+ check, `git init`, `.gitignore`, virtual environment, `requirements.txt` (fastapi, uvicorn, pandas, numpy, scikit-learn, joblib, pytest, httpx, pillow), install, pin versions, project folders, first commit | Agent |
| Phase 1 | Generates the database and prints a summary | Agent |
| Phase 4 | Creates `run.py` (one command: data if missing, then server on port 8000), starts and stops the dev server for its own tests | Agent |
| Phase 5 | Generates PWA icons with Pillow | Agent |
| Phase 6 | Downloads Leaflet and Chart.js into `app/static/vendor/` | Agent |
| Phase 7 | Runs the full demo flow and tests, checks whether `cloudflared` is installed | Agent |
| Phase 9 | README with run, hosting and storage notes | Agent |

**Things only you can do (now or later):**

| Item | When | Needed? |
|---|---|---|
| Python 3.11+ and git installed on your machine | Before Phase 0 | Yes. If missing, the agent will tell you exactly what to install and stop. |
| Internet connection during the demo | Recording | Yes, for the OpenStreetMap map tiles. Everything else is local. |
| Phone on the same Wi-Fi, or a Cloudflare tunnel | Recording the phone part | Optional. Without HTTPS the phone's GPS is blocked and the page uses the area centroid. You can also record the report page in a phone-sized browser window on the laptop. |
| Install `cloudflared` | Only for the HTTPS phone link | Optional. The agent tells you the install command if you want it. |
| Windows firewall prompt when the server starts | First run | Click Allow if you want the phone to connect. |
| Screen recorder (OBS, or the OS built-in) | Recording | Yes, for the demo video. |
| Hosting | Never for this deadline | No. See SPEC.md section 17: Cloudflare Pages is static-only and cannot run this backend. |
| Earthdata account, SMS gateway, native app tooling | Future work only | No. Mentioned in the report as future work. |

## Master rules (paste at the START of every session)

```
Read SPEC.md fully, then PROGRESS.md if it exists. SPEC.md is the single source of truth.

Rules for this session:
1. Do ONLY the phase I give you. Do not start, scaffold or "prepare" later phases.
2. Do not change SPEC.md. If something is ambiguous, choose the simplest option and note it in PROGRESS.md.
3. Make targeted edits. Do not rewrite or reformat files you were not asked to touch.
4. Keep code simple and readable. No new dependencies beyond SPEC.md section 2 without asking me.
5. When the phase's acceptance checks pass: run them, append to PROGRESS.md (what was done, files touched, how to run, known issues), run `git add -A && git commit -m "<phase name>"`, then STOP.
6. After stopping, reply with exactly: "PHASE <n> DONE" plus a 5-line summary and any problems. Do not continue and do not ask to continue.
7. If you get stuck on the same error 3 times, STOP, write the error and what you tried to PROGRESS.md, and tell me. Do not keep looping.
8. You do ALL setup and commands yourself: detect my OS, use the project's virtual environment by calling its Python/pip directly (no shell activation), install packages, create folders and files, run tests, start the dev server in the background for your own checks and ALWAYS stop it before you finish, and commit. Ask me only for things only a human can do (installing system software, accounts, testing on my phone), and tell me the exact steps.
9. Any package you install must be added to requirements.txt. Use commands and paths that work on my OS. If git has no user name/email, set local placeholder values for this repo.
```

## Model assignments at a glance

| Phase | Task | Model |
|---|---|---|
| 0 | Scaffold, config, DB schema | DeepSeek V4.1 Flash |
| 1 | Synthetic data generator | DeepSeek V4.1 Flash |
| 2 | Risk model | MiniMax M4 |
| 3 | Impact, recommendations, continuous pipeline | MiniMax M4 |
| 4 | API, report lifecycle, fix tracking | MiniMax M4 |
| 5 | Citizen report page (PWA) | DeepSeek V4.1 Flash |
| 6 | Operator dashboard | DeepSeek V4.1 Flash |
| 7 | Integration, end-to-end test, bug fixing | Kimi K3.1 Pro |
| 8 | Read-only review | GLM-5.4 |
| 9 | README and report notes | DeepSeek V4.1 Flash |

Escalation at any point: if a model fails the same thing twice, switch to Kimi K3.1 Pro with the **Escalation prompt** at the bottom.

---

## Phase 0: Scaffold (DeepSeek V4.1 Flash)

```
PHASE 0: Setup and scaffold.
Do ALL environment setup yourself:
- Detect my OS. Check that Python 3.11+ and git are available; if either is missing, tell me exactly what to install and STOP.
- `git init` if this is not already a repo; create .gitignore (data/, __pycache__/, .venv/, *.joblib, .pytest_cache/).
- Create a virtual environment in .venv, write requirements.txt (fastapi, uvicorn, pandas, numpy, scikit-learn, joblib, pytest, httpx, pillow), install it, then pin requirements.txt to the installed versions.
Then create the project structure from SPEC.md section 3 (empty modules with docstrings are fine), app/config.py with every constant from section 4, and app/db.py with init_db() creating every table in section 5 plus small helper functions (get_conn, query, execute). Create PROGRESS.md (include the exact command for running python and pytest in this OS) and a minimal README.md stub.
Acceptance: the venv's python can import fastapi, pandas, sklearn, PIL and httpx; init_db() creates data/outage.db with all tables; table and column names match SPEC.md exactly; pytest runs (even with zero tests).
Then follow rule 5 and 6. STOP.
```

## Phase 1: Synthetic data (DeepSeek V4.1 Flash)

```
PHASE 1: Synthetic data generator (SPEC.md section 6).
Implement app/datagen.py so `python -m app.datagen` drops/recreates the DB and fills areas, meters, weather, satellite, outages, outage_reports, fixes (including the 2 seeded historical fixes) and sim_state. Seeded and deterministic. Print the summary described in section 6.
Acceptance: running it twice gives identical counts; 36 areas, 90 days of weather per area (3240 rows); overall outage rate between 8% and 12% of area-days; every report's meter_serial exists in meters; the two fixed areas show a visibly lower outage rate after their fix date (print this check); every table has rows.
Add tests/test_datagen.py for determinism and the rate range.
Then follow rule 5 and 6. STOP.
```

**YOU CHECK (5 min):** open the summary output. If the outage rate is off or the fixed areas show no drop, ask the same model to tune the constants once. Everything downstream depends on this data.

## Phase 2: Risk model (MiniMax M4)

```
PHASE 2: Risk model (SPEC.md section 7).
Implement app/model.py: feature building (no label leakage, as specified), time-based split, the probability and duration models, metrics logged to model_runs, joblib save/load, train(trigger), load_or_train(), and predict_current() using current conditions (latest weather day or sim_state override, lag-1 satellite drop, reports in the last 24h, outages in the last 30 days).
Acceptance: `python -c "from app import model; model.train('manual')"` prints AUC, precision, recall, duration MAE and top feature importances; AUC > 0.75 on the test split; predict_current() returns a row per area with outage_prob in [0,1] and expected_duration_h > 0; setting sim_state override to heavy rain raises probabilities on average.
Add tests/test_model.py for the last two checks.
Then follow rule 5 and 6. STOP.
```

## Phase 3: Scoring, recommendations, pipeline (MiniMax M4)

```
PHASE 3: Impact, recommendations, continuous pipeline (SPEC.md sections 8 and 9).
Implement app/scoring.py, app/recommend.py and app/pipeline.py: impact formula with min-max normalization and tiers, fix catalog with the underground edge case, cause estimate, benefit_cost, priority, est_resolution_hours, refresh(trigger) with the refit rules, a lock, and a background loop with debounce that can be started from FastAPI startup (expose start_background_loop() and request_refresh() but do not wire routes yet).
Acceptance: `python -c "from app import pipeline; pipeline.refresh('manual')"` fills impact_scores and recommendations for all 36 areas with ranks 1..36 and normalized impact within 0-100; changing sim_state to heavy rain and refreshing changes the ranking; an already-underground high-tier area gets the drainage fix, not underground cabling.
Add tests/test_scoring.py (formula, normalization, tier boundaries, fix rules).
Then follow rule 5 and 6. STOP.
```

## Phase 4: API and lifecycle (MiniMax M4)

```
PHASE 4: API, report lifecycle, fix tracking (SPEC.md sections 10, 11, 12).
Implement app/main.py (all routes in section 12, static file serving for /report and /dashboard, startup starts the background loop) and app/tracking.py (fixes, before/after with weather-adjusted outage rate and verdicts, demo fast-forward). Implement the report flow exactly as in section 10 including area resolution, hotspot flag, citizen outage row, delayed crew assignment, and requesting a debounced refresh. Static pages can be placeholders for now. Also create run.py in the project root: one command (`python run.py`) that generates the data if data/outage.db is missing, then starts uvicorn on host 0.0.0.0, port 8000.
Acceptance: start the server yourself (in the background, and stop it when done); with curl, POST a report using a valid meter serial and see status move received -> crew_assigned after about 8 seconds; an invalid payload returns 422 with a readable message; GET /api/dashboard returns ranking, recommendations, last_updated and model summary; POST /api/simulate/weather changes the ranking; GET /api/areas/<seeded fixed area>/before-after returns a verdict; POST /api/fixes then POST /api/demo/fast-forward {days:14} then before-after gives monitoring or a verdict.
Add tests/test_api.py smoke tests for /api/reports and /api/dashboard.
Then follow rule 5 and 6. STOP.
```

## Phase 5: Citizen report page (DeepSeek V4.1 Flash)

```
PHASE 5: Citizen report page (SPEC.md section 13, /report only).
Implement app/static/report.html, report.js, style.css (shared styles), manifest.json and icons (generate simple 192 and 512 PNGs yourself with Pillow, already in requirements). Phone-first single column, big touch targets, "Use my location" with fallback to area centroid, area dropdown from /api/areas, meter serial, optional note, big submit button, confirmation with report id and a live status badge polling every 5 seconds. PWA manifest with display standalone. Do not touch the dashboard or backend.
Acceptance: opening /report in a phone-sized browser window and submitting a report works end to end; status updates from received to crew assigned on screen; geolocation denial falls back gracefully; Lighthouse or DevTools shows the manifest is valid.
Then follow rule 5 and 6. STOP.
```

## Phase 6: Operator dashboard (DeepSeek V4.1 Flash)

```
PHASE 6: Operator dashboard (SPEC.md section 13, /dashboard only).
Implement app/static/dashboard.html and dashboard.js using Leaflet and Chart.js. Download their JS/CSS files yourself into app/static/vendor/ and reference them locally (no CDN); use circle markers so no Leaflet image assets are needed; map tiles may come from OpenStreetMap, but if tiles fail to load the map must still show the area circles on a plain background. The page must contain: header with last-updated and "Synthetic data" badge, map colored by tier, ranked table with the recommended fix, cost and benefit/cost, "Mark fix implemented" button, live reports feed with "Mark resolved", storm simulator sliders with reset, area detail with before/after chart and verdict, model panel, and the alerts SMS preview panel. Poll /api/dashboard and /api/reports every 5 seconds. Use only the existing API; if you need a missing endpoint field, tell me instead of changing the backend.
Acceptance: the dashboard loads with data, the table and map agree, dragging the storm slider re-ranks within a few seconds, filing a report from /report makes it appear in the feed, marking a fix and clicking fast-forward shows the before/after chart.
Then follow rule 5 and 6. STOP.
```

## Phase 7: Integration and bug fixing (Kimi K3.1 Pro)

```
PHASE 7: Integration.
Run the full demo flow in SPEC.md section 16 against the running app and fix whatever breaks. Write a small scripts/smoke_demo.py that exercises it through the API and prints PASS/FAIL per step. Fix root causes with minimal, targeted edits; do not refactor or restyle. Run pytest and fix failures.
Acceptance: smoke_demo.py prints all PASS; pytest passes; the demo flow works in the browser with no console errors.
Also check whether `cloudflared` is installed (`cloudflared --version`). Do NOT try to install it. If it is present, tell me the exact command to expose http://localhost:8000 over HTTPS for my phone. If not, tell me the install command for my OS and that it is optional. Also tell me this machine's LAN IP and the URL for a phone on the same Wi-Fi.
Then follow rule 5 and 6. STOP.
```

## Phase 8: Review only (GLM-5.4)

```
PHASE 8: Read-only review. Do NOT modify any code.
Compare the implementation to SPEC.md. Write REVIEW.md listing: (1) requirements not met or only partly met, (2) bugs or risky code, (3) places where the data or model could leak labels or give misleading metrics, (4) anything in the UI that contradicts the spec. Rank findings by severity and keep it concise.
Then follow rule 5 (commit REVIEW.md only) and 6. STOP.
```

Then triage `REVIEW.md` yourself: pick the 3-5 issues that matter for the demo and send them to Kimi K3.1 Pro (or DeepSeek if they are UI-only) as a short fix list.

## Phase 9: Docs (DeepSeek V4.1 Flash)

```
PHASE 9: Docs.
Finish README.md per SPEC.md section 14 (synthetic data notice, setup, run, demo steps, text architecture diagram, limitations, future work), including a Deployment and storage section based on SPEC.md section 17 (why Cloudflare Pages alone does not work, the optional tunnel, real hosting options, disk footprint). Also write REPORT_NOTES.md for my written report: system architecture, data flow, the synthetic data assumptions, the model and its metrics (read them from the database, do not invent numbers), the impact formula, the fix catalog and its assumed costs, the continuous pipeline and the feedback loop, limitations, future work. Do not change code.
Then follow rule 5 and 6. STOP.
```

---

## Escalation prompt (Kimi K3.1 Pro, any time)

```
Read SPEC.md and PROGRESS.md. Problem: <one sentence>. Error or wrong behavior: <paste exact error / what you see>. What was already tried: <list>.
First diagnose the root cause and tell me what it is in 3 lines. Then make the smallest fix that solves it. Do not refactor, rename or restyle anything unrelated. Run the relevant test or command to confirm. Log the fix in PROGRESS.md, commit, and STOP.
```

## Handy habits

- The agent commits after every phase. If a model wrecks something, you can paste "run `git reset --hard HEAD` and tell me what changed" (or run it yourself) to get back to the last good phase.
- New session per phase keeps context small and cache-friendly. SPEC.md plus PROGRESS.md carry the state.
- Watch Studio usage after Phase 2; if the MiniMax pool is draining faster than expected, do Phase 4 with DeepSeek and keep Kimi for Phase 7.
- If DeepSeek output is sloppy in Phase 1 (wrong field names, schema drift), stop and finish that phase with MiniMax M4. Everything depends on it.
- Record the demo only after Phase 7 passes.
