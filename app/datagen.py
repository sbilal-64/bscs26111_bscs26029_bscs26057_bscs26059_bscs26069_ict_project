"""Synthetic data generator (SPEC.md section 6).

Run ``python -m app.datagen`` to drop and recreate the database with seeded,
deterministic data for the tables this phase owns (areas, meters, weather,
satellite, outages, outage_reports, fixes, sim_state).

All data is fictional: WAPDA does not release real outage data.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from . import config, db

AREA_NAMES = [
    "Green Town", "Model Town", "Shadman Colony", "Gulberg", "Johar Town",
    "Iqbal Town", "Cantt Area", "Samanabad", "Township", "Faisal Town",
    "Garden Town", "Muslim Town", "Nishtar Colony", "Kot Lakhpat", "Wapda Town",
    "PIA Society", "Valencia", "Cavalry Ground", "DHA Phase 1", "DHA Phase 2",
    "Bahria Town", "Askari", "Hayatabad", "Satellite Town", "Ravi Road",
    "Shahdara", "Mughalpura", "Harbanspura", "Sabzazar", "Allama Iqbal Colony",
    "Nawan Kot", "Sanda", "Islampura", "Krishan Nagar", "Bund Road", "Rampura",
]

# ~60% residential, 20% commercial, 12% industrial, 8% hospital zones.
ZONE_QUOTAS = (
    ("residential", 22),
    ("commercial", 7),
    ("industrial", 4),
    ("hospital_zone", 3),
)

BASELINE_RADIANCE = {
    "residential": 18.0,
    "commercial": 32.0,
    "industrial": 28.0,
    "hospital_zone": 24.0,
}

CAUSES = ("flooding", "wind damage", "transformer overload", "aging infrastructure")

NOTE_TEMPLATES = (
    "No power since evening",
    "Transformer is sparking",
    "Whole street is dark",
    "Power went out after heavy rain",
    "Lights flickering then complete outage",
    None,
)

FIX_CATALOG = {
    "transformer_waterproofing": {"reduction": 0.45, "cost_pkr": 2_500_000},
    "underground_cabling": {"reduction": 0.80, "cost_pkr": 18_000_000},
}

FIX_DAY_INDEX = 50
TABLES = (
    "areas",
    "meters",
    "weather",
    "satellite",
    "outages",
    "outage_reports",
    "fixes",
    "sim_state",
)

# SPEC section 6 logistic intercept, tuned to keep the outage rate inside 8-12%.
LOGIT_INTERCEPT = -4.85


def _dates() -> list[str]:
    start = datetime.strptime(config.DATA_START, "%Y-%m-%d")
    return [(start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(config.N_DAYS)]


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


def _build_areas(rng: np.random.Generator) -> list[dict[str, Any]]:
    """Create the 36 fictional areas with mixed zones and infrastructure."""
    zones = [zone for zone, count in ZONE_QUOTAS for _ in range(count)]
    zones = [zones[i] for i in rng.permutation(len(zones))]
    lat_min, lon_min, lat_max, lon_max = config.CITY_BBOX

    areas: list[dict[str, Any]] = []
    for index in range(config.N_AREAS):
        area_id = index + 1
        zone = zones[index]
        areas.append(
            {
                "area_id": area_id,
                "name": AREA_NAMES[index],
                "feeder_id": f"FDR-{area_id:02d}",
                "lat": round(float(rng.uniform(lat_min, lat_max)), 5),
                "lon": round(float(rng.uniform(lon_min, lon_max)), 5),
                "zone_type": zone,
                "pop_density": round(float(rng.uniform(3000, 25000)), 1),
                "customers": int(rng.integers(800, 6001)),
                "criticality_weight": config.CRITICALITY[zone],
                "infra_type": "overhead" if rng.random() < 0.6 else "underground",
                "line_age_years": round(float(rng.uniform(3, 40)), 1),
                "flood_prone": int(rng.random() < 0.3),
                "has_fix": 0,
            }
        )
    return areas


def _plan_fixes(areas: list[dict[str, Any]], weather: dict[str, np.ndarray]) -> list[dict[str, Any]]:
    """Pick the two overhead areas with the highest pre-fix risk for the seeded fixes."""
    rain = weather["rain"][:, :FIX_DAY_INDEX]
    wind = weather["wind"][:, :FIX_DAY_INDEX]
    storm = weather["storm"][:, :FIX_DAY_INDEX]

    risk: list[tuple[float, int]] = []
    for index, area in enumerate(areas):
        if area["infra_type"] != "overhead":
            continue
        logit = (
            LOGIT_INTERCEPT
            + 0.035 * rain[index]
            + 0.03 * np.maximum(wind[index] - 30, 0)
            + 0.9 * ((area["flood_prone"] == 1) & (rain[index] > 40))
            + 0.7
            + 0.04 * area["line_age_years"]
            + 0.5 * storm[index]
        )
        risk.append((float(_sigmoid(logit).sum()), area["area_id"]))

    risk.sort(key=lambda item: (-item[0], item[1]))
    area_by_id = {a["area_id"]: a for a in areas}
    planned = []
    for slot, (_, area_id) in enumerate(risk[:2]):
        fix_type = "transformer_waterproofing" if slot == 0 else "underground_cabling"
        planned.append(
            {
                "area_id": area_id,
                "area_name": area_by_id[area_id]["name"],
                "fix_type": fix_type,
                **FIX_CATALOG[fix_type],
            }
        )
    return planned


def _build_weather(rng: np.random.Generator, areas: list[dict[str, Any]]) -> dict[str, np.ndarray]:
    """Build 90 days of rainy-season weather per area around a city-wide rain pattern."""
    n_days = config.N_DAYS
    n_areas = len(areas)
    shape = (n_areas, n_days)

    city = np.zeros(n_days)
    light = rng.random(n_days) < 0.25
    city[light] = rng.uniform(0.5, 6.0, int(light.sum()))

    # Spread the spells over the whole season so the last weeks stay representative.
    n_spells = int(rng.integers(3, 5))
    spacing = (n_days - 15) / max(n_spells - 1, 1)
    for spell in range(n_spells):
        start = int(5 + spell * spacing + rng.integers(0, 6))
        length = int(rng.integers(2, 5))
        if start + length > n_days:
            break
        city[start : start + length] += rng.uniform(35.0, 85.0, length)

    rain = np.zeros(shape)
    for index in range(n_areas):
        row = city * rng.uniform(0.75, 1.30) * rng.uniform(0.85, 1.15, n_days)
        showers = rng.random(n_days) < 0.06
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

    flood_prone = np.array([a["flood_prone"] for a in areas])
    return {
        "rain": rain,
        "temp": np.round(temp, 1),
        "wind": np.round(wind, 1),
        "humidity": np.round(humidity, 1),
        "storm": ((rain > 50) | (wind > 55)).astype(int),
        "flood": ((rain > 70) & (flood_prone[:, None] == 1)).astype(int),
    }


def _build_outages(
    rng: np.random.Generator,
    areas: list[dict[str, Any]],
    weather: dict[str, np.ndarray],
    dates: list[str],
    planned_fixes: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], np.ndarray, np.ndarray]:
    """Draw area-day outages from the SPEC section 6 logistic model."""
    n_areas = len(areas)
    shape = (n_areas, len(dates))
    rain, wind, storm, flood = weather["rain"], weather["wind"], weather["storm"], weather["flood"]

    overhead = np.array([1.0 if a["infra_type"] == "overhead" else 0.0 for a in areas])
    line_age = np.array([a["line_age_years"] for a in areas])
    flood_prone = np.array([a["flood_prone"] for a in areas])
    customers = np.array([a["customers"] for a in areas])
    zones = np.array([a["zone_type"] for a in areas])

    flood_rain = ((flood_prone[:, None] == 1) & (rain > 40)).astype(float)
    logit = (
        LOGIT_INTERCEPT
        + 0.035 * rain
        + 0.03 * np.maximum(wind - 30, 0)
        + 0.9 * flood_rain
        + 0.7 * overhead[:, None]
        + 0.04 * line_age[:, None]
        + 0.5 * storm
    )
    logit = logit + rng.normal(0, 0.75, shape)
    prob = _sigmoid(logit)

    area_row = {a["area_id"]: i for i, a in enumerate(areas)}
    for fix in planned_fixes:
        row = area_row[fix["area_id"]]
        prob[row, FIX_DAY_INDEX:] *= 1.0 - fix["reduction"]

    draw = rng.random(shape) < prob
    duration = np.clip(
        (0.8 + 0.02 * rain + 0.8 * overhead[:, None] + 0.04 * line_age[:, None])
        * rng.lognormal(0, 0.5, shape),
        0.5,
        24.0,
    )

    industrial = np.isin(zones, ["commercial", "industrial"]).astype(float)
    flood_score = 0.06 * rain + 2.0 * flood
    wind_score = 0.05 * np.maximum(wind - 25, 0) + 1.5 * (wind > 55)
    transformer_score = 15.0 * industrial[:, None] + customers[:, None] / 1200
    age_score = 0.9 * line_age[:, None] + 0.6 * overhead[:, None]
    jitter = rng.uniform(0, 3, shape)
    cause_scores = np.stack(
        [
            flood_score + jitter,
            wind_score + jitter,
            transformer_score + jitter,
            age_score + jitter,
        ],
        axis=0,
    )
    cause_index = np.argmax(cause_scores, axis=0)

    # Reproducible per-outage randomness kept separate from the area-day draws.
    event_rng = np.random.default_rng(config.SEED + 1)
    base_date = datetime.strptime(config.DATA_START, "%Y-%m-%d")
    outages: list[dict[str, Any]] = []
    for row, day in np.argwhere(draw):
        row, day = int(row), int(day)
        start = base_date + timedelta(
            days=day, hours=int(event_rng.integers(0, 24)), minutes=int(event_rng.integers(0, 60))
        )
        outages.append(
            {
                "area_id": areas[row]["area_id"],
                "date": dates[day],
                "start_ts": start.strftime("%Y-%m-%d %H:%M:%S"),
                "duration_hours": round(float(duration[row, day]), 2),
                "cause": CAUSES[int(cause_index[row, day])],
                "customers_affected": int(round(float(customers[row]) * event_rng.uniform(0.35, 1.0))),
                "source": "synthetic",
                "_row": row,
                "_day": day,
            }
        )
    return outages, duration, cause_index


def _build_satellite(
    rng: np.random.Generator,
    areas: list[dict[str, Any]],
    duration: np.ndarray,
    draw: np.ndarray,
    dates: list[str],
) -> list[tuple[Any, ...]]:
    """Simulate the night-light signal: big drops on outage days, noise otherwise."""
    shape = duration.shape
    baseline = np.array([BASELINE_RADIANCE[a["zone_type"]] for a in areas])[:, None]
    baseline = baseline * rng.uniform(0.9, 1.1, shape)

    outage_drop = np.clip(30 + 2 * duration + rng.uniform(-4, 4, shape), 30, 80)
    drop = np.where(draw, outage_drop, rng.uniform(0, 8, shape))
    current = baseline * (1 - drop / 100)

    rows: list[tuple[Any, ...]] = []
    for row in range(len(areas)):
        for day in range(len(dates)):
            rows.append(
                (
                    dates[day],
                    areas[row]["area_id"],
                    round(float(baseline[row, day]), 2),
                    round(float(current[row, day]), 2),
                    round(float(drop[row, day]), 2),
                    int(drop[row, day] > 25),
                )
            )
    return rows


def _build_reports(
    rng: np.random.Generator,
    areas: list[dict[str, Any]],
    outages: list[dict[str, Any]],
    dates: list[str],
) -> list[dict[str, Any]]:
    """Generate 1+Poisson(customers/1500) reports per outage with real meter serials."""
    area_by_id = {a["area_id"]: a for a in areas}
    last_day = datetime.strptime(dates[-1], "%Y-%m-%d")
    reports: list[dict[str, Any]] = []

    for outage in outages:
        area = area_by_id[outage["area_id"]]
        count = 1 + int(rng.poisson(area["customers"] / 1500))
        start = datetime.strptime(outage["start_ts"], "%Y-%m-%d %H:%M:%S")
        age_days = (last_day - datetime.strptime(outage["date"], "%Y-%m-%d")).days
        eta = round(1 + 0.5 * outage["duration_hours"], 1)

        for _ in range(count):
            timestamp = start + timedelta(
                hours=float(rng.uniform(0, min(4.0, outage["duration_hours"])))
            )
            if age_days >= 3:
                status = "resolved"
                resolved = timestamp + timedelta(
                    hours=outage["duration_hours"] + float(rng.uniform(0, 6))
                )
                resolved_ts = resolved.strftime("%Y-%m-%d %H:%M:%S")
            elif age_days >= 1:
                status = "crew_assigned"
                resolved_ts = None
            else:
                status = "received"
                resolved_ts = None

            reports.append(
                {
                    "meter_serial": (
                        f"MTR-{area['area_id']}-"
                        f"{int(rng.integers(1, config.METERS_PER_AREA + 1)):03d}"
                    ),
                    "lat": round(area["lat"] + float(rng.uniform(-0.002, 0.002)), 5),
                    "lon": round(area["lon"] + float(rng.uniform(-0.002, 0.002)), 5),
                    "area_id": area["area_id"],
                    "timestamp": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                    "note": NOTE_TEMPLATES[int(rng.integers(0, len(NOTE_TEMPLATES)))],
                    "source": "synthetic",
                    "status": status,
                    "cause_estimate": outage["cause"],
                    "eta_hours": eta if status != "received" else None,
                    "resolved_ts": resolved_ts,
                    "date": outage["date"],
                }
            )

    clusters = Counter((r["area_id"], r["date"]) for r in reports)
    for report in reports:
        report["hotspot_flag"] = int(
            clusters[(report["area_id"], report["date"])] >= config.CLUSTER_MIN_REPORTS
        )
    return reports


def generate() -> dict[str, Any]:
    """Drop and recreate the database, fill the Phase 1 tables, return summary stats."""
    rng = np.random.default_rng(config.SEED)
    config.DB_PATH.unlink(missing_ok=True)
    db.init_db()

    dates = _dates()
    areas = _build_areas(rng)
    weather = _build_weather(rng, areas)
    planned_fixes = _plan_fixes(areas, weather)
    outages, duration, _ = _build_outages(rng, areas, weather, dates, planned_fixes)
    draw = np.zeros(duration.shape, dtype=bool)
    for outage in outages:
        draw[outage["_row"], outage["_day"]] = True
    satellite = _build_satellite(rng, areas, duration, draw, dates)
    reports = _build_reports(rng, areas, outages, dates)

    fixed_ids = {fix["area_id"] for fix in planned_fixes}
    with db.get_conn() as conn:
        conn.executemany(
            "INSERT INTO areas (area_id, name, feeder_id, lat, lon, zone_type, pop_density, "
            "customers, criticality_weight, infra_type, line_age_years, flood_prone, has_fix) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    a["area_id"], a["name"], a["feeder_id"], a["lat"], a["lon"],
                    a["zone_type"], a["pop_density"], a["customers"], a["criticality_weight"],
                    a["infra_type"], a["line_age_years"], a["flood_prone"],
                    int(a["area_id"] in fixed_ids),
                )
                for a in areas
            ],
        )
        conn.executemany(
            "INSERT INTO meters (meter_serial, area_id, feeder_id) VALUES (?, ?, ?)",
            [
                (f"MTR-{a['area_id']}-{n:03d}", a["area_id"], a["feeder_id"])
                for a in areas
                for n in range(1, config.METERS_PER_AREA + 1)
            ],
        )
        conn.executemany(
            "INSERT INTO weather (date, area_id, temp_c, rainfall_mm, wind_kph, humidity, "
            "storm_flag, flood_flag) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    date, area["area_id"],
                    float(weather["temp"][row, day]), float(weather["rain"][row, day]),
                    float(weather["wind"][row, day]), float(weather["humidity"][row, day]),
                    int(weather["storm"][row, day]), int(weather["flood"][row, day]),
                )
                for row, area in enumerate(areas)
                for day, date in enumerate(dates)
            ],
        )
        conn.executemany(
            "INSERT INTO satellite (date, area_id, baseline_radiance, current_radiance, "
            "drop_pct, outage_flag) VALUES (?, ?, ?, ?, ?, ?)",
            satellite,
        )
        conn.executemany(
            "INSERT INTO outages (area_id, date, start_ts, duration_hours, cause, "
            "customers_affected, source) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    o["area_id"], o["date"], o["start_ts"], o["duration_hours"], o["cause"],
                    o["customers_affected"], o["source"],
                )
                for o in outages
            ],
        )
        conn.executemany(
            "INSERT INTO outage_reports (meter_serial, lat, lon, area_id, timestamp, note, "
            "source, status, cause_estimate, eta_hours, hotspot_flag, resolved_ts) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    r["meter_serial"], r["lat"], r["lon"], r["area_id"], r["timestamp"],
                    r["note"], r["source"], r["status"], r["cause_estimate"],
                    r["eta_hours"], r["hotspot_flag"], r["resolved_ts"],
                )
                for r in reports
            ],
        )
        conn.executemany(
            "INSERT INTO fixes (area_id, fix_type, cost_pkr, implemented_date, verdict, notes) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    fix["area_id"], fix["fix_type"], fix["cost_pkr"], dates[FIX_DAY_INDEX],
                    None, "Seeded historical fix for the before/after demo",
                )
                for fix in planned_fixes
            ],
        )
        conn.execute(
            "UPDATE sim_state SET rainfall_mm = 0, wind_kph = 0, override_active = 0, "
            "now_date = ?",
            (dates[-1],),
        )

    counts = {table: db.query(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"] for table in TABLES}
    fixed_checks = []
    for fix in planned_fixes:
        before = db.query(
            "SELECT COUNT(*) AS n FROM outages WHERE area_id = ? AND date < ?",
            (fix["area_id"], dates[FIX_DAY_INDEX]),
        )[0]["n"]
        after = db.query(
            "SELECT COUNT(*) AS n FROM outages WHERE area_id = ? AND date >= ?",
            (fix["area_id"], dates[FIX_DAY_INDEX]),
        )[0]["n"]
        fixed_checks.append(
            {
                "area_id": fix["area_id"],
                "area_name": fix["area_name"],
                "fix_type": fix["fix_type"],
                "before_rate": before / FIX_DAY_INDEX,
                "after_rate": after / (config.N_DAYS - FIX_DAY_INDEX),
            }
        )

    bad_reports = db.query(
        "SELECT COUNT(*) AS n FROM outage_reports r "
        "LEFT JOIN meters m ON m.meter_serial = r.meter_serial WHERE m.meter_serial IS NULL"
    )[0]["n"]

    return {
        "counts": counts,
        "outage_rate": counts["outages"] / (config.N_AREAS * config.N_DAYS),
        "fixed": fixed_checks,
        "bad_reports": bad_reports,
        "dates": (dates[0], dates[-1]),
    }


def print_summary(stats: dict[str, Any]) -> None:
    """Print the SPEC section 6 summary plus the acceptance checks."""
    print("\n=== Synthetic data summary ===")
    print(f"Date range: {stats['dates'][0]} .. {stats['dates'][1]}")
    for table, count in stats["counts"].items():
        print(f"  {table:<16} {count:>6} rows")
    print(
        f"\nOverall outage rate: {stats['outage_rate'] * 100:.1f}% of area-days "
        f"({stats['counts']['outages']} outages / {config.N_AREAS * config.N_DAYS})"
    )
    print("\nFixed-area check (outages per area-day, before vs after day 50):")
    for fix in stats["fixed"]:
        print(
            f"  {fix['area_id']:>2} {fix['area_name']:<18} {fix['fix_type']:<24} "
            f"before {fix['before_rate'] * 100:.1f}%  after {fix['after_rate'] * 100:.1f}%"
        )
    print(f"\nReports with unknown meter serial: {stats['bad_reports']}")


def main() -> None:
    print_summary(generate())


if __name__ == "__main__":
    main()
