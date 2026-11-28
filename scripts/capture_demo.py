"""Record a real hosted or keyless desk run and export its matching receipts."""

import argparse
import json
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from rebook.__main__ import export_run
from rebook.agent import Coordinator
from rebook.receipts import verify_certificate
from rebook.web import DeskServer, receipt


def subtitle_time(seconds):
    milliseconds = round(max(0, seconds) * 1000)
    minutes, left = divmod(milliseconds, 60000)
    sec, ms = divmod(left, 1000)
    return f"00:{minutes:02d}:{sec:02d},{ms:03d}"


def write_captions(marks, path):
    text = "\n".join(
        f"{i + 1}\n{subtitle_time(start)} --> {subtitle_time(end - .03)}\n{words}\n"
        for i, ((start, words), (end, _)) in enumerate(zip(marks, marks[1:]))
    )
    path.write_text(text, encoding="utf-8")


def verify_browser(page):
    page.get_by_role("button", name="Verify receipt").click()
    expect(page.locator("#verification")).to_contain_text("Verified:")


def start_run(page, name):
    with page.expect_response(lambda response: response.request.method == "POST" and response.url.endswith("/api/run")) as accepted:
        page.get_by_role("button", name=name).click()
    response = accepted.value
    assert response.status == 202, response.text()
    run_id = response.json()["id"]
    expect(page.locator("#run-tag")).to_have_text(f"Run {run_id[:10]}")
    return run_id


def current_run(desk, run_id, scenario, state):
    run = desk.store.run(run_id)
    assert (run["scenario"], run["state"]) == (scenario, state), (run["scenario"], run["reason"])
    artifacts = [desk.store.artifact(run["id"], name) for name in ("invite", "reply")]
    assert verify_certificate(receipt(run), run["events"], *artifacts)
    return run


def record(page, desk, address, engine, started):
    marks = []

    def tell(words, seconds=0):
        marks.append((time.monotonic() - started, words))
        if seconds:
            page.wait_for_timeout(seconds * 1000)

    page.goto(address, wait_until="networkidle")
    expect(page.locator(".cal-row")).to_have_count(4)
    if engine == "hosted":
        page.locator(".engine-options summary").click()
        page.locator("#engine").select_option("hosted")
        page.locator(".engine-options summary").click()
    marks.append((0.0, 'Rebook | “Can we move this?”\nOne email. Two calendars. One verified update.'))
    page.wait_for_timeout(5500)
    tell("Maya gives two afternoon windows in London.\nThe original meeting still sits at 16:00 Tuesday.", 5.2)

    tell("One trigger starts the whole job. Watch the live log.\nNo human input until the receipt is ready.")
    run_id = start_run(page, "Run collision demo")
    expect(page.locator("#result-state")).to_have_text("Calendar updated", timeout=27000)
    collision = current_run(desk, run_id, "collision", "complete")
    assert collision["output"]["after"]["start"] == "2026-12-01T15:30:00Z"
    assert collision["output"]["after"]["outbox_count"] == 1
    page.locator("#timeline").evaluate("el => { const row = el.querySelector('[data-kind=COLLISION]'); el.scrollTop += row.getBoundingClientRect().top - el.getBoundingClientRect().top - 28; }")
    tell("15:00 became busy after selection. The write gate blocked it.\nRebook re-read availability and booked 15:30 instead.", 7)
    page.get_by_text("Read the sandbox reply", exact=True).click()
    verify_browser(page)
    tell("The new invite keeps the original UID. The reply quotes both local times.\nVerify receipt replays the slot checks and validates the actual files.", 8)

    if engine == "hosted":
        page.locator(".engine-options summary").click()
        page.locator("#engine").select_option("rules")
        page.locator(".engine-options summary").click()
    page.get_by_role("link", name="Test lab", exact=True).click()
    page.locator("#busy-until").select_option("17:00")
    tell("What if Maya is busy through 17:00 on Tuesday?\nChange one input in an isolated copy of the calendar.", 5)
    run_id = start_run(page, "Run changed calendar")
    expect(page.locator("#result-state")).to_have_text("Calendar updated", timeout=27000)
    mutated = current_run(desk, run_id, "desk", "complete")
    assert mutated["output"]["after"]["start"] == "2026-12-02T15:00:00Z"
    tell("Same request, different calendars: Wednesday at 15:00.\nNo change to the main desk.", 6)

    page.get_by_role("link", name="Test lab", exact=True).click()
    tell("Separate stop drill. A read-only calendar tool has a six-second delay.\nStop while the tool is pending.", 4)
    run_id = start_run(page, "Start stop drill")
    expect(page.locator('[data-kind="TOOL_WAIT"]')).to_contain_text("Tool pending")
    page.wait_for_timeout(900)
    page.get_by_role("button", name="Stop run").click()
    expect(page.locator("#result-state")).to_have_text("Stopped")
    stopped = current_run(desk, run_id, "stop", "stopped")
    outcome = stopped["output"]
    assert outcome["pending_tool_canceled"] and outcome["before"] == outcome["after"]
    assert outcome["stop_ms"] < 1000
    tell(f"Stopped in {outcome['stop_ms']} ms. The tool did not complete.\nCalendar version 0. Zero new outbox messages.", 7)
    assert desk.store.run(stopped["id"]) == stopped
    verify_browser(page)
    tell("Rebook · Agentware 2026 / Inbox & Calendar\nTry: python -m rebook serve · No account needed for the sandbox.", 6)
    marks.append((time.monotonic() - started, ""))
    return marks, {"demo-collision": collision, "demo-counterfactual": mutated, "demo-stop": stopped}


def capture(output, traces, engine):
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rebook-demo-") as tmp:
        tmp = Path(tmp)
        desk = Coordinator(tmp / "recording.sqlite3")
        with DeskServer(0, desk) as server, sync_playwright() as playwright:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                browser = playwright.chromium.launch()
                context = browser.new_context(viewport={"width": 1360, "height": 900}, device_scale_factor=1,
                                              record_video_dir=str(tmp), record_video_size={"width": 1360, "height": 900},
                                              reduced_motion="reduce")
                started = time.monotonic()
                page = context.new_page()
                video = page.video
                marks, runs = record(page, desk, f"http://127.0.0.1:{server.server_port}", engine, started)
                context.close()
                video.save_as(str(tmp / "browser.webm"))
                browser.close()
            finally:
                server.shutdown()
                thread.join()
                desk.close()
        write_captions(marks, tmp / "captions.srt")
        # Caption band below the real capture; no inserted frames within a run.
        style = "FontName=Segoe UI,FontSize=10,Alignment=2,MarginV=3,PrimaryColour=&H00FDF9EF,OutlineColour=&H004A2A22,Outline=1,Shadow=0"
        video_filter = f"pad=iw:ih+84:0:0:color=0x252d50,subtitles=captions.srt:force_style='{style}'"
        subprocess.run(["ffmpeg", "-n", "-loglevel", "error", "-i", "browser.webm", "-vf", video_filter,
                        "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                        str((output / "rebook-demo.mp4").resolve())], cwd=tmp, check=True)
        (output / "rebook-demo.srt").write_bytes((tmp / "captions.srt").read_bytes())
        for name, run in runs.items():
            export_run(desk.store, run, traces / name)
        print(json.dumps({name: {"id": run["id"], "engine": run["engine"], "state": run["state"],
                                 "stop_ms": run["output"].get("stop_ms")} for name, run in runs.items()}, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=Path("demo"))
    cli.add_argument("--traces", type=Path, default=Path("traces"))
    cli.add_argument("--engine", choices=("hosted", "rules"), default="rules")
    args = cli.parse_args()
    capture(args.output, args.traces, args.engine)
