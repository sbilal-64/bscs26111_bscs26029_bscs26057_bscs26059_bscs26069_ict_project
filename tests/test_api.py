"""Smoke tests for the API (SPEC.md sections 10 and 12)."""

import threading

import pytest
from fastapi.testclient import TestClient

from app import config, datagen, db, main, pipeline


@pytest.fixture(scope="module")
def client():
    """Test client without timers that can write after later tests regenerate the database."""
    if not config.DB_PATH.exists():
        datagen.generate()
    pipeline.refresh("test")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pipeline, "start_background_loop", lambda: None)
        patch.setattr(pipeline, "request_refresh", lambda: None)
        patch.setattr(threading.Timer, "start", lambda self: None)
        with TestClient(main.app) as test_client:
            yield test_client


def test_report_moves_from_received_to_crew_assigned(client: TestClient) -> None:
    meter = db.query("SELECT meter_serial FROM meters ORDER BY meter_serial LIMIT 1")[0][
        "meter_serial"
    ]
    response = client.post(
        "/api/reports",
        json={"meter_serial": meter, "lat": 31.5, "lon": 74.3, "note": "No power"},
    )

    assert response.status_code == 201
    report = response.json()
    assert report["status"] == "received"
    assert report["source"] == "citizen"
    assert report["meter_serial"] == meter

    main._assign_crew(report["report_id"])
    status = client.get(f"/api/reports/{report['report_id']}").json()
    assert status["status"] == "crew_assigned"
    assert status["eta_hours"] is not None

    resolved = client.post(f"/api/reports/{report['report_id']}/status", json={"status": "resolved"})
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolved_ts"]


def test_invalid_report_returns_readable_422(client: TestClient) -> None:
    missing = client.post("/api/reports", json={"note": "no location at all"})
    assert missing.status_code == 422
    assert "meter serial" in missing.json()["error"]

    wrong_type = client.post("/api/reports", json={"lat": "north", "lon": 74.3})
    assert wrong_type.status_code == 422
    assert "lat" in wrong_type.json()["error"]


def test_report_resolves_area_from_coordinates(client: TestClient) -> None:
    area = db.query("SELECT area_id, lat, lon FROM areas ORDER BY area_id LIMIT 1")[0]

    response = client.post("/api/reports", json={"lat": area["lat"], "lon": area["lon"]})

    assert response.status_code == 201
    assert response.json()["area_id"] == area["area_id"]


def test_dashboard_returns_ranking_recommendations_and_model(client: TestClient) -> None:
    response = client.get("/api/dashboard")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["ranking"]) == config.N_AREAS
    assert len(payload["recommendations"]) == config.N_AREAS
    assert payload["last_updated"]
    assert payload["model"]["auc"] is not None


def test_effective_fix_is_shown_in_place(client: TestClient) -> None:
    pipeline.refresh("test")
    fix = db.query("SELECT * FROM fixes ORDER BY fix_id LIMIT 1")[0]
    before = client.get("/api/dashboard").json()["ranking"]
    db.execute(
        "UPDATE fixes SET verdict = 'effective' WHERE fix_id = ?",
        (fix["fix_id"],),
    )

    try:
        payload = client.get("/api/dashboard").json()
        recommendation = next(
            row for row in payload["recommendations"] if row["area_id"] == fix["area_id"]
        )
        area = client.get(f"/api/areas/{fix['area_id']}").json()

        expected = "Fix in place: Transformer waterproofing, monitoring"
        assert recommendation["suggested_fix"] == expected
        assert recommendation["cost_pkr"] is None
        assert recommendation["benefit_cost"] is None
        assert area["recommendation"]["suggested_fix"] == expected
        assert area["recommendation"]["cost_pkr"] is None
        assert area["recommendation"]["benefit_cost"] is None
        assert payload["ranking"] == before
    finally:
        db.execute(
            "UPDATE fixes SET verdict = ? WHERE fix_id = ?",
            (fix["verdict"], fix["fix_id"]),
        )


def test_alerts_include_rank_and_risk(client: TestClient) -> None:
    pipeline.refresh("test")
    sim = dict(db.query("SELECT * FROM sim_state WHERE id = 1")[0])

    try:
        db.execute(
            "UPDATE sim_state SET rainfall_mm = 150, wind_kph = 100, override_active = 1 "
            "WHERE id = 1"
        )
        pipeline.refresh("test")
        alerts = client.get("/api/alerts").json()

        assert alerts
        for alert in alerts:
            assert alert["probability"] > main.ALERT_PROBABILITY
            area = db.query(
                "SELECT name FROM areas WHERE area_id = ?", (alert["area_id"],)
            )[0]
            assert alert["message"] == (
                f"High outage risk expected in {area['name']} in the next 24h "
                f"(rank {alert['rank']}, {alert['probability'] * 100:.1f}% risk)"
            )
    finally:
        db.execute(
            "UPDATE sim_state SET rainfall_mm = ?, wind_kph = ?, override_active = ? WHERE id = 1",
            (sim["rainfall_mm"], sim["wind_kph"], sim["override_active"]),
        )
        pipeline.refresh("test")
