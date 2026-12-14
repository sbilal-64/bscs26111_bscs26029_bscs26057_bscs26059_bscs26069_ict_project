"""Risk models: features, training, prediction and metrics (SPEC.md section 7).

Two models are trained on area-day rows:
- probability: GradientBoostingClassifier -> P(outage in the area on day D)
- duration: GradientBoostingRegressor -> expected outage duration in hours

No label leakage: only day-D forecast weather, previous-day satellite and report
signals, past outages and static area attributes are used as features.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingClassifier, GradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, precision_score, recall_score, roc_auc_score

from . import config, db

FEATURES = [
    "rainfall_mm",
    "wind_kph",
    "humidity",
    "temp_c",
    "storm_flag",
    "flood_flag",
    "drop_pct_lag1",
    "reports_lag1",
    "outages_past_30d",
    "infra_overhead",
    "line_age_years",
    "flood_prone",
    "pop_density",
    "criticality_weight",
]

TEST_DAYS = 20
PAST_OUTAGE_WINDOW_DAYS = 30


def _frame(sql: str, params: tuple = ()) -> pd.DataFrame:
    return pd.DataFrame([dict(row) for row in db.query(sql, params)])


def _sim_now() -> str:
    """Simulated 'today': sim_state.now_date, else the latest weather date."""
    row = db.query("SELECT now_date FROM sim_state WHERE id = 1")
    if row and row[0]["now_date"]:
        return str(row[0]["now_date"])
    return str(db.query("SELECT MAX(date) AS d FROM weather")[0]["d"])


def build_features() -> pd.DataFrame:
    """Area-day training frame with leakage-free lag features and labels."""
    grid = _frame(
        "SELECT w.date, w.area_id, w.temp_c, w.rainfall_mm, w.wind_kph, w.humidity, "
        "w.storm_flag, w.flood_flag, a.infra_type, a.line_age_years, a.flood_prone, "
        "a.pop_density, a.criticality_weight "
        "FROM weather w JOIN areas a ON a.area_id = w.area_id"
    )
    grid["date"] = pd.to_datetime(grid["date"])
    grid = grid.sort_values(["area_id", "date"]).reset_index(drop=True)

    satellite = _frame("SELECT date, area_id, drop_pct FROM satellite")
    satellite["date"] = pd.to_datetime(satellite["date"]) + pd.Timedelta(days=1)
    grid = grid.merge(
        satellite.rename(columns={"drop_pct": "drop_pct_lag1"}),
        on=["date", "area_id"],
        how="left",
    )

    reports = _frame(
        "SELECT substr(timestamp, 1, 10) AS date, area_id, COUNT(*) AS n "
        "FROM outage_reports GROUP BY 1, 2"
    )
    reports["date"] = pd.to_datetime(reports["date"]) + pd.Timedelta(days=1)
    grid = grid.merge(
        reports.rename(columns={"n": "reports_lag1"}), on=["date", "area_id"], how="left"
    )

    outages = _frame("SELECT area_id, date, duration_hours FROM outages")
    outages["date"] = pd.to_datetime(outages["date"])
    daily = outages.groupby(["area_id", "date"], as_index=False).agg(
        outage_count=("duration_hours", "size"),
        duration_hours=("duration_hours", "mean"),
    )
    grid = grid.merge(daily, on=["area_id", "date"], how="left")
    grid["outage_count"] = grid["outage_count"].fillna(0)
    grid["outage"] = (grid["outage_count"] > 0).astype(int)
    grid["outages_past_30d"] = grid.groupby("area_id")["outage_count"].transform(
        lambda s: s.shift(1).rolling(PAST_OUTAGE_WINDOW_DAYS, min_periods=1).sum()
    )

    grid["drop_pct_lag1"] = grid["drop_pct_lag1"].fillna(0.0)
    grid["reports_lag1"] = grid["reports_lag1"].fillna(0)
    grid["outages_past_30d"] = grid["outages_past_30d"].fillna(0)
    grid["infra_overhead"] = (grid["infra_type"] == "overhead").astype(int)
    return grid


def time_split(frame: pd.DataFrame, test_days: int = TEST_DAYS) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Time-based split: the last `test_days` days form the test set."""
    cutoff = frame["date"].max() - pd.Timedelta(days=test_days - 1)
    return frame[frame["date"] < cutoff], frame[frame["date"] >= cutoff]


def train(trigger: str) -> dict[str, Any]:
    """Train both models, log metrics to model_runs, save the bundle and print a summary."""
    frame = build_features()
    train_df, test_df = time_split(frame)

    clf = GradientBoostingClassifier(
        max_depth=1, n_estimators=400, learning_rate=0.05, random_state=config.SEED
    )
    clf.fit(train_df[FEATURES], train_df["outage"])
    proba = clf.predict_proba(test_df[FEATURES])[:, 1]
    predicted = (proba >= 0.5).astype(int)
    auc = roc_auc_score(test_df["outage"], proba)
    precision = precision_score(test_df["outage"], predicted, zero_division=0)
    recall = recall_score(test_df["outage"], predicted, zero_division=0)

    duration_train = train_df[train_df["outage"] == 1]
    duration_test = test_df[test_df["outage"] == 1]
    reg = GradientBoostingRegressor(random_state=config.SEED)
    reg.fit(duration_train[FEATURES], duration_train["duration_hours"])
    duration_mae = mean_absolute_error(
        duration_test["duration_hours"], reg.predict(duration_test[FEATURES])
    )

    importances = dict(
        sorted(zip(FEATURES, clf.feature_importances_), key=lambda item: -item[1])
    )
    trained_at = datetime.now().isoformat(timespec="seconds")
    metrics = {
        "trained_at": trained_at,
        "trigger": trigger,
        "n_rows": int(len(frame)),
        "n_events": int(frame["outage"].sum()),
        "auc": float(auc),
        "precision": float(precision),
        "recall": float(recall),
        "duration_mae_h": float(duration_mae),
        "feature_importances": importances,
    }
    db.execute(
        "INSERT INTO model_runs (trained_at, trigger, n_rows, n_events, auc, precision, recall, "
        "duration_mae_h, feature_importances) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            trained_at,
            trigger,
            metrics["n_rows"],
            metrics["n_events"],
            metrics["auc"],
            metrics["precision"],
            metrics["recall"],
            metrics["duration_mae_h"],
            json.dumps(importances),
        ),
    )
    config.MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"clf": clf, "reg": reg, "features": FEATURES, "trained_at": trained_at}, config.MODEL_PATH)

    print(f"Rows: {metrics['n_rows']} area-days, {metrics['n_events']} outage events "
          f"(train {len(train_df)} / test {len(test_df)})")
    print(f"AUC        : {metrics['auc']:.3f}")
    print(f"Precision  : {metrics['precision']:.3f}")
    print(f"Recall     : {metrics['recall']:.3f}")
    print(f"Duration MAE: {metrics['duration_mae_h']:.2f} h")
    print("Top feature importances:")
    for name, value in list(importances.items())[:5]:
        print(f"  {name:<20} {value:.3f}")
    return metrics


def load_or_train() -> dict[str, Any]:
    """Load the saved model bundle, training one first if the file is missing."""
    if not config.MODEL_PATH.exists():
        train("auto")
    return joblib.load(config.MODEL_PATH)


def current_features(override: tuple[float, float] | None = None) -> pd.DataFrame:
    """Feature frame for the simulated 'now'; override (rain_mm, wind_kph) forces a scenario."""
    now_date = _sim_now()
    frame = _frame(
        "SELECT w.area_id, w.temp_c, w.rainfall_mm, w.wind_kph, w.humidity, w.storm_flag, "
        "w.flood_flag, a.infra_type, a.line_age_years, a.flood_prone, a.pop_density, "
        "a.criticality_weight "
        "FROM weather w JOIN areas a ON a.area_id = w.area_id "
        "JOIN (SELECT area_id, MAX(date) AS latest FROM weather GROUP BY area_id) m "
        "ON m.area_id = w.area_id AND m.latest = w.date"
    )
    frame["date"] = pd.to_datetime(now_date)

    satellite = _frame("SELECT date, area_id, drop_pct FROM satellite")
    satellite["date"] = pd.to_datetime(satellite["date"]) + pd.Timedelta(days=1)
    frame = frame.merge(
        satellite.rename(columns={"drop_pct": "drop_pct_lag1"}), on=["date", "area_id"], how="left"
    )

    reports = _frame(
        "SELECT area_id, COUNT(*) AS n FROM outage_reports "
        "WHERE substr(timestamp, 1, 10) = ? GROUP BY area_id",
        (now_date,),
    )
    frame = frame.merge(
        reports.rename(columns={"n": "reports_lag1"}), on="area_id", how="left"
    )

    window_start = (
        datetime.strptime(now_date, "%Y-%m-%d") - timedelta(days=PAST_OUTAGE_WINDOW_DAYS)
    ).strftime("%Y-%m-%d")
    past = _frame(
        "SELECT area_id, COUNT(*) AS n FROM outages WHERE date >= ? AND date < ? GROUP BY area_id",
        (window_start, now_date),
    )
    frame = frame.merge(past.rename(columns={"n": "outages_past_30d"}), on="area_id", how="left")

    frame["drop_pct_lag1"] = frame["drop_pct_lag1"].fillna(0.0)
    frame["reports_lag1"] = frame["reports_lag1"].fillna(0)
    frame["outages_past_30d"] = frame["outages_past_30d"].fillna(0)
    frame["infra_overhead"] = (frame["infra_type"] == "overhead").astype(int)

    sim = db.query("SELECT rainfall_mm, wind_kph, override_active FROM sim_state WHERE id = 1")[0]
    rain = float(sim["rainfall_mm"]) if sim["override_active"] else None
    wind = float(sim["wind_kph"]) if sim["override_active"] else None
    if override is not None:
        rain, wind = float(override[0]), float(override[1])
    if rain is not None and wind is not None:
        frame["rainfall_mm"] = rain
        frame["wind_kph"] = wind
        frame["storm_flag"] = ((frame["rainfall_mm"] > 50) | (frame["wind_kph"] > 55)).astype(int)
        frame["flood_flag"] = (
            (frame["rainfall_mm"] > 70) & (frame["flood_prone"] == 1)
        ).astype(int)

    return frame.sort_values("area_id").reset_index(drop=True)


def predict_current(override: tuple[float, float] | None = None) -> pd.DataFrame:
    """Per-area outage probability and expected duration for current conditions."""
    bundle = load_or_train()
    frame = current_features(override)
    features = bundle["features"]
    prob = np.clip(bundle["clf"].predict_proba(frame[features])[:, 1], 0.0, 1.0)
    duration = np.clip(bundle["reg"].predict(frame[features]), 0.5, None)
    return pd.DataFrame(
        {
            "area_id": frame["area_id"],
            "outage_prob": prob,
            "expected_duration_h": duration,
        }
    )
