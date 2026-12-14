"""Impact score, normalization and tiers (SPEC.md section 8)."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import config

IMPACT_COLUMNS = [
    "area_id",
    "outage_prob",
    "expected_duration_h",
    "expected_outage_hours",
    "customers_affected",
    "criticality_weight",
    "impact_raw",
    "impact_norm",
    "tier",
    "rank",
]


def load_reference() -> float | None:
    """Stored severe-storm reference maximum, or None before the first fit."""
    if not config.IMPACT_REF_PATH.exists():
        return None
    return float(json.loads(config.IMPACT_REF_PATH.read_text())["ref_max"])


def save_reference(ref_max: float) -> None:
    """Store the reference maximum; written only when the model is refit."""
    config.IMPACT_REF_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.IMPACT_REF_PATH.write_text(
        json.dumps(
            {
                "ref_max": ref_max,
                "rainfall_mm": config.IMPACT_REF_STORM[0],
                "wind_kph": config.IMPACT_REF_STORM[1],
            }
        )
    )


def normalize(values: pd.Series, ref_max: float) -> pd.Series:
    """Scale raw impact against the fixed reference maximum, clipped to 0-100.

    The square root keeps the lower areas readable: the top area is about nine times
    the median under the reference storm, which would otherwise flatten everything else.
    """
    if ref_max <= 0:
        return pd.Series(0.0, index=values.index)
    return (100.0 * np.sqrt(values.clip(lower=0.0) / ref_max)).clip(0.0, 100.0)


def tier_for(impact_norm: float) -> str:
    """Tier from TIER_THRESHOLDS: below the first value low, below the second medium, else high."""
    low, medium = config.TIER_THRESHOLDS
    if impact_norm < low:
        return "low"
    if impact_norm < medium:
        return "medium"
    return "high"


def compute_raw(predictions: pd.DataFrame, areas: pd.DataFrame) -> pd.DataFrame:
    """Impact components and the raw formula per area."""
    frame = predictions.merge(
        areas[["area_id", "customers", "pop_density", "criticality_weight"]],
        on="area_id",
        how="left",
    )
    frame["expected_outage_hours"] = frame["outage_prob"] * frame["expected_duration_h"]
    frame["customers_affected"] = frame["customers"]
    frame["impact_raw"] = (
        (frame["customers_affected"] / frame["pop_density"])
        * frame["expected_outage_hours"]
        * frame["criticality_weight"]
    )
    return frame


def compute_impact(predictions: pd.DataFrame, areas: pd.DataFrame, ref_max: float) -> pd.DataFrame:
    """Impact per area: raw formula, fixed-reference score, tier and rank (1 = worst)."""
    frame = compute_raw(predictions, areas)
    frame["impact_norm"] = normalize(frame["impact_raw"], ref_max)
    frame["tier"] = frame["impact_norm"].map(tier_for)
    frame = frame.sort_values(["impact_raw", "area_id"], ascending=[False, True])
    frame["rank"] = range(1, len(frame) + 1)
    return frame[IMPACT_COLUMNS].reset_index(drop=True)
