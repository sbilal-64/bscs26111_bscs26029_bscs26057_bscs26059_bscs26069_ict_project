"""Tests for the risk model (SPEC.md section 7)."""

import pytest

from app import config, datagen, db, model


@pytest.fixture(scope="module", autouse=True)
def dataset() -> None:
    if not config.DB_PATH.exists():
        datagen.generate()
    model.load_or_train()


def test_predict_current_covers_every_area() -> None:
    frame = model.predict_current()

    assert len(frame) == config.N_AREAS
    assert sorted(frame["area_id"]) == list(range(1, config.N_AREAS + 1))
    assert frame["outage_prob"].between(0.0, 1.0).all()
    assert (frame["expected_duration_h"] > 0).all()


def test_heavy_rain_override_raises_probabilities() -> None:
    baseline = model.predict_current()["outage_prob"].mean()

    db.execute(
        "UPDATE sim_state SET rainfall_mm = 95, wind_kph = 70, override_active = 1 WHERE id = 1"
    )
    try:
        storm = model.predict_current()["outage_prob"].mean()
    finally:
        db.execute(
            "UPDATE sim_state SET rainfall_mm = 0, wind_kph = 0, override_active = 0 WHERE id = 1"
        )

    assert storm > baseline
