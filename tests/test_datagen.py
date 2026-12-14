"""Tests for the synthetic data generator (SPEC.md section 6)."""

from app import config, datagen, db


def _signature() -> tuple:
    counts = tuple(db.query(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"] for t in datagen.TABLES)
    sample = tuple(
        tuple(row) for row in db.query("SELECT * FROM outages ORDER BY outage_id LIMIT 5")
    )
    weather_sum = db.query("SELECT ROUND(SUM(rainfall_mm), 1) AS s FROM weather")[0]["s"]
    return counts, sample, weather_sum


def test_generator_is_deterministic() -> None:
    first = datagen.generate()
    sig_one = _signature()
    second = datagen.generate()
    sig_two = _signature()

    assert first["counts"] == second["counts"]
    assert first["outage_rate"] == second["outage_rate"]
    assert sig_one == sig_two


def test_row_counts_and_outage_rate() -> None:
    stats = datagen.generate()

    assert stats["counts"]["areas"] == config.N_AREAS == 36
    assert stats["counts"]["meters"] == 36 * config.METERS_PER_AREA
    assert stats["counts"]["weather"] == 36 * 90 == 3240
    assert stats["counts"]["satellite"] == 3240
    assert stats["counts"]["outages"] > 0
    assert stats["counts"]["outage_reports"] > 0
    assert stats["counts"]["fixes"] == 2
    assert 0.08 <= stats["outage_rate"] <= 0.12


def test_reports_use_real_meter_serials() -> None:
    stats = datagen.generate()
    assert stats["bad_reports"] == 0

    orphaned = db.query(
        "SELECT COUNT(*) AS n FROM outage_reports r "
        "LEFT JOIN meters m ON m.meter_serial = r.meter_serial WHERE m.meter_serial IS NULL"
    )[0]["n"]
    assert orphaned == 0


def test_fixed_areas_improve_after_fix() -> None:
    stats = datagen.generate()

    fixes = db.query("SELECT area_id, fix_type FROM fixes")
    assert len(fixes) == 2
    assert {row["fix_type"] for row in fixes} == {
        "transformer_waterproofing",
        "underground_cabling",
    }

    for check in stats["fixed"]:
        assert check["after_rate"] < check["before_rate"]
