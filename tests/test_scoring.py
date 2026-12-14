"""Tests for impact scoring and recommendations (SPEC.md section 8)."""

from collections import Counter

import pandas as pd
import pytest

from app import config, datagen, db, model, pipeline, recommend, scoring

LOW, MEDIUM = config.TIER_THRESHOLDS


def _predictions() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "area_id": [1, 2],
            "outage_prob": [0.2, 0.5],
            "expected_duration_h": [2.0, 4.0],
        }
    )


def _areas() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "area_id": [1, 2],
            "customers": [1000, 2000],
            "pop_density": [5000.0, 4000.0],
            "criticality_weight": [1.0, 3.0],
        }
    )


def _conditions(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "rainfall_mm": 0.0,
        "wind_kph": 10.0,
        "flood_flag": 0,
        "zone_type": "residential",
        "customers": 1200,
        "line_age_years": 3.0,
        "infra_type": "underground",
    }
    base.update(overrides)
    return base


def test_impact_formula() -> None:
    scores = scoring.compute_impact(_predictions(), _areas(), ref_max=4.0)
    by_area = scores.set_index("area_id")

    assert by_area.loc[1, "expected_outage_hours"] == pytest.approx(0.2 * 2.0)
    assert by_area.loc[1, "customers_affected"] == 1000
    assert by_area.loc[1, "impact_raw"] == pytest.approx((1000 / 5000.0) * 0.4 * 1.0)
    assert by_area.loc[2, "impact_raw"] == pytest.approx((2000 / 4000.0) * 2.0 * 3.0)
    assert by_area.loc[2, "impact_norm"] == pytest.approx(100.0 * (3.0 / 4.0) ** 0.5)
    assert by_area.loc[2, "rank"] == 1
    assert by_area.loc[1, "rank"] == 2


def test_normalization_uses_fixed_reference() -> None:
    normalized = scoring.normalize(pd.Series([0.0, 1.0, 4.0]), ref_max=4.0)

    assert normalized.tolist() == [0.0, 50.0, 100.0]
    assert scoring.normalize(pd.Series([9.0]), ref_max=4.0).tolist() == [100.0]
    assert scoring.normalize(pd.Series([3.0, 3.0]), ref_max=0.0).tolist() == [0.0, 0.0]


@pytest.mark.parametrize(
    "impact_norm, expected",
    [
        (0.0, "low"),
        (LOW - 0.1, "low"),
        (LOW, "medium"),
        (MEDIUM - 0.1, "medium"),
        (MEDIUM, "high"),
        (100.0, "high"),
    ],
)
def test_tier_boundaries(impact_norm: float, expected: str) -> None:
    assert scoring.tier_for(impact_norm) == expected


def test_fix_catalog_by_tier() -> None:
    assert recommend.suggest_fix("low", "overhead") == {
        "fix": "Hardware monitoring and routine inspection",
        "cost_pkr": 150_000,
        "reduction_pct": 15,
    }
    assert recommend.suggest_fix("medium", "overhead")["cost_pkr"] == 2_500_000
    assert recommend.suggest_fix("high", "overhead") == {
        "fix": "Shift to underground cabling",
        "cost_pkr": 18_000_000,
        "reduction_pct": 80,
    }
    assert recommend.suggest_fix("low", "underground")["cost_pkr"] == 150_000
    assert recommend.suggest_fix("medium", "underground")["cost_pkr"] == 2_500_000


def test_underground_high_tier_gets_drainage_fix() -> None:
    scores = pd.DataFrame(
        {
            "area_id": [1, 2],
            "outage_prob": [0.5, 0.4],
            "expected_duration_h": [4.0, 2.0],
            "expected_outage_hours": [2.0, 0.8],
            "customers_affected": [1000, 2000],
            "criticality_weight": [1.0, 1.0],
            "impact_raw": [1.0, 0.5],
            "impact_norm": [100.0, 0.0],
            "tier": ["high", "high"],
            "rank": [1, 2],
        }
    )
    conditions = pd.DataFrame(
        [_conditions(area_id=1), _conditions(area_id=2, infra_type="overhead")]
    )

    recs = recommend.build_recommendations(scores, conditions).set_index("area_id")

    assert recs.loc[1, "suggested_fix"] == "Drainage and waterproofing upgrade"
    assert recs.loc[1, "cost_pkr"] == 4_000_000
    assert recs.loc[1, "expected_reduction_pct"] == 50
    assert recs.loc[2, "suggested_fix"] == "Shift to underground cabling"
    assert recs.loc[1, "benefit_cost"] == pytest.approx((100.0 * 0.5) / 4.0)
    assert recs.loc[1, "est_resolution_hours"] == 3.0
    assert recs.loc[1, "priority"] == 1
    assert recs.loc[2, "priority"] == 2


def test_cause_estimate_rules() -> None:
    assert recommend.estimate_cause(_conditions(rainfall_mm=80.0, flood_flag=1)) == "flooding"
    assert recommend.estimate_cause(_conditions(wind_kph=70.0)) == "wind damage"
    assert (
        recommend.estimate_cause(_conditions(line_age_years=40.0, infra_type="overhead"))
        == "aging infrastructure"
    )
    assert (
        recommend.estimate_cause(_conditions(zone_type="industrial", customers=6000))
        == "transformer overload"
    )


def test_baseline_snapshot_spreads_across_tiers() -> None:
    if not config.DB_PATH.exists():
        datagen.generate()
    pipeline.refresh("test")

    scores = db.query("SELECT rank, impact_norm, tier FROM impact_scores")
    assert len(scores) == config.N_AREAS
    assert sorted(row["rank"] for row in scores) == list(range(1, config.N_AREAS + 1))
    assert all(0.0 <= row["impact_norm"] <= 100.0 for row in scores)

    tiers = Counter(row["tier"] for row in scores)
    assert tiers["low"] / len(scores) == pytest.approx(0.70, abs=0.12)
    assert tiers["medium"] / len(scores) == pytest.approx(0.20, abs=0.10)
    assert tiers["high"] / len(scores) == pytest.approx(0.10, abs=0.06)

    recs = db.query(
        "SELECT r.area_id, r.tier, r.suggested_fix FROM recommendations r "
        "JOIN areas a ON a.area_id = r.area_id"
    )
    assert len(recs) == config.N_AREAS
    underground = {
        row["area_id"]
        for row in db.query("SELECT area_id FROM areas WHERE infra_type = 'underground'")
    }
    for row in recs:
        if row["tier"] == "high" and row["area_id"] in underground:
            assert row["suggested_fix"] == "Drainage and waterproofing upgrade"


def test_reference_is_the_severe_storm_maximum_and_survives_a_refresh() -> None:
    if not config.DB_PATH.exists():
        datagen.generate()
    pipeline.refresh("test")

    areas = pd.DataFrame([dict(row) for row in db.query("SELECT * FROM areas")])
    storm = model.predict_current(config.IMPACT_REF_STORM)
    expected = float(scoring.compute_raw(storm, areas)["impact_raw"].max())
    assert scoring.load_reference() == pytest.approx(expected)

    stored_at = config.IMPACT_REF_PATH.stat().st_mtime_ns
    pipeline.refresh("test")
    assert config.IMPACT_REF_PATH.stat().st_mtime_ns == stored_at


def test_heavy_rain_override_raises_scores_and_tiers() -> None:
    if not config.DB_PATH.exists():
        datagen.generate()
    pipeline.refresh("test")
    baseline = {row["area_id"]: row for row in db.query("SELECT area_id, impact_norm, tier FROM impact_scores")}

    try:
        db.execute(
            "UPDATE sim_state SET rainfall_mm = 95, wind_kph = 70, override_active = 1 WHERE id = 1"
        )
        pipeline.refresh("test")
        storm = {row["area_id"]: row for row in db.query("SELECT area_id, impact_norm, tier FROM impact_scores")}

        assert sorted(row["rank"] for row in db.query("SELECT rank FROM impact_scores")) == list(
            range(1, config.N_AREAS + 1)
        )
        top = max(baseline, key=lambda area: baseline[area]["impact_norm"])
        assert storm[top]["impact_norm"] > baseline[top]["impact_norm"]
        elevated = sum(1 for row in storm.values() if row["tier"] in ("medium", "high"))
        assert elevated >= 0.4 * len(storm)
    finally:
        db.execute(
            "UPDATE sim_state SET rainfall_mm = 0, wind_kph = 0, override_active = 0 WHERE id = 1"
        )
        pipeline.refresh("test")

    restored = {row["area_id"]: row for row in db.query("SELECT area_id, impact_norm, tier FROM impact_scores")}
    assert restored == baseline
