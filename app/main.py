"""FastAPI app: routes, report lifecycle and static pages (SPEC.md sections 10, 12, 13)."""

from __future__ import annotations

import json
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, db, model, pipeline, recommend, tracking

REPORT_STATUSES = ("received", "crew_assigned", "resolved")
ALERT_PROBABILITY = 0.6


class ReportIn(BaseModel):
    meter_serial: str | None = None
    lat: float | None = None
    lon: float | None = None
    area_id: int | None = None
    note: str | None = None


class StatusIn(BaseModel):
    status: str


class FixIn(BaseModel):
    area_id: int
    fix_type: str
    cost_pkr: float = Field(gt=0)


class SimulateIn(BaseModel):
    rainfall_mm: float = Field(ge=0)
    wind_kph: float = Field(ge=0)


class FastForwardIn(BaseModel):
    days: int = Field(ge=1, le=90)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Start the continuous pipeline loop when the app comes up."""
    pipeline.start_background_loop()
    yield


app = FastAPI(title="Weather-Driven Power Outage System", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")


@app.exception_handler(RequestValidationError)
async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    """Return one readable sentence instead of the raw validation error list."""
    problems = "; ".join(
        f"{'.'.join(str(part) for part in error['loc'][1:]) or 'body'}: {error['msg']}"
        for error in exc.errors()
    )
    return JSONResponse(status_code=422, content={"error": f"Invalid input: {problems}"})


@app.exception_handler(HTTPException)
async def _http_error(_: Request, exc: HTTPException) -> JSONResponse:
    """Keep every API error as JSON with a clear message."""
    return JSONResponse(status_code=exc.status_code, content={"error": str(exc.detail)})


def _rows(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    return [dict(row) for row in db.query(sql, params)]


def _sim_timestamp() -> str:
    """Simulated timestamp: the simulation's current date plus the wall-clock time."""
    return f"{tracking.sim_now()} {datetime.now().strftime('%H:%M:%S')}"


def _report(report_id: int) -> dict[str, Any]:
    rows = _rows("SELECT * FROM outage_reports WHERE report_id = ?", (report_id,))
    if not rows:
        raise HTTPException(404, f"Report {report_id} not found")
    return rows[0]


def _model_summary() -> dict[str, Any] | None:
    rows = _rows("SELECT * FROM model_runs ORDER BY run_id DESC LIMIT 1")
    if not rows:
        return None
    rows[0]["feature_importances"] = json.loads(rows[0]["feature_importances"] or "{}")
    return rows[0]


def _resolve_area(
    serial: str | None, area_id: int | None, lat: float | None, lon: float | None
) -> int:
    """Meter serial first, then area_id, then the area nearest to the GPS point."""
    if serial:
        row = db.query("SELECT area_id FROM meters WHERE meter_serial = ?", (serial,))
        if row:
            return int(row[0]["area_id"])
    if area_id is not None:
        row = db.query("SELECT area_id FROM areas WHERE area_id = ?", (area_id,))
        if not row:
            raise HTTPException(422, f"Unknown area_id {area_id}")
        return int(row[0]["area_id"])
    if lat is not None and lon is not None:
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise HTTPException(422, "lat must be between -90 and 90 and lon between -180 and 180")
        areas = db.query("SELECT area_id, lat, lon FROM areas")
        nearest = min(areas, key=lambda area: (area["lat"] - lat) ** 2 + (area["lon"] - lon) ** 2)
        return int(nearest["area_id"])
    if serial:
        raise HTTPException(422, f"Unknown meter serial '{serial}'; send area_id or lat/lon as well")
    raise HTTPException(422, "Send a meter serial, an area_id or GPS coordinates (lat and lon)")


def _cause_estimate(area_id: int) -> str:
    """Cause from the area's current weather, adjusted by the satellite night-light check."""
    area = db.query("SELECT * FROM areas WHERE area_id = ?", (area_id,))[0]
    conditions = model.current_features()
    row = conditions[conditions["area_id"] == area_id].iloc[0].to_dict()
    row.update({"zone_type": area["zone_type"], "customers": area["customers"]})
    cause = recommend.estimate_cause(row)

    satellite = db.query(
        "SELECT drop_pct FROM satellite WHERE area_id = ? ORDER BY date DESC LIMIT 1", (area_id,)
    )
    calm = row["rainfall_mm"] < 20 and row["wind_kph"] < 40
    if satellite and satellite[0]["drop_pct"] > 25 and calm:
        return "transformer overload"
    return cause


def _is_hotspot(area_id: int, timestamp: str) -> bool:
    """True when this report completes a cluster inside the hotspot window."""
    since = datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S") - timedelta(
        hours=config.CLUSTER_WINDOW_H
    )
    count = db.query(
        "SELECT COUNT(*) AS n FROM outage_reports WHERE area_id = ? AND timestamp >= ?",
        (area_id, since.strftime("%Y-%m-%d %H:%M:%S")),
    )[0]["n"]
    return count + 1 >= config.CLUSTER_MIN_REPORTS


def _record_outage(area_id: int, timestamp: str, cause: str) -> None:
    """Append an observed outage for the area-day unless one already exists."""
    date = timestamp[:10]
    if db.query("SELECT 1 FROM outages WHERE area_id = ? AND date = ?", (area_id, date)):
        return

    customers = db.query("SELECT customers FROM areas WHERE area_id = ?", (area_id,))[0]["customers"]
    score = db.query("SELECT expected_duration_h FROM impact_scores WHERE area_id = ?", (area_id,))
    db.execute(
        "INSERT INTO outages (area_id, date, start_ts, duration_hours, cause, customers_affected, "
        "source) VALUES (?, ?, ?, ?, ?, ?, 'citizen')",
        (
            area_id,
            date,
            timestamp,
            score[0]["expected_duration_h"] if score else 1.0,
            cause,
            customers,
        ),
    )


def _assign_crew(report_id: int) -> None:
    """Delayed dispatch: crew_assigned with the ETA from the area's recommendation."""
    eta = db.query(
        "SELECT est_resolution_hours FROM recommendations WHERE area_id = "
        "(SELECT area_id FROM outage_reports WHERE report_id = ?)",
        (report_id,),
    )
    db.execute(
        "UPDATE outage_reports SET status = 'crew_assigned', eta_hours = ? "
        "WHERE report_id = ? AND status = 'received'",
        (eta[0]["est_resolution_hours"] if eta else None, report_id),
    )


@app.get("/api/areas")
def list_areas() -> list[dict[str, Any]]:
    """All areas, for the report dropdown and the map."""
    return _rows("SELECT * FROM areas ORDER BY area_id")


@app.get("/api/areas/{area_id}")
def get_area(area_id: int) -> dict[str, Any]:
    """One area with its latest score, recommendation and fixes."""
    areas = _rows("SELECT * FROM areas WHERE area_id = ?", (area_id,))
    if not areas:
        raise HTTPException(404, f"Area {area_id} not found")
    score = _rows("SELECT * FROM impact_scores WHERE area_id = ?", (area_id,))
    recommendation = _rows("SELECT * FROM recommendations WHERE area_id = ?", (area_id,))
    fixes = _rows(
        "SELECT * FROM fixes WHERE area_id = ? ORDER BY implemented_date DESC", (area_id,)
    )
    return {
        "area": areas[0],
        "score": score[0] if score else None,
        "recommendation": recommend.apply_effective_fixes(recommendation, fixes)[0]
        if recommendation
        else None,
        "fixes": fixes,
    }


@app.get("/api/areas/{area_id}/before-after")
def area_before_after(area_id: int) -> dict[str, Any]:
    """Before/after monitoring around the area's fix, with the verdict."""
    try:
        return tracking.before_after(area_id)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error


@app.post("/api/reports", status_code=201)
def create_report(report: ReportIn) -> dict[str, Any]:
    """Store a citizen report, flag hotspots, append the outage and schedule the crew."""
    serial = report.meter_serial.strip() if report.meter_serial else None
    area_id = _resolve_area(serial, report.area_id, report.lat, report.lon)
    timestamp = _sim_timestamp()
    cause = _cause_estimate(area_id)
    hotspot = _is_hotspot(area_id, timestamp)

    report_id = db.execute(
        "INSERT INTO outage_reports (meter_serial, lat, lon, area_id, timestamp, note, source, "
        "status, cause_estimate, hotspot_flag) VALUES (?, ?, ?, ?, ?, ?, 'citizen', 'received', ?, ?)",
        (serial, report.lat, report.lon, area_id, timestamp, report.note, cause, int(hotspot)),
    )
    _record_outage(area_id, timestamp, cause)

    dispatch = threading.Timer(config.DISPATCH_DELAY_SEC, _assign_crew, args=(report_id,))
    dispatch.daemon = True
    dispatch.start()
    pipeline.request_refresh()
    return _report(report_id)


@app.get("/api/reports")
def list_reports(limit: int = Query(50, ge=1, le=500)) -> list[dict[str, Any]]:
    """Most recent reports first."""
    return _rows("SELECT * FROM outage_reports ORDER BY report_id DESC LIMIT ?", (limit,))


@app.get("/api/reports/{report_id}")
def get_report(report_id: int) -> dict[str, Any]:
    """One report with its live status."""
    return _report(report_id)


@app.post("/api/reports/{report_id}/status")
def set_report_status(report_id: int, body: StatusIn) -> dict[str, Any]:
    """Operator action: move a report to another status (resolution is operator-only)."""
    if body.status not in REPORT_STATUSES:
        raise HTTPException(422, f"status must be one of: {', '.join(REPORT_STATUSES)}")
    _report(report_id)
    resolved_ts = _sim_timestamp() if body.status == "resolved" else None
    db.execute(
        "UPDATE outage_reports SET status = ?, resolved_ts = ? WHERE report_id = ?",
        (body.status, resolved_ts, report_id),
    )
    return _report(report_id)


@app.get("/api/dashboard")
def dashboard() -> dict[str, Any]:
    """Ranking, recommendations, recent reports, model summary and last update."""
    fixes = _rows("SELECT * FROM fixes")
    recommendations = _rows("SELECT * FROM recommendations ORDER BY priority")
    return {
        "last_updated": pipeline.last_updated(),
        "ranking": _rows(
            "SELECT s.*, a.name, a.zone_type, a.lat, a.lon, a.customers, a.infra_type "
            "FROM impact_scores s JOIN areas a ON a.area_id = s.area_id ORDER BY s.rank"
        ),
        "recommendations": recommend.apply_effective_fixes(recommendations, fixes),
        "reports": _rows("SELECT * FROM outage_reports ORDER BY report_id DESC LIMIT 50"),
        "model": _model_summary(),
        "sim_state": _rows("SELECT * FROM sim_state WHERE id = 1")[0],
    }


@app.get("/api/model/metrics")
def model_metrics() -> dict[str, Any]:
    """Latest fit plus the recent run history."""
    return {
        "latest": _model_summary(),
        "runs": _rows(
            "SELECT run_id, trained_at, trigger, n_rows, n_events, auc, precision, recall, "
            "duration_mae_h FROM model_runs ORDER BY run_id DESC LIMIT 10"
        ),
    }


@app.post("/api/fixes", status_code=201)
def create_fix(fix: FixIn) -> dict[str, Any]:
    """Record an implemented fix on the simulated today."""
    try:
        return tracking.record_fix(fix.area_id, fix.fix_type, fix.cost_pkr)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error


@app.get("/api/fixes")
def get_fixes() -> list[dict[str, Any]]:
    """All recorded fixes."""
    return tracking.list_fixes()


@app.post("/api/simulate/weather")
def simulate_weather(body: SimulateIn) -> dict[str, Any]:
    """Set the city-wide storm override and refresh at once so the ranking changes live."""
    db.execute(
        "UPDATE sim_state SET rainfall_mm = ?, wind_kph = ?, override_active = 1 WHERE id = 1",
        (body.rainfall_mm, body.wind_kph),
    )
    result = pipeline.refresh("simulator")
    return {**result, "sim_state": _rows("SELECT * FROM sim_state WHERE id = 1")[0]}


@app.post("/api/simulate/reset")
def simulate_reset() -> dict[str, Any]:
    """Clear the storm override and refresh."""
    db.execute(
        "UPDATE sim_state SET rainfall_mm = 0, wind_kph = 0, override_active = 0 WHERE id = 1"
    )
    result = pipeline.refresh("simulator")
    return {**result, "sim_state": _rows("SELECT * FROM sim_state WHERE id = 1")[0]}


@app.get("/api/alerts")
def alerts() -> list[dict[str, Any]]:
    """Mock SMS preview for areas above the elevated-risk threshold."""
    rows = _rows(
        "SELECT s.area_id, s.rank, a.name, s.outage_prob FROM impact_scores s "
        "JOIN areas a ON a.area_id = s.area_id WHERE s.outage_prob > ? ORDER BY s.outage_prob DESC",
        (ALERT_PROBABILITY,),
    )
    return [
        {
            "area_id": row["area_id"],
            "rank": row["rank"],
            "probability": row["outage_prob"],
            "message": (
                f"{'High' if row['outage_prob'] > ALERT_PROBABILITY else 'Elevated'} "
                f"outage risk expected in {row['name']} in the next 24h "
                f"(rank {row['rank']}, {row['outage_prob'] * 100:.1f}% risk)"
            ),
        }
        for row in rows
    ]


@app.post("/api/pipeline/run")
def run_pipeline() -> dict[str, Any]:
    """Trigger one refresh (for tests)."""
    return pipeline.refresh("manual")


@app.post("/api/demo/fast-forward")
def demo_fast_forward(body: FastForwardIn) -> dict[str, Any]:
    """Demo helper: generate more synthetic days, then refresh."""
    result = tracking.fast_forward(body.days)
    pipeline.refresh("demo")
    return result


@app.get("/report", include_in_schema=False)
def report_page() -> FileResponse:
    """Citizen reporting page."""
    return FileResponse(config.STATIC_DIR / "report.html")


@app.get("/dashboard", include_in_schema=False)
def dashboard_page() -> FileResponse:
    """Operator dashboard page."""
    return FileResponse(config.STATIC_DIR / "dashboard.html")
