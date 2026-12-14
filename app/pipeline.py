"""Refresh orchestration and background loop (SPEC.md section 9)."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from . import config, db, model, recommend, scoring

_LOCK = threading.Lock()
_TIMER_LOCK = threading.Lock()
_DEBOUNCE_TIMER: threading.Timer | None = None
_LOOP_THREAD: threading.Thread | None = None


def _areas() -> pd.DataFrame:
    return pd.DataFrame([dict(row) for row in db.query("SELECT * FROM areas")])


def _python_rows(frame: pd.DataFrame) -> list[tuple[Any, ...]]:
    """DataFrame rows as plain Python values (sqlite3 cannot bind numpy scalars)."""
    return [
        tuple(value.item() if hasattr(value, "item") else value for value in row)
        for row in frame.itertuples(index=False, name=None)
    ]


def _refit_due() -> bool:
    """True when new events arrived, the interval elapsed, or no normalization reference exists."""
    if scoring.load_reference() is None:
        return True

    events = int(db.query("SELECT COUNT(*) AS n FROM outages")[0]["n"])
    last = db.query("SELECT trained_at, n_events FROM model_runs ORDER BY run_id DESC LIMIT 1")
    if not last:
        return True

    new_events = events - int(last[0]["n_events"])
    age = datetime.now() - datetime.fromisoformat(last[0]["trained_at"])
    return new_events >= config.REFIT_MIN_NEW_EVENTS or age >= timedelta(
        minutes=config.REFIT_INTERVAL_MIN
    )


def _reference_max(areas: pd.DataFrame) -> float:
    """Largest impact_raw across all areas under the reference severe storm."""
    storm = model.predict_current(config.IMPACT_REF_STORM)
    return float(scoring.compute_raw(storm, areas)["impact_raw"].max())


def _write_snapshot(scores: pd.DataFrame, recs: pd.DataFrame, computed_at: str) -> None:
    """Replace the latest impact_scores and recommendations snapshot."""
    with db.get_conn() as conn:
        conn.execute("DELETE FROM impact_scores")
        conn.execute("DELETE FROM recommendations")
        conn.executemany(
            "INSERT INTO impact_scores (computed_at, area_id, outage_prob, expected_duration_h, "
            "expected_outage_hours, customers_affected, criticality_weight, impact_raw, "
            "impact_norm, tier, rank) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(computed_at, *row) for row in _python_rows(scores[scoring.IMPACT_COLUMNS])],
        )
        conn.executemany(
            "INSERT INTO recommendations (computed_at, area_id, cause, tier, suggested_fix, "
            "cost_pkr, expected_reduction_pct, benefit_cost, priority, est_resolution_hours) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(computed_at, *row) for row in _python_rows(recs[recommend.RECOMMENDATION_COLUMNS])],
        )


def refresh(trigger: str) -> dict[str, Any]:
    """Recompute predictions, impact scores and recommendations, refitting the model when due."""
    with _LOCK:
        areas = _areas()
        refit = _refit_due()
        if refit:
            model.train(trigger)
            scoring.save_reference(_reference_max(areas))

        ref_max = scoring.load_reference()
        predictions = model.predict_current()
        scores = scoring.compute_impact(predictions, areas, ref_max)
        conditions = model.current_features().merge(
            areas[["area_id", "zone_type", "customers"]], on="area_id", how="left"
        )
        recs = recommend.build_recommendations(scores, conditions)
        computed_at = datetime.now().isoformat(timespec="seconds")
        _write_snapshot(scores, recs, computed_at)
        return {
            "trigger": trigger,
            "refit": refit,
            "computed_at": computed_at,
            "areas": len(scores),
        }


def last_updated() -> str | None:
    """Timestamp of the latest snapshot, or None before the first refresh."""
    rows = db.query("SELECT MAX(computed_at) AS t FROM impact_scores")
    return rows[0]["t"] if rows and rows[0]["t"] else None


def _loop() -> None:
    while True:
        refresh("periodic")
        time.sleep(config.PIPELINE_INTERVAL_SEC)


def start_background_loop() -> None:
    """Start the periodic refresh loop in a daemon thread (called from FastAPI startup)."""
    global _LOOP_THREAD
    if _LOOP_THREAD is not None and _LOOP_THREAD.is_alive():
        return
    _LOOP_THREAD = threading.Thread(target=_loop, name="pipeline-loop", daemon=True)
    _LOOP_THREAD.start()


def request_refresh() -> None:
    """Schedule a debounced refresh shortly after a new report or fix."""
    global _DEBOUNCE_TIMER
    with _TIMER_LOCK:
        if _DEBOUNCE_TIMER is not None:
            _DEBOUNCE_TIMER.cancel()
        _DEBOUNCE_TIMER = threading.Timer(config.PIPELINE_DEBOUNCE_SEC, refresh, args=("event",))
        _DEBOUNCE_TIMER.daemon = True
        _DEBOUNCE_TIMER.start()
