"""Browser-stage helpers and scene choreography for the Grid Alert demo video."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from playwright.sync_api import Error as PlaywrightError, Locator, Page, expect

BASE_URL = "http://127.0.0.1:8000"


def api(path: str, method: str = "GET", body: dict[str, Any] | None = None) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        BASE_URL + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read())


def app_ready() -> bool:
    try:
        api("/api/dashboard")
        return True
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def stage(page: Page, expression: str, arg: Any = None) -> Any:
    return page.evaluate(expression, arg) if arg is not None else page.evaluate(expression)


def set_caption(page: Page, text: str) -> None:
    stage(page, "text => window.__demo.setCaption(text)", text)


def show_frame(page: Page, path: str, mode: str) -> Any:
    return stage(page, "([src, mode]) => window.__demo.showFrame(src, mode)", [BASE_URL + path, mode])


def app_frame(page: Page):
    return page.frame_locator("#app-frame")


def scroll_to(page: Page, locator: Locator) -> None:
    for attempt in range(4):
        try:
            locator.scroll_into_view_if_needed(timeout=8000)
            return
        except PlaywrightError:
            if attempt == 3:
                raise
            page.wait_for_timeout(350)


def move_to(page: Page, locator: Locator, duration: int = 650) -> tuple[float, float]:
    scroll_to(page, locator)
    page.wait_for_timeout(180)
    box = locator.bounding_box()
    if not box:
        raise RuntimeError("Could not locate a demo target")
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    stage(page, "([x, y, ms]) => window.__demo.moveCursor(x, y, ms)", [x, y, duration])
    return x, y


def click(page: Page, locator: Locator, pause: float = 0.5) -> tuple[float, float]:
    x, y = move_to(page, locator)
    page.wait_for_timeout(120)
    stage(page, "([x, y]) => window.__demo.ripple(x, y)", [x, y])
    locator.click()
    page.wait_for_timeout(int(pause * 1000))
    return x, y


def wait_until(page: Page, check: Callable[[], bool], timeout: float, label: str) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        page.wait_for_timeout(250)
    raise RuntimeError(f"Timed out waiting for {label}")


def ensure_clean_frame(page: Page) -> None:
    frame = app_frame(page)
    if frame.locator("#error-bar").count() and frame.locator("#error-bar").is_visible():
        raise RuntimeError("Dashboard error banner is visible")


def drag_range(page: Page, locator: Locator, seconds: float = 1.5) -> None:
    scroll_to(page, locator)
    page.wait_for_timeout(180)
    box = locator.bounding_box()
    if not box:
        raise RuntimeError("Could not locate a simulator slider")
    y = box["y"] + box["height"] / 2
    start_x, end_x = box["x"] + 2, box["x"] + box["width"] - 1
    stage(page, "([x, y, ms]) => window.__demo.moveCursor(x, y, ms)", [start_x, y, 500])
    page.mouse.move(start_x, y)
    page.mouse.down()
    steps = 24
    for index in range(1, steps + 1):
        x = start_x + (end_x - start_x) * index / steps
        page.mouse.move(x, y)
        stage(page, "([x, y]) => window.__demo.setCursor(x, y)", [x, y])
        page.wait_for_timeout(int(seconds * 1000 / steps))
    page.mouse.up()


def prepare_demo_state() -> tuple[int, int, int]:
    api("/api/pipeline/run", "POST", {})
    fixes = api("/api/fixes")
    for fix in fixes:
        api(f"/api/areas/{fix['area_id']}/before-after")
    areas = api("/api/areas")
    by_name = {row["name"]: row for row in areas}
    report_area = by_name["Kot Lakhpat"]["area_id"]
    second_area = by_name["Green Town"]["area_id"]
    ranking = api("/api/dashboard")["ranking"]
    fixed_ids = {fix["area_id"] for fix in api("/api/fixes")}
    medium = [row["area_id"] for row in ranking if row["tier"] == "medium" and row["area_id"] not in fixed_ids]
    return report_area, second_area, medium[0]


def report_payload(area: dict[str, Any]) -> dict[str, Any]:
    return {
        "meter_serial": f"MTR-{area['area_id']}-001",
        "lat": area["lat"],
        "lon": area["lon"],
        "area_id": area["area_id"],
        "note": "Demo report",
    }


def scene_title(page: Page) -> None:
    set_caption(page, "Weather-driven outage prioritization")
    stage(page, "([a,b,c]) => window.__demo.setCard(a,b,c)", [
        "Grid Alert",
        "Weather-Driven Power Outage Prediction & Prioritization",
        "Synthetic-data prototype",
    ])
    page.wait_for_timeout(3200)


def scene_problem(page: Page) -> None:
    set_caption(page, "Monsoon storms make outage response slow")
    stage(page, "([a,b,c]) => window.__demo.setCard(a,b,c)", [
        "The problem",
        "Monsoon storms cause outages, but crews need a clear priority order.",
        "",
    ])
    page.wait_for_timeout(3700)


def scene_report(page: Page, area_name: str = "Kot Lakhpat") -> None:
    show_frame(page, "/report", "phone")
    frame = app_frame(page)
    wait_until(page, lambda: frame.locator("#area option").count() > 1, 15, "areas to load")
    frame.locator("body").evaluate("""() => {
      const style = document.createElement('style');
      style.id = 'demo-readability';
      style.textContent = `
        #geo-note { width: calc(100% + 14px) !important; margin-left: -7px !important;
          padding: 12px 14px !important; font-size: 14px !important; line-height: 1.5 !important; }
        .toasts { left: 8px !important; right: 8px !important; }
        .toast { padding: 13px 15px !important; font-size: 14px !important; line-height: 1.45 !important; }
      `;
      document.head.appendChild(style);
    }""")
    set_caption(page, "Citizens report outages in seconds")
    page.wait_for_timeout(900)

    area = next(row for row in api("/api/areas") if row["name"] == area_name)
    select = frame.locator("#area")
    move_to(page, select, 550)
    page.wait_for_timeout(250)
    select.select_option(str(area["area_id"]))
    page.wait_for_timeout(800)

    click(page, frame.locator("#locate"), 0.6)
    frame.locator("#geo-note").wait_for(state="visible", timeout=5000)
    scroll_to(page, frame.locator("#geo-note"))
    page.wait_for_timeout(1700)

    meter = frame.locator("#meter")
    click(page, meter, 0.2)
    meter.press_sequentially(f"MTR-{area['area_id']}-001", delay=95)
    page.wait_for_timeout(700)

    click(page, frame.locator("#submit"), 0.4)
    frame.locator("#receipt").wait_for(state="visible", timeout=15000)
    expect(frame.locator("#status-text")).to_have_text("Received", timeout=5000)
    page.wait_for_timeout(1100)
    frame.locator("#geo-note").evaluate("el => { el.style.display = 'none'; }")
    frame.locator("#receipt").evaluate("el => el.scrollIntoView({block: 'start'})")
    page.wait_for_timeout(500)
    expect(frame.locator("#status-text")).to_have_text("Crew assigned", timeout=15000)
    page.wait_for_timeout(1800)


def scene_dashboard(page: Page, report_area: dict[str, Any]) -> None:
    show_frame(page, "/dashboard", "desktop")
    frame = app_frame(page)
    frame.locator("#ranking-body tr[data-area]").first.wait_for(timeout=20000)
    frame.locator(".leaflet-interactive").first.wait_for(timeout=20000)
    set_caption(page, "Live reports and automatic ranking updates")
    page.wait_for_timeout(1200)
    before = frame.locator("#last-updated").inner_text()
    before_feed = frame.locator("#reports-list .feed-item .report-title").first.inner_text()
    move_to(page, frame.locator("#last-updated"), 500)
    page.wait_for_timeout(500)

    api("/api/reports", "POST", report_payload(report_area))
    wait_until(
        page,
        lambda: frame.locator("#last-updated").inner_text() != before,
        16000,
        "last-updated timestamp to change",
    )
    wait_until(
        page,
        lambda: frame.locator("#reports-list .feed-item .report-title").first.inner_text()
        != before_feed,
        16000,
        "new report in the live feed",
    )
    page.wait_for_timeout(900)

    scroll_to(page, frame.locator("#reports-list"))
    page.wait_for_timeout(500)
    move_to(page, frame.locator("#reports-list .feed-item").first, 650)
    page.wait_for_timeout(2000)

    scroll_to(page, frame.locator("table.ranking"))
    page.wait_for_timeout(450)
    move_to(page, frame.locator("#ranking-body tr[data-area]").first, 650)
    page.wait_for_timeout(2000)
    ensure_clean_frame(page)


def scene_storm(page: Page) -> None:
    show_frame(page, "/dashboard", "desktop")
    frame = app_frame(page)
    frame.locator("#ranking-body tr[data-area]").first.wait_for(timeout=20000)
    set_caption(page, "Storm simulator re-ranks every area")
    page.wait_for_timeout(700)

    rain, wind = frame.locator("#rain"), frame.locator("#wind")
    move_to(page, rain, 550)
    drag_range(page, rain, 1.6)
    wait_until(page, lambda: frame.locator("#rain-value").inner_text().startswith("90"), 8, "rain at 90 mm")
    page.wait_for_timeout(800)
    move_to(page, wind, 450)
    drag_range(page, wind, 1.4)
    wait_until(page, lambda: frame.locator("#wind-value").inner_text().startswith("60"), 8, "wind at 60 kph")
    frame.locator("#rain-value").wait_for(state="visible")
    page.wait_for_timeout(1800)

    scroll_to(page, frame.locator("table.ranking"))
    page.wait_for_timeout(500)
    move_to(page, frame.locator("#ranking-body tr[data-area]").first, 600)
    page.wait_for_timeout(1800)
    scroll_to(page, frame.locator("#rain"))
    page.wait_for_timeout(400)
    click(page, frame.locator("#reset-weather"), 1.2)
    wait_until(page, lambda: frame.locator("#rain-value").inner_text().startswith("0"), 8, "reset")
    page.wait_for_timeout(1200)


def scene_area(page: Page, medium_area: int) -> None:
    show_frame(page, "/dashboard", "desktop")
    frame = app_frame(page)
    frame.locator("#ranking-body tr[data-area]").first.wait_for(timeout=20000)
    set_caption(page, "Recommended fixes, costs, and value")
    page.wait_for_timeout(700)
    scroll_to(page, frame.locator("table.ranking"))
    page.wait_for_timeout(700)

    krishan = frame.locator('tr[data-area="34"]')
    move_to(page, krishan.locator(".fix-cell"), 650)
    page.wait_for_timeout(1700)

    hayatabad = frame.locator('tr[data-area="23"]')
    scroll_to(page, hayatabad)
    page.wait_for_timeout(650)
    move_to(page, hayatabad.locator(".action-cell"), 650)
    page.wait_for_timeout(1900)

    medium = frame.locator(f'tr[data-area="{medium_area}"]')
    scroll_to(page, medium)
    page.wait_for_timeout(500)
    click(page, medium, 0.8)
    page.wait_for_timeout(700)
    move_to(page, medium.locator("td:nth-child(11)"), 600)
    page.wait_for_timeout(1300)

    scroll_to(page, frame.locator("#detail-sub"))
    page.wait_for_timeout(650)
    move_to(page, frame.locator("#detail-sub"), 650)
    page.wait_for_timeout(2200)


def scene_fix(page: Page) -> None:
    ranking = api("/api/dashboard")["ranking"]
    fixed_ids = {fix["area_id"] for fix in api("/api/fixes")}
    medium_area = next(
        row["area_id"] for row in ranking if row["tier"] == "medium" and row["area_id"] not in fixed_ids
    )
    show_frame(page, "/dashboard", "desktop")
    frame = app_frame(page)
    frame.locator("#ranking-body tr[data-area]").first.wait_for(timeout=20000)
    set_caption(page, "Fixes are tracked and evaluated")
    page.wait_for_timeout(700)

    row = frame.locator(f'tr[data-area="{medium_area}"]')
    scroll_to(page, row)
    page.wait_for_timeout(500)
    click(page, row.locator("button[data-fix]"), 1.0)
    wait_until(page, lambda: row.locator(".fix-state").count() > 0, 15, "fix to be recorded")
    page.wait_for_timeout(600)

    scroll_to(page, frame.locator("#detail-sub"))
    page.wait_for_timeout(600)
    move_to(page, frame.locator("#detail-sub"), 600)
    page.wait_for_timeout(1000)
    click(page, frame.locator("#fast-forward-btn"), 0.6)
    wait_until(
        page,
        lambda: frame.locator("#detail-verdict").inner_text().strip() in ("Effective", "Needs review"),
        30000,
        "before/after verdict",
    )
    scroll_to(page, frame.locator("#chart-wrap"))
    page.wait_for_timeout(650)
    move_to(page, frame.locator("#before-after-chart"), 700)
    page.wait_for_timeout(2400)


def scene_alerts_model(page: Page) -> None:
    show_frame(page, "/dashboard", "desktop")
    frame = app_frame(page)
    frame.locator("#ranking-body tr[data-area]").first.wait_for(timeout=20000)
    set_caption(page, "Alerts and model health")
    scroll_to(page, frame.locator("#alert-list"))
    page.wait_for_timeout(900)
    move_to(page, frame.locator("#alert-list .sms").first, 700)
    page.wait_for_timeout(1800)
    move_to(page, frame.locator("#model-stats"), 700)
    page.wait_for_timeout(2200)
    expect(frame.locator("#stat-auc")).not_to_have_text("—", timeout=5000)

    set_caption(page, "All data is synthetic")
    stage(page, "([a,b,c]) => window.__demo.closing(a,b,c)", [
        "Grid Alert",
        "Continuous pipeline: reports in, predictions out, fixes tracked",
        "All data is synthetic",
    ])
    page.wait_for_timeout(3600)
