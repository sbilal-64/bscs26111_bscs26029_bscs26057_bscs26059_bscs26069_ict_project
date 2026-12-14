"""Record the silent 90-120 second Grid Alert demo video.

Run from the repository root with system Python (Playwright is installed there):

    python3 scripts/make_demo.py

The script resets the synthetic database, starts its own app server, records
each scene in headless Chromium, joins the scenes with ffmpeg crossfades, stops
the server and resets the data again. Use --use-running-server while iterating.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

try:
    from playwright.sync_api import Browser, Page, sync_playwright
except ImportError as error:
    raise SystemExit(
        "Playwright is required for the demo recorder. Install it outside the app "
        "environment with: python3 -m pip install --user playwright && "
        "python3 -m playwright install chromium"
    ) from error

from demo_scenes import (
    BASE_URL,
    api,
    app_ready,
    prepare_demo_state,
    scene_alerts_model,
    scene_area,
    scene_dashboard,
    scene_fix,
    scene_problem,
    scene_report,
    scene_storm,
    scene_title,
)

ROOT = Path(__file__).resolve().parent.parent
VENV_PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
STAGE_ROUTE = BASE_URL + "/__demo_stage"
STAGE_HTML = (ROOT / "scripts" / "demo_stage.html").read_text(encoding="utf-8")
OUTPUT = ROOT / "demo" / "demo.mp4"
FPS = 30
WIDTH, HEIGHT = 1920, 1080
CROSSFADE = 0.5

SCENES = [
    ("01_title", 2.5),
    ("02_problem", 3.0),
    ("03_report", 24.0),
    ("04_dashboard", 18.0),
    ("05_storm", 20.0),
    ("06_area", 16.0),
    ("07_fix", 20.0),
    ("08_alerts_model_closing", 13.0),
]

GEOLOCATION_STUB = """
Object.defineProperty(navigator, 'geolocation', {
  configurable: true,
  value: { getCurrentPosition: (_ok, fail) => setTimeout(
    () => fail({code: 1, message: 'User denied Geolocation'}), 500) }
});
"""


def wait_for_app(timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if app_ready():
            return
        time.sleep(1)
    raise RuntimeError("The app did not become ready on port 8000")


def reset_data() -> None:
    subprocess.run([str(VENV_PYTHON), "-m", "app.datagen"], cwd=ROOT, check=True)


def format_duration(seconds: float) -> str:
    minutes, rest = divmod(seconds, 60)
    return f"{int(minutes)}:{rest:05.2f}"


def ffprobe_duration(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(json.loads(result.stdout)["format"]["duration"])


def normalize_clip(source: Path, target: Path, duration: float) -> None:
    filters = (
        f"fps={FPS},trim=start=0.6:duration={duration},setpts=PTS-STARTPTS,"
        f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
        f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=0xeef1f5,"
        "tpad=stop_mode=clone:stop_duration=3,setsar=1,format=yuv420p,"
        f"trim=duration={duration},setpts=PTS-STARTPTS"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(source), "-vf", filters,
         "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-r", str(FPS), str(target)],
        check=True,
    )


def join_clips(clips: list[Path], durations: list[float], target: Path) -> None:
    command = ["ffmpeg", "-y", "-loglevel", "error"]
    for clip in clips:
        command += ["-i", str(clip)]
    filters = [f"[{i}:v]fps={FPS},format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS[v{i}]"
               for i in range(len(clips))]
    current = "v0"
    total = durations[0]
    for index in range(1, len(clips)):
        offset = total - CROSSFADE
        label = f"x{index}"
        filters.append(
            f"[{current}][v{index}]xfade=transition=fade:duration={CROSSFADE}:"
            f"offset={offset:.3f}[{label}]"
        )
        current = label
        total += durations[index] - CROSSFADE
    filters.append(f"[{current}]format=yuv420p[out]")
    command += ["-filter_complex", ";".join(filters), "-map", "[out]", "-an", "-r", str(FPS),
                "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(target)]
    subprocess.run(command, check=True)
    actual = ffprobe_duration(target)
    print(f"Joined video: {format_duration(actual)}")
    if not 90 <= actual <= 120:
        raise RuntimeError(f"Final video is {actual:.1f}s, outside the 90-120s requirement")


def record_scene(
    browser: Browser,
    work: Path,
    name: str,
    duration: float,
    action: Callable[[Page], None],
) -> Path:
    clip_dir = work / name
    clip_dir.mkdir(parents=True, exist_ok=True)
    context = browser.new_context(
        viewport={"width": WIDTH, "height": HEIGHT},
        record_video_dir=str(clip_dir),
        record_video_size={"width": WIDTH, "height": HEIGHT},
        device_scale_factor=1,
        locale="en-US",
        color_scheme="light",
        reduced_motion="no-preference",
    )
    context.add_init_script(GEOLOCATION_STUB)
    page = context.new_page()
    page.set_default_timeout(20000)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route(
        "**/__demo_stage",
        lambda route: route.fulfill(status=200, content_type="text/html", body=STAGE_HTML),
    )
    page.goto(STAGE_ROUTE, wait_until="domcontentloaded")
    page.wait_for_selector("#caption")
    started = time.monotonic()
    action(page)
    elapsed = time.monotonic() - started
    if elapsed < duration + 0.9:
        page.wait_for_timeout(int((duration + 0.9 - elapsed) * 1000))
    if errors:
        raise RuntimeError(f"{name} raised page errors: {errors}")
    video = page.video
    context.close()
    raw = Path(video.path()) if video else clip_dir / "missing.webm"
    target = work / f"{name}.mp4"
    normalize_clip(raw, target, duration)
    print(f"Recorded {name}: {ffprobe_duration(raw):.1f}s raw -> {duration:.1f}s")
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--use-running-server", action="store_true",
                        help="Record against an already-running server and leave its data alone")
    parser.add_argument("--keep-work", action="store_true", help="Keep raw clips for inspection")
    args = parser.parse_args()

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise SystemExit("ffmpeg and ffprobe are required for the MP4 demo")
    if not VENV_PYTHON.exists():
        raise SystemExit(f"Project virtual environment not found at {VENV_PYTHON}")
    if app_ready() and not args.use_running_server:
        raise SystemExit("Port 8000 is already serving. Stop that server before recording.")

    server: subprocess.Popen[bytes] | None = None
    work = Path(tempfile.mkdtemp(prefix="grid-alert-demo-"))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    try:
        if not args.use_running_server:
            reset_data()
            server = subprocess.Popen(
                [str(VENV_PYTHON), "run.py"], cwd=ROOT,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            wait_for_app()

        report_area, second_area, medium_one = prepare_demo_state()
        areas = {row["area_id"]: row for row in api("/api/areas")}
        print("Prepared demo state; recording scenes")

        clips: list[Path] = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                scenes = [
                    ("01_title", scene_title),
                    ("02_problem", scene_problem),
                    ("03_report", lambda page: scene_report(page, "Kot Lakhpat")),
                    ("04_dashboard", lambda page: scene_dashboard(page, areas[second_area])),
                    ("05_storm", scene_storm),
                    ("06_area", lambda page: scene_area(page, medium_one)),
                    ("07_fix", scene_fix),
                    ("08_alerts_model_closing", scene_alerts_model),
                ]
                for (name, duration), (_, action) in zip(SCENES, scenes):
                    clips.append(record_scene(browser, work, name, duration, action))
            finally:
                browser.close()

        join_clips(clips, [duration for _, duration in SCENES], OUTPUT)
        print(f"Created {OUTPUT} ({format_duration(ffprobe_duration(OUTPUT))})")
    finally:
        if server is not None:
            server.terminate()
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
            reset_data()
            print("Stopped server and reset synthetic data")
        if args.keep_work:
            print(f"Raw clips kept in {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
