"""Fixes, before/after monitoring, verdicts and demo fast-forward (SPEC.md section 11)."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from . import config, datagen, db, recommend


def sim_now() -> str:
    """Current simulated date."""
    return db.query("SELECT now_date FROM sim_state WHERE id = 1")[0]["now_date"]


def fix_reduction(fix_type: str) -> float:
    """Expected outage reduction (0-1) for a fix type; unknown types get no effect."""
    if fix_type in datagen.FIX_CATALOG:
        return datagen.FIX_CATALOG[fix_type]["reduction"]
    for entry in (*recommend.FIX_CATALOG.values(), recommend.UNDERGROUND_HIGH_FIX):
        if entry["fix"] == fix_type:
            return entry["reduction_pct"] / 100
    return 0.0


def record_fix(area_id: int, fix_type: str, cost_pkr: float) -> dict[str, Any]:
    """Record a fix on the simulated today and flag the area as having one."""
    if not db.query("SELECT 1 FROM areas WHERE area_id = ?", (area_id,)):
        raise ValueError(f"Unknown area_id {area_id}")

    fix_id = db.execute(
        "INSERT INTO fixes (area_id, fix_type, cost_pkr, implemented_date, verdict, notes) "
        "VALUES (?, ?, ?, ?, NULL, 'Recorded through the API')",
        (area_id, fix_type, cost_pkr, sim_now()),
    )
    db.execute("UPDATE areas SET has_fix = 1 WHERE area_id = ?", (area_id,))
    return dict(db.query("SELECT * FROM fixes WHERE fix_id = ?", (fix_id,))[0])


def list_fixes() -> list[dict[str, Any]]:
    """All recorded fixes with their area names, newest first."""
    rows = db.query(
        "SELECT f.*, a.name AS area_name FROM fixes f JOIN areas a ON a.area_id = f.area_id "
        "ORDER BY f.implemented_date DESC, f.fix_id DESC"
    )
    return [dict(row) for row in rows]


def _window_stats(area_id: int, start: str, end: str) -> dict[str, Any]:
    """Outages, reports, rainfall, weather-adjusted rate and average impact for a window."""
    area = db.query("SELECT * FROM areas WHERE area_id = ?", (area_id,))[0]
    days = db.query(
        "SELECT date, rainfall_mm FROM weather WHERE area_id = ? AND date BETWEEN ? AND ?",
        (area_id, start, end),
    )
    outages = db.query(
        "SELECT date, duration_hours FROM outages WHERE area_id = ? AND date BETWEEN ? AND ?",
        (area_id, start, end),
    )
    reports = db.query(
        "SELECT COUNT(*) AS n FROM outage_reports WHERE area_id = ? "
        "AND substr(timestamp, 1, 10) BETWEEN ? AND ?",
        (area_id, start, end),
    )[0]["n"]

    rainfall = sum(row["rainfall_mm"] for row in days)
    hours_by_date: Counter[str] = Counter()
    for row in outages:
        hours_by_date[row["date"]] += row["duration_hours"]
    impact_per_hour = area["customers"] / area["pop_density"] * area["criticality_weight"]
    avg_impact = (
        sum(impact_per_hour * hours_by_date[day["date"]] for day in days) / len(days)
        if days
        else 0.0
    )

    return {
        "start": start,
        "end": end,
        "days": len(days),
        "outages": len(outages),
        "reports": reports,
        "rainfall_mm": round(rainfall, 1),
        "outages_per_100mm": round(len(outages) / (rainfall / 100), 3) if rainfall > 0 else None,
        "avg_impact": round(avg_impact, 4),
    }


def _weekly_series(area_id: int, start: str, end: str) -> list[dict[str, Any]]:
    """Weekly outage and report counts between two dates (chart data)."""
    weeks: list[dict[str, Any]] = []
    cursor = datetime.strptime(start, "%Y-%m-%d")
    last = datetime.strptime(end, "%Y-%m-%d")
    while cursor <= last:
        week_end = min(cursor + timedelta(days=6), last)
        week_start, week_stop = cursor.strftime("%Y-%m-%d"), week_end.strftime("%Y-%m-%d")
        outages = db.query(
            "SELECT COUNT(*) AS n FROM outages WHERE area_id = ? AND date BETWEEN ? AND ?",
            (area_id, week_start, week_stop),
        )[0]["n"]
        reports = db.query(
            "SELECT COUNT(*) AS n FROM outage_reports WHERE area_id = ? "
            "AND substr(timestamp, 1, 10) BETWEEN ? AND ?",
            (area_id, week_start, week_stop),
        )[0]["n"]
        weeks.append(
            {
                "week_start": week_start,
                "week_end": week_stop,
                "outages": outages,
                "reports": reports,
            }
        )
        cursor = week_end + timedelta(days=1)
    return weeks


def before_after(area_id: int) -> dict[str, Any]:
    """Before/after comparison around the area's latest fix, with a weather-adjusted verdict."""
    rows = db.query(
        "SELECT * FROM fixes WHERE area_id = ? ORDER BY implemented_date DESC, fix_id DESC LIMIT 1",
        (area_id,),
    )
    if not rows:
        raise ValueError(f"No fix recorded for area {area_id}")
    fix = dict(rows[0])

    fix_date = datetime.strptime(fix["implemented_date"], "%Y-%m-%d")
    window = timedelta(days=config.BEFORE_AFTER_WINDOW_DAYS)
    before = _window_stats(
        area_id,
        (fix_date - window).strftime("%Y-%m-%d"),
        (fix_date - timedelta(days=1)).strftime("%Y-%m-%d"),
    )
    after = _window_stats(
        area_id,
        fix["implemented_date"],
        (fix_date + window - timedelta(days=1)).strftime("%Y-%m-%d"),
    )

    verdict = "monitoring"
    reduction = None
    before_rate, after_rate = before["outages_per_100mm"], after["outages_per_100mm"]
    if after["days"] >= config.BEFORE_AFTER_WINDOW_DAYS:
        if before_rate and after_rate is not None:
            reduction = round((before_rate - after_rate) / before_rate * 100, 1)
            verdict = "effective" if reduction >= config.EFFECTIVE_REDUCTION_PCT else "needs_review"
        else:
            verdict = "needs_review"
    db.execute("UPDATE fixes SET verdict = ? WHERE fix_id = ?", (verdict, fix["fix_id"]))
    fix["verdict"] = verdict

    return {
        "area_id": area_id,
        "fix": fix,
        "verdict": verdict,
        "reduction_pct": reduction,
        "before": before,
        "after": after,
        "weekly": _weekly_series(area_id, before["start"], after["end"]),
    }


def fast_forward(days: int) -> dict[str, Any]:
    """Demo helper: append synthetic days honoring fix effects and advance the simulated date."""
    areas = [dict(row) for row in db.query("SELECT * FROM areas ORDER BY area_id")]
    start = datetime.strptime(sim_now(), "%Y-%m-%d") + timedelta(days=1)
    dates = [(start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]
    rng = np.random.default_rng(config.SEED + start.toordinal())

    n_areas = len(areas)
    shape = (n_areas, days)
    flood_prone = np.array([area["flood_prone"] for area in areas])
    overhead = np.array([1.0 if area["infra_type"] == "overhead" else 0.0 for area in areas])
    line_age = np.array([area["line_age_years"] for area in areas])
    customers = np.array([area["customers"] for area in areas])
    zones = np.array([area["zone_type"] for area in areas])

    # Weather rules mirror datagen._build_weather, with one heavy spell inside the window.
    city = np.zeros(days)
    light = rng.random(days) < 0.25
    city[light] = rng.uniform(0.5, 6.0, int(light.sum()))
    spell_start = int(rng.integers(0, max(days - 3, 1)))
    spell_length = min(int(rng.integers(2, 4)), days - spell_start)
    city[spell_start : spell_start + spell_length] += rng.uniform(35.0, 85.0, spell_length)

    rain = np.zeros(shape)
    for index in range(n_areas):
        row = city * rng.uniform(0.75, 1.30) * rng.uniform(0.85, 1.15, days)
        showers = rng.random(days) < 0.06
        row[showers] += rng.uniform(0.0, 12.0, int(showers.sum()))
        rain[index] = row
    rain = np.round(np.maximum(rain, 0.0), 1)

    temp = np.clip(
        30.5 + rng.uniform(-1.5, 1.5, (n_areas, 1)) + rng.uniform(-2, 2, shape) - 0.10 * rain,
        18,
        45,
    )
    humidity = np.clip(58 + 0.45 * rain + rng.normal(0, 5, shape), 35, 100)
    wind = np.clip(
        9 + rng.uniform(0, 10, shape) + np.where(rain > 50, rng.uniform(20, 45, shape), 0.0),
        0,
        120,
    )
    storm = ((rain > 50) | (wind > 55)).astype(int)
    flood = ((rain > 70) & (flood_prone[:, None] == 1)).astype(int)

    logit = (
        datagen.LOGIT_INTERCEPT
        + 0.035 * rain
        + 0.03 * np.maximum(wind - 30, 0)
        + 0.9 * ((flood_prone[:, None] == 1) & (rain > 40))
        + 0.7 * overhead[:, None]
        + 0.04 * line_age[:, None]
        + 0.5 * storm
        + rng.normal(0, 0.75, shape)
    )
    prob = 1.0 / (1.0 + np.exp(-logit))

    latest_fixes = {
        row["area_id"]: row["fix_type"]
        for row in db.query("SELECT area_id, fix_type FROM fixes ORDER BY implemented_date, fix_id")
    }
    for row, area in enumerate(areas):
        fix_type = latest_fixes.get(area["area_id"])
        if fix_type:
            prob[row] *= 1.0 - fix_reduction(fix_type)

    draw = rng.random(shape) < prob
    duration = np.clip(
        (0.8 + 0.02 * rain + 0.8 * overhead[:, None] + 0.04 * line_age[:, None])
        * rng.lognormal(0, 0.5, shape),
        0.5,
        24.0,
    )

    industrial = np.isin(zones, ["commercial", "industrial"]).astype(float)
    jitter = rng.uniform(0, 3, shape)
    cause_index = np.argmax(
        np.stack(
            [
                0.06 * rain + 2.0 * flood + jitter,
                0.05 * np.maximum(wind - 25, 0) + 1.5 * (wind > 55) + jitter,
                15.0 * industrial[:, None] + customers[:, None] / 1200 + jitter,
                0.9 * line_age[:, None] + 0.6 * overhead[:, None] + jitter,
            ],
            axis=0,
        ),
        axis=0,
    )

    baseline = np.array([datagen.BASELINE_RADIANCE[area["zone_type"]] for area in areas])[:, None]
    baseline = baseline * rng.uniform(0.9, 1.1, shape)
    drop = np.where(
        draw,
        np.clip(30 + 2 * duration + rng.uniform(-4, 4, shape), 30, 80),
        rng.uniform(0, 8, shape),
    )
    current = baseline * (1 - drop / 100)

    last_day = datetime.strptime(dates[-1], "%Y-%m-%d")
    outages: list[dict[str, Any]] = []
    reports: list[dict[str, Any]] = []
    for row, day in np.argwhere(draw):
        row, day = int(row), int(day)
        area = areas[row]
        hours = float(duration[row, day])
        start_ts = datetime.strptime(dates[day], "%Y-%m-%d") + timedelta(
            hours=int(rng.integers(0, 24)), minutes=int(rng.integers(0, 60))
        )
        outages.append(
            {
                "area_id": area["area_id"],
                "date": dates[day],
                "start_ts": start_ts.strftime("%Y-%m-%d %H:%M:%S"),
                "duration_hours": round(hours, 2),
                "cause": datagen.CAUSES[int(cause_index[row, day])],
                "customers_affected": int(round(area["customers"] * float(rng.uniform(0.35, 1.0)))),
            }
        )

        age_days = (last_day - datetime.strptime(dates[day], "%Y-%m-%d")).days
        for _ in range(1 + int(rng.poisson(area["customers"] / 1500))):
            timestamp = start_ts + timedelta(hours=float(rng.uniform(0, min(4.0, hours))))
            if age_days >= 3:
                status = "resolved"
                resolved_ts = (
                    timestamp + timedelta(hours=hours + float(rng.uniform(0, 6)))
                ).strftime("%Y-%m-%d %H:%M:%S")
            elif age_days >= 1:
                status, resolved_ts = "crew_assigned", None
            else:
                status, resolved_ts = "received", None
            reports.append(
                {
                    "meter_serial": f"MTR-{area['area_id']}-"
                    f"{int(rng.integers(1, config.METERS_PER_AREA + 1)):03d}",
                    "lat": round(area["lat"] + float(rng.uniform(-0.002, 0.002)), 5),
                    "lon": round(area["lon"] + float(rng.uniform(-0.002, 0.002)), 5),
                    "area_id": area["area_id"],
                    "timestamp": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                    "note": datagen.NOTE_TEMPLATES[
                        int(rng.integers(0, len(datagen.NOTE_TEMPLATES)))
                    ],
                    "status": status,
                    "cause_estimate": outages[-1]["cause"],
                    "eta_hours": round(1 + 0.5 * hours, 1) if status != "received" else None,
                    "resolved_ts": resolved_ts,
                    "date": dates[day],
                }
            )

    clusters = Counter((report["area_id"], report["date"]) for report in reports)

    with db.get_conn() as conn:
        conn.executemany(
            "INSERT INTO weather (date, area_id, temp_c, rainfall_mm, wind_kph, humidity, "
            "storm_flag, flood_flag) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    date,
                    area["area_id"],
                    round(float(temp[row, day]), 1),
                    float(rain[row, day]),
                    round(float(wind[row, day]), 1),
                    round(float(humidity[row, day]), 1),
                    int(storm[row, day]),
                    int(flood[row, day]),
                )
                for row, area in enumerate(areas)
                for day, date in enumerate(dates)
            ],
        )
        conn.executemany(
            "INSERT INTO satellite (date, area_id, baseline_radiance, current_radiance, drop_pct, "
            "outage_flag) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    date,
                    area["area_id"],
                    round(float(baseline[row, day]), 2),
                    round(float(current[row, day]), 2),
                    round(float(drop[row, day]), 2),
                    int(drop[row, day] > 25),
                )
                for row, area in enumerate(areas)
                for day, date in enumerate(dates)
            ],
        )
        conn.executemany(
            "INSERT INTO outages (area_id, date, start_ts, duration_hours, cause, "
            "customers_affected, source) VALUES (?, ?, ?, ?, ?, ?, 'synthetic')",
            [
                (
                    outage["area_id"],
                    outage["date"],
                    outage["start_ts"],
                    outage["duration_hours"],
                    outage["cause"],
                    outage["customers_affected"],
                )
                for outage in outages
            ],
        )
        conn.executemany(
            "INSERT INTO outage_reports (meter_serial, lat, lon, area_id, timestamp, note, source, "
            "status, cause_estimate, eta_hours, hotspot_flag, resolved_ts) "
            "VALUES (?, ?, ?, ?, ?, ?, 'synthetic', ?, ?, ?, ?, ?)",
            [
                (
                    report["meter_serial"],
                    report["lat"],
                    report["lon"],
                    report["area_id"],
                    report["timestamp"],
                    report["note"],
                    report["status"],
                    report["cause_estimate"],
                    report["eta_hours"],
                    int(clusters[(report["area_id"], report["date"])] >= config.CLUSTER_MIN_REPORTS),
                    report["resolved_ts"],
                )
                for report in reports
            ],
        )
        conn.execute("UPDATE sim_state SET now_date = ? WHERE id = 1", (dates[-1],))

    return {
        "demo": True,
        "days": days,
        "from": dates[0],
        "to": dates[-1],
        "now_date": dates[-1],
        "outages": len(outages),
        "reports": len(reports),
    }
