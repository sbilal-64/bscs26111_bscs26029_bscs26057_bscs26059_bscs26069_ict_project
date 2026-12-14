"""Cause estimate, fix catalog and cost-effectiveness (SPEC.md section 8)."""

from __future__ import annotations

from typing import Any, Mapping

import pandas as pd

# Illustrative cost assumptions, not real WAPDA figures.
FIX_CATALOG: dict[str, dict[str, Any]] = {
    "low": {
        "fix": "Hardware monitoring and routine inspection",
        "cost_pkr": 150_000,
        "reduction_pct": 15,
    },
    "medium": {
        "fix": "Better transformers, waterproofing and rewiring",
        "cost_pkr": 2_500_000,
        "reduction_pct": 45,
    },
    "high": {
        "fix": "Shift to underground cabling",
        "cost_pkr": 18_000_000,
        "reduction_pct": 80,
    },
}
UNDERGROUND_HIGH_FIX: dict[str, Any] = {
    "fix": "Drainage and waterproofing upgrade",
    "cost_pkr": 4_000_000,
    "reduction_pct": 50,
}

CAUSE_INPUTS = [
    "area_id",
    "rainfall_mm",
    "wind_kph",
    "flood_flag",
    "zone_type",
    "customers",
    "line_age_years",
    "infra_type",
]

RECOMMENDATION_COLUMNS = [
    "area_id",
    "cause",
    "tier",
    "suggested_fix",
    "cost_pkr",
    "expected_reduction_pct",
    "benefit_cost",
    "priority",
    "est_resolution_hours",
]


def suggest_fix(tier: str, infra_type: str) -> dict[str, Any]:
    """Catalog fix for a tier; an already-underground high-tier area gets drainage instead."""
    if tier == "high" and infra_type == "underground":
        return dict(UNDERGROUND_HIGH_FIX)
    return dict(FIX_CATALOG[tier])


def estimate_cause(conditions: Mapping[str, Any]) -> str:
    """Rule-based cause: the dominant driver in the current conditions and area attributes."""
    scores = {
        "flooding": 0.06 * conditions["rainfall_mm"] + 2.0 * conditions["flood_flag"],
        "wind damage": 0.05 * max(conditions["wind_kph"] - 25, 0.0)
        + 1.5 * (conditions["wind_kph"] > 55),
        "transformer overload": 15.0 * (conditions["zone_type"] in ("commercial", "industrial"))
        + conditions["customers"] / 1200,
        "aging infrastructure": 0.9 * conditions["line_age_years"]
        + 0.6 * (conditions["infra_type"] == "overhead"),
    }
    return max(scores, key=lambda cause: scores[cause])


def benefit_cost(impact_norm: float, reduction_pct: float, cost_pkr: float) -> float:
    """Impact gained per million PKR spent."""
    return (impact_norm * reduction_pct / 100.0) / (cost_pkr / 1_000_000)


def est_resolution_hours(expected_duration_h: float) -> float:
    """Estimated resolution time in hours for the expected outage duration."""
    return round(1 + 0.5 * expected_duration_h)


def fix_type_label(fix_type: str) -> str:
    """Plain-language fix label from a stored fix type."""
    label = str(fix_type).replace("_", " ").strip()
    return label[:1].upper() + label[1:] if label else ""


def apply_effective_fixes(
    recommendations: list[dict[str, Any]], fixes: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Show effective fixes in place without changing scores, tiers or priorities."""
    latest: dict[int, dict[str, Any]] = {}
    for fix in fixes:
        if fix.get("verdict") != "effective":
            continue
        key = (str(fix.get("implemented_date", "")), int(fix.get("fix_id") or 0))
        current = latest.get(fix["area_id"])
        if current is None or key > (
            str(current.get("implemented_date", "")),
            int(current.get("fix_id") or 0),
        ):
            latest[fix["area_id"]] = fix

    displayed = []
    for recommendation in recommendations:
        fix = latest.get(recommendation["area_id"])
        if fix is None:
            displayed.append(recommendation)
            continue
        displayed.append(
            {
                **recommendation,
                "suggested_fix": f"Fix in place: {fix_type_label(fix['fix_type'])}, monitoring",
                "cost_pkr": None,
                "benefit_cost": None,
            }
        )
    return displayed


def build_recommendations(scores: pd.DataFrame, conditions: pd.DataFrame) -> pd.DataFrame:
    """Cause, fix, cost-effectiveness and priority per area, ordered by impact rank."""
    frame = scores.merge(conditions[CAUSE_INPUTS], on="area_id", how="left")
    rows = []
    for row in frame.to_dict("records"):
        fix = suggest_fix(row["tier"], row["infra_type"])
        rows.append(
            {
                "area_id": row["area_id"],
                "cause": estimate_cause(row),
                "tier": row["tier"],
                "suggested_fix": fix["fix"],
                "cost_pkr": fix["cost_pkr"],
                "expected_reduction_pct": fix["reduction_pct"],
                "benefit_cost": benefit_cost(
                    row["impact_norm"], fix["reduction_pct"], fix["cost_pkr"]
                ),
                "priority": int(row["rank"]),
                "est_resolution_hours": est_resolution_hours(row["expected_duration_h"]),
            }
        )
    return (
        pd.DataFrame(rows, columns=RECOMMENDATION_COLUMNS)
        .sort_values("priority")
        .reset_index(drop=True)
    )
