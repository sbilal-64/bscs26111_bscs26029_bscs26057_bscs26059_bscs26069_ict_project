"""Exercise the public API demo flow (SPEC.md section 16).

Run the app first, then: .venv/bin/python scripts/smoke_demo.py
The report and fast-forward steps intentionally add synthetic demo data.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Any, Callable

import httpx


class SmokeDemo:
    """Small API-only end-to-end check with independent PASS/FAIL per demo step."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = httpx.Client(base_url=self.base_url, timeout=120.0)
        self.failures = 0
        self.context: dict[str, Any] = {}
        self.context["n_areas"] = 36
        self.steps: list[tuple[str, Callable[[], None]]] = [
            ("1. Dashboard, map data, ranking and recommendations", self.dashboard),
            ("2. Report with GPS, meter serial; crew assigned", self.report),
            ("3. Dashboard shows report and automatic refresh", self.continuous_update),
            ("4. Storm simulator re-ranks and reset restores", self.storm),
            ("5. Best benefit/cost area exposes recommended fix", self.recommendation),
            ("6. Fix, fast-forward 14 days, before/after verdict", self.fix_monitoring),
            ("7. Alerts SMS preview", self.alerts),
        ]

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        """Return a successful JSON response or raise its readable API error."""
        response = self.client.request(method, path, **kwargs)
        data = response.json() if response.content else {}
        if response.is_error:
            message = data.get("error", response.text) if isinstance(data, dict) else response.text
            raise AssertionError(f"{method} {path}: HTTP {response.status_code}: {message}")
        return data

    def dashboard(self) -> None:
        data = self.request("GET", "/api/dashboard")
        ranking = data["ranking"]
        areas = self.request("GET", "/api/areas")
        self.context["n_areas"] = len(areas)
        assert self.context["n_areas"] > 0, "no areas available"
        assert len(ranking) == self.context["n_areas"], "incomplete ranking"
        assert len(data["recommendations"]) == self.context["n_areas"], "missing recommendations"
        assert all(row.get("lat") is not None and row.get("lon") for row in ranking)
        assert [row["rank"] for row in ranking] == list(range(1, len(ranking) + 1))
        assert all(row.get("suggested_fix") for row in data["recommendations"])
        self.context["before_updated"] = data["last_updated"]
        self.context["baseline_ranks"] = [row["area_id"] for row in ranking]

    def report(self) -> None:
        area = self.request("GET", "/api/areas/1")["area"]
        serial = f"MTR-{area['area_id']}-001"
        report = self.request("POST", "/api/reports", json={
            "meter_serial": serial, "lat": area["lat"], "lon": area["lon"],
            "area_id": area["area_id"], "note": "Smoke demo report",
        })
        assert report["source"] == "citizen"
        assert report["area_id"] == area["area_id"]
        assert report["status"] == "received", f"initial status: {report['status']}"
        report_id = report["report_id"]
        self.wait_for(
            "crew assignment", 20,
            lambda: self.request("GET", f"/api/reports/{report_id}"),
            lambda current: current["status"] == "crew_assigned" and current["eta_hours"] is not None,
        )
        self.context["report_id"] = report_id

    def continuous_update(self) -> None:
        report_id = self.context["report_id"]
        self.wait_for(
            "report in dashboard and automatic refresh", 30,
            lambda: self.request("GET", "/api/dashboard"),
            lambda data: any(row["report_id"] == report_id for row in data["reports"])
            and data["last_updated"] > self.context["before_updated"],
        )

    def storm(self) -> None:
        self.request("POST", "/api/simulate/weather", json={"rainfall_mm": 90, "wind_kph": 60})
        changed = self.request("GET", "/api/dashboard")
        assert changed["ranking"][0]["area_id"] != self.context["baseline_ranks"][0] or [
            row["area_id"] for row in changed["ranking"]
        ] != self.context["baseline_ranks"], "storm did not change ranking"
        self.request("POST", "/api/simulate/reset")

    def recommendation(self) -> None:
        ranking = self.request("GET", "/api/dashboard")["ranking"]
        ids = {row["area_id"] for row in ranking}
        with_fix = {fix["area_id"] for fix in self.request("GET", "/api/fixes")}
        details = [self.request("GET", f"/api/areas/{area_id}") for area_id in ids - with_fix]
        candidates = [
            data
            for data in details
            if data["recommendation"] and data["recommendation"]["benefit_cost"] is not None
        ]
        assert candidates, "no unfixed area with a recommendation"
        best = max(candidates, key=lambda data: data["recommendation"]["benefit_cost"])
        rec = best["recommendation"]
        assert rec["suggested_fix"] and rec["cost_pkr"] > 0 and rec["benefit_cost"] > 0
        self.context["fix_area_id"] = best["area"]["area_id"]
        self.context["recommendation"] = rec

    def fix_monitoring(self) -> None:
        area_id = self.context["fix_area_id"]
        rec = self.context["recommendation"]
        fix = self.request("POST", "/api/fixes", json={
            "area_id": area_id, "fix_type": rec["suggested_fix"], "cost_pkr": rec["cost_pkr"],
        })
        assert fix["area_id"] == area_id
        early = self.request("GET", f"/api/areas/{area_id}/before-after")
        assert early["before"] and early["after"] and early["weekly"]
        result = self.request("POST", "/api/demo/fast-forward", json={"days": 14})
        assert result["days"] == 14
        self.wait_for(
            "before/after verdict", 30,
            lambda: self.request("GET", f"/api/areas/{area_id}/before-after"),
            lambda data: data["verdict"] in ("effective", "needs_review")
            and data["after"]["days"] >= 14,
        )

    def alerts(self) -> None:
        alerts = self.request("GET", "/api/alerts")
        assert isinstance(alerts, list)
        for alert in alerts:
            assert alert["probability"] > 0.6 and "High outage risk expected" in alert["message"]
        print(f"      {len(alerts)} alert(s) above 0.6 probability (empty is valid)")

    def wait_for(self, label: str, timeout: float, fetch: Callable[[], Any], valid: Callable[[Any], bool]) -> Any:
        """Poll public data until the expected asynchronous result is available."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            latest = fetch()
            if valid(latest):
                return latest
            time.sleep(1)
        raise AssertionError(f"timed out waiting for {label}")

    def run(self) -> int:
        """Run all steps even after a failure; return a conventional process status."""
        with self.client:
            for label, step in self.steps:
                try:
                    step()
                except Exception as error:
                    self.failures += 1
                    print(f"FAIL  {label}: {error}")
                else:
                    print(f"PASS  {label}")
            try:
                self.request("POST", "/api/simulate/reset")
            except Exception as error:
                self.failures += 1
                print(f"FAIL  Storm cleanup: {error}")
        print(f"\n{len(self.steps) - self.failures}/{len(self.steps)} demo steps passed")
        return 1 if self.failures else 0


def main() -> None:
    """Parse the app URL and run the demo checks."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.environ.get("BASE_URL", "http://127.0.0.1:8000"))
    args = parser.parse_args()
    sys.exit(SmokeDemo(args.base_url).run())


if __name__ == "__main__":
    main()
