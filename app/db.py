"""SQLite connection helper, schema creation and query helpers (SPEC.md section 5)."""

import sqlite3
from typing import Any, Iterable

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS areas (
    area_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    feeder_id TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    zone_type TEXT NOT NULL,
    pop_density REAL NOT NULL,
    customers INTEGER NOT NULL,
    criticality_weight REAL NOT NULL,
    infra_type TEXT NOT NULL,
    line_age_years REAL NOT NULL,
    flood_prone INTEGER NOT NULL,
    has_fix INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS meters (
    meter_serial TEXT PRIMARY KEY,
    area_id INTEGER NOT NULL,
    feeder_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS weather (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    area_id INTEGER NOT NULL,
    temp_c REAL NOT NULL,
    rainfall_mm REAL NOT NULL,
    wind_kph REAL NOT NULL,
    humidity REAL NOT NULL,
    storm_flag INTEGER NOT NULL,
    flood_flag INTEGER NOT NULL,
    UNIQUE (date, area_id)
);

CREATE TABLE IF NOT EXISTS satellite (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    area_id INTEGER NOT NULL,
    baseline_radiance REAL NOT NULL,
    current_radiance REAL NOT NULL,
    drop_pct REAL NOT NULL,
    outage_flag INTEGER NOT NULL,
    UNIQUE (date, area_id)
);

CREATE TABLE IF NOT EXISTS outages (
    outage_id INTEGER PRIMARY KEY AUTOINCREMENT,
    area_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    start_ts TEXT,
    duration_hours REAL NOT NULL,
    cause TEXT,
    customers_affected INTEGER NOT NULL,
    source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS outage_reports (
    report_id INTEGER PRIMARY KEY AUTOINCREMENT,
    meter_serial TEXT,
    lat REAL,
    lon REAL,
    area_id INTEGER NOT NULL,
    timestamp TEXT NOT NULL,
    note TEXT,
    source TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'received',
    cause_estimate TEXT,
    eta_hours REAL,
    hotspot_flag INTEGER NOT NULL DEFAULT 0,
    resolved_ts TEXT
);

CREATE TABLE IF NOT EXISTS impact_scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    computed_at TEXT NOT NULL,
    area_id INTEGER NOT NULL,
    outage_prob REAL NOT NULL,
    expected_duration_h REAL NOT NULL,
    expected_outage_hours REAL NOT NULL,
    customers_affected INTEGER NOT NULL,
    criticality_weight REAL NOT NULL,
    impact_raw REAL NOT NULL,
    impact_norm REAL NOT NULL,
    tier TEXT NOT NULL,
    rank INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS recommendations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    computed_at TEXT NOT NULL,
    area_id INTEGER NOT NULL,
    cause TEXT NOT NULL,
    tier TEXT NOT NULL,
    suggested_fix TEXT NOT NULL,
    cost_pkr REAL NOT NULL,
    expected_reduction_pct REAL NOT NULL,
    benefit_cost REAL NOT NULL,
    priority INTEGER NOT NULL,
    est_resolution_hours REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS fixes (
    fix_id INTEGER PRIMARY KEY AUTOINCREMENT,
    area_id INTEGER NOT NULL,
    fix_type TEXT NOT NULL,
    cost_pkr REAL NOT NULL,
    implemented_date TEXT NOT NULL,
    verdict TEXT,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS model_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    trained_at TEXT NOT NULL,
    trigger TEXT NOT NULL,
    n_rows INTEGER NOT NULL,
    n_events INTEGER NOT NULL,
    auc REAL,
    precision REAL,
    recall REAL,
    duration_mae_h REAL,
    feature_importances TEXT
);

CREATE TABLE IF NOT EXISTS sim_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    rainfall_mm REAL NOT NULL DEFAULT 0,
    wind_kph REAL NOT NULL DEFAULT 0,
    override_active INTEGER NOT NULL DEFAULT 0,
    now_date TEXT
);
"""


def get_conn() -> sqlite3.Connection:
    """Open a connection to the project database with row access by name."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def query(sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
    """Run a SELECT and return all rows."""
    with get_conn() as conn:
        return conn.execute(sql, tuple(params)).fetchall()


def execute(sql: str, params: Iterable[Any] = ()) -> int:
    """Run a single write statement and return the last inserted row id."""
    with get_conn() as conn:
        cur = conn.execute(sql, tuple(params))
        return cur.lastrowid


def init_db() -> None:
    """Create every table from SPEC.md section 5 if it does not exist."""
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT OR IGNORE INTO sim_state (id, rainfall_mm, wind_kph, override_active) "
            "VALUES (1, 0, 0, 0)"
        )
