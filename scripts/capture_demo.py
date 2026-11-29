"""Record a real hosted or keyless desk run and export its matching receipts."""

import argparse
import json
import subprocess
import tempfile
import threading
import time
from email import policy
from email.parser import BytesParser
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from playwright.sync_api import expect, sync_playwright

from rebook.__main__ import accept_incoming, export_run, inbox_root
from rebook.agent import Coordinator
from rebook.domain import sample_mail
from rebook.receipts import calendar_time, verify_certificate
from rebook.web import DeskServer, receipt
from scripts.inbox_proof import deliver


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


def upload_proof(page, data, name, expected):
    page.locator("#proof-file").set_input_files({"name": name, "mimeType": "application/zip", "buffer": data})
    expect(page.locator("#verification")).to_contain_text(expected)
    page.locator("#verification").scroll_into_view_if_needed()


def edit_invite(data, booked, stolen):
    old = f"DTSTART:{calendar_time(booked)}".encode()
    replacement = f"DTSTART:{calendar_time(stolen)}".encode()
    result = BytesIO()
    with ZipFile(BytesIO(data)) as original, ZipFile(result, "w", compression=ZIP_DEFLATED) as forged:
        for filename in original.namelist():
            content = original.read(filename)
            if filename == "updated-invite.ics":
                assert old in content
                content = content.replace(old, replacement, 1)
            forged.writestr(filename, content)
    return result.getvalue()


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


def record_chat(page, desk, tell):
    page.evaluate("scrollTo(0, 0)")
    composer = page.get_by_role("textbox", name="Scheduling message")
    send = page.get_by_role("button", name="Send", exact=True)
    latest = page.locator(".chat-assistant").last
    composer.fill("Book a 30-minute Design review on Wednesday")
    tell("Try your own words in Scheduling chat.\nThis request leaves out the time.", 4)
    send.click()
    expect(latest).to_contain_text("What time works?")
    tell("Rebook asks for one missing detail and remembers the day and length.", 4)
    composer.fill("Between 2 and 5 pm London time")
    with page.expect_response(lambda response: response.request.method == "POST" and response.url.endswith("/api/chat")) as accepted:
        send.click()
    run_id = accepted.value.json()["run"]
    expect(latest).to_contain_text("Meeting booked")
    booking = current_run(desk, run_id, "chat", "complete")
    assert booking["output"]["event"]["start"] == "2026-12-02T15:00:00Z"
    assert booking["output"]["after"]["outbox_count"] == 1
    expect(page.locator("#meeting-title")).to_have_text("Design review")
    tell("The new meeting is saved at 15:00.\nThe chat links to the same audit and invitation as an inbox run.", 5)

    with page.expect_download() as sample:
        page.get_by_role("link", name="Download editable .eml").click()
    header = sample.value.path().read_bytes().split(b"\r\n\r\n", 1)[0]
    edited = header + b"\r\n\r\nPlease move our Studio check-in to Wednesday from 15:00 to 15:30 London time.\r\n"
    tell("Now edit the sample email to request the time chat just booked.\nImport it and check whether both channels see the same calendar.", 5)
    with page.expect_response(lambda response: response.request.method == "POST" and response.url.endswith("/api/inbox")) as accepted:
        page.locator("#import-file").set_input_files({"name": "judge-reschedule.eml", "mimeType": "message/rfc822", "buffer": edited})
    run_id = accepted.value.json()["id"]
    expect(page.locator("#result-state")).to_have_text("Needs review")
    conflict = current_run(desk, run_id, "import", "review")
    assert conflict["reason"] == "NO_SHARED_SLOT"
    assert conflict["output"]["before"] == conflict["output"]["after"]
    page.locator("#result-title").scroll_into_view_if_needed()
    tell("The edited email cannot double-book that time.\nThe calendar and outbox stay unchanged in this run.", 5)
    return {"chat-demo-booking": booking, "chat-demo-email-conflict": conflict}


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
    page.wait_for_timeout(3500)
    tell("Maya gives two afternoon windows in London.\nThe original meeting still sits at 16:00 Tuesday.", 4.5)

    tell("One trigger starts the whole job. Watch the live log.\nNo human input until the receipt is ready.")
    run_id = start_run(page, "Run collision demo")
    expect(page.locator("#result-state")).to_have_text("Calendar updated", timeout=27000)
    collision = current_run(desk, run_id, "collision", "complete")
    assert collision["output"]["after"]["start"] == "2026-12-01T15:30:00Z"
    assert collision["output"]["after"]["outbox_count"] == 1
    hosted = any(e["kind"] == "INTENT" and e["data"]["accepted"] for e in collision["events"])
    fallback = any(e["kind"] == "INTENT_FALLBACK" for e in collision["events"])
    if engine == "hosted":
        assert hosted or fallback, "The hosted path did not record a verdict or a fallback."
    clash = next(event["data"] for event in collision["events"] if event["kind"] == "COLLISION")
    assert clash["writer_pid"] != collision["events"][0]["data"]["agent_pid"]
    page.locator("#timeline").evaluate("el => { const row = el.querySelector('[data-kind=COLLISION]'); el.scrollTop += row.getBoundingClientRect().top - el.getBoundingClientRect().top - 28; }")
    tell("A second process booked 15:00 after Rebook selected it.\nThe write gate blocked the stale slot. Rebook found 15:30.", 4)
    page.locator(".slot.stale").click()
    expect(page.locator("#slot-title")).to_contain_text("Slot taken")
    tell("Select the blocked slot to inspect its time and why it was rejected.\nThe calendar still shows the previous and updated meeting times.", 5)
    page.get_by_role("button", name="Close slot details").click()
    if fallback:
        tell("The hosted tool was unavailable. Rebook continued because\nthe message independently passed the offline intent rules.", 5)
    page.get_by_text("Read the sandbox reply", exact=True).click()
    verify_browser(page)
    tell("The new invite keeps the original UID. The reply quotes both local times.\nVerify receipt replays the slot checks and validates the actual files.", 8)
    with page.expect_download() as download:
        page.get_by_role("link", name="Download proof ZIP").click()
    proof = download.value.path().read_bytes()
    upload_proof(page, proof, "original.zip", "Proof ZIP verified")
    tell("Download the proof and check it without using the run's database.\nThe original invite and reply match the receipt.", 5)
    altered = edit_invite(proof, collision["output"]["after"]["start"], clash["start"])
    upload_proof(page, altered, "time-edited.zip", "Proof ZIP failed verification")
    tell("Change just DTSTART in the exported invite back to 15:00.\nThe verifier rejects the edited evidence.", 7)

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
    together = record_chat(page, desk, tell)
    tell("Rebook · Agentware 2026 / Inbox & Calendar\nTry your own words or an edited email at the desk.", 5)
    marks.append((time.monotonic() - started, ""))
    return marks, {"chat-demo-collision": collision, "chat-demo-counterfactual": mutated, "chat-demo-stop": stopped, **together}


def record_inbox(page, desk, address, inbox, started):
    marks = [(0.0, "Rebook · Inbox & Calendar\nMaya asks to move the check-in to Tuesday at 2:30 pm. That slot is busy.")]

    def tell(words, seconds=0):
        marks.append((time.monotonic() - started, words))
        if seconds:
            page.wait_for_timeout(seconds * 1000)

    def active_run(state):
        expect(page.locator("#result-state")).to_have_text({"proposed": "Times proposed", "complete": "Calendar updated"}[state])
        run = desk.store.run(desk.store.latest()[0]["id"])
        expect(page.locator("#run-tag")).to_have_text(f"Run {run['id'][:10]}")
        assert run["events"][0]["data"]["watched"] is True
        return current_run(desk, run["id"], "import", state)

    page.goto(address, wait_until="networkidle")
    expect(page.locator("#watch-status")).to_contain_text("Watching the inbox")
    page.wait_for_timeout(3800)
    page.locator("#calendar-board").scroll_into_view_if_needed()
    tell("A test sender delivers an .eml to the watched folder.\nRebook starts on its own: nobody clicks Import or Run.")
    deliver(inbox, "01-busy-slot", Path("examples/busy-slot.eml").read_bytes())
    offer = active_run("proposed")
    assert offer["reason"] == "ALTERNATIVES_OFFERED" and offer["output"]["after"]["outbox_count"] == 1
    assert offer["event"]["version"] == 0
    page.locator("#result-title").scroll_into_view_if_needed()
    tell("Three alternatives go into one sandbox reply.\nThe original 16:00 meeting stays put.", 5)
    verify_browser(page)
    with page.expect_download() as downloaded:
        page.locator(".individual-files summary").click()
        page.get_by_role("link", name="Offer .eml").click()
    outbound = downloaded.value.path().read_bytes()
    assert outbound == desk.store.artifact(offer["id"], "reply")
    parent = str(BytesParser(policy=policy.default).parsebytes(outbound)["Message-ID"])
    page.locator(".individual-files summary").click()
    tell("The offer has its own Message-ID and a verifiable receipt.\nThe test sender replies to that exact message: ‘Option 2.’", 5)

    page.locator("#calendar-board").scroll_into_view_if_needed()
    tell("The reply lands in the watched inbox.\nRebook checks the sender, meeting version, and both calendars again.")
    deliver(inbox, "02-choice", sample_mail(body="Option 2.", mid="<filmed-choice@rebook.test>", thread=parent))
    chosen = active_run("complete")
    assert chosen["output"]["after"]["start"] == "2026-12-01T15:30:00Z"
    assert chosen["output"]["after"]["outbox_count"] == 2 and chosen["output"]["offer_parent"] == parent
    tell("Option 2 is still free. The meeting moves from 16:00 to 15:30 London.\nSame invite UID, one updated invite and confirmation.", 5)
    page.get_by_text("Read the sandbox reply", exact=True).click()
    verify_browser(page)
    with page.expect_download() as downloaded:
        page.get_by_role("link", name="Download proof ZIP").click()
    proof = downloaded.value.path().read_bytes()
    upload_proof(page, proof, "original.zip", "Proof ZIP verified")
    tell("Download the receipt, trace, reply and calendar file together.\nThe proof verifies independently of the workspace database.", 5)
    altered = edit_invite(proof, chosen["output"]["after"]["start"], chosen["output"]["before"]["start"])
    upload_proof(page, altered, "time-edited.zip", "Proof ZIP failed verification")
    tell("Change only the invite’s start time. Verification fails.", 5)

    page.get_by_role("link", name="Meeting desk", exact=True).click()
    tell("Separate challenge: another calendar process takes the first slot\nafter Rebook selects it but before the write.")
    run_id = start_run(page, "Run collision demo")
    expect(page.locator("#result-state")).to_have_text("Calendar updated")
    collision = current_run(desk, run_id, "collision", "complete")
    clash = next(event["data"] for event in collision["events"] if event["kind"] == "COLLISION")
    assert clash["writer_pid"] != collision["events"][0]["data"]["agent_pid"]
    page.locator(".slot.stale").click()
    expect(page.locator("#slot-title")).to_contain_text("Slot taken")
    tell("The transaction rejects 15:00. Rebook finds 15:30\nand writes just one update in this isolated run.", 6)

    page.get_by_role("link", name="Test lab", exact=True).click()
    tell("Stop drill: a real calendar read is pending.\nPress Stop before it can return.", 3)
    run_id = start_run(page, "Start stop drill")
    expect(page.locator('[data-kind="TOOL_WAIT"]')).to_contain_text("Tool pending")
    page.wait_for_timeout(750)
    page.get_by_role("button", name="Stop run").click()
    expect(page.locator("#result-state")).to_have_text("Stopped")
    stopped = current_run(desk, run_id, "stop", "stopped")
    outcome = stopped["output"]
    assert outcome["pending_tool_canceled"] and outcome["before"] == outcome["after"]
    page.locator("#result-title").scroll_into_view_if_needed()
    tell(f"Pending reader canceled. Stop receipt: {outcome['stop_ms']} ms.\nThis run changed neither calendar nor outbox; the inbox is paused.", 6)
    tell("Run it yourself: python -m scripts.inbox_proof\nLocal sandbox · $0 · no account or API key", 5)
    marks.append((time.monotonic() - started, ""))
    return marks, {"offer": offer, "chosen": chosen, "collision": collision, "stop": stopped}


def capture(output, traces, engine, *, watched=False):
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rebook-demo-") as tmp:
        tmp = Path(tmp)
        desk = Coordinator(tmp / "recording.sqlite3")
        inbox = tmp / "incoming"
        inbox.mkdir()
        root = inbox_root(inbox) if watched else None
        scan = (lambda: accept_incoming(desk, root, observe=True)) if root else None
        with DeskServer(0, desk, scan_inbox=scan) as server, sync_playwright() as playwright:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                browser = playwright.chromium.launch()
                context = browser.new_context(viewport={"width": 1440, "height": 940}, device_scale_factor=1,
                                              record_video_dir=str(tmp), record_video_size={"width": 1440, "height": 940},
                                              reduced_motion="reduce")
                started = time.monotonic()
                page = context.new_page()
                video = page.video
                address = f"http://127.0.0.1:{server.server_port}"
                marks, runs = record_inbox(page, desk, address, inbox, started) if watched else record(page, desk, address, engine, started)
                context.close()
                video.save_as(str(tmp / "browser.webm"))
                browser.close()
            finally:
                server.shutdown()
                thread.join()
                desk.close()
        write_captions(marks, tmp / "captions.srt")
        # Caption band below the real capture; no inserted frames within a run.
        style = "FontName=Segoe UI,FontSize=10,Alignment=2,MarginV=3,PrimaryColour=&H00F2FAF3,OutlineColour=&H002B3312,Outline=1,Shadow=0"
        video_filter = f"pad=iw:ih+84:0:0:color=0x173b32,subtitles=captions.srt:force_style='{style}'"
        name = "rebook-inbox-demo" if watched else "rebook-chat-demo"
        subprocess.run(["ffmpeg", "-n", "-loglevel", "error", "-i", "browser.webm", "-vf", video_filter,
                         "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                         str((output / f"{name}.mp4").resolve())], cwd=tmp, check=True)
        (output / f"{name}.srt").write_bytes((tmp / "captions.srt").read_bytes())
        for label, run in runs.items():
            export_run(desk.store, run, traces / label)
        print(json.dumps({name: {"id": run["id"], "engine": run["engine"], "state": run["state"],
                                  "stop_ms": run["output"].get("stop_ms"),
                                  "hosted_verdict": any(event["kind"] == "INTENT" for event in run["events"])}
                          for name, run in runs.items()}, indent=2))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=Path("demo"))
    cli.add_argument("--traces", type=Path, default=Path("traces"))
    cli.add_argument("--engine", choices=("hosted", "rules"), default="rules")
    cli.add_argument("--inbox", action="store_true", help="record the keyless watched offer and reply flow")
    args = cli.parse_args()
    if args.inbox and args.engine != "rules":
        cli.error("Watched messages use offline rules")
    capture(args.output, args.traces, args.engine, watched=args.inbox)
