"""Exercise the local desk in Chromium. Optional: save previews or run axe-core."""

import argparse
import json
import tempfile
import threading
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

from rebook.__main__ import accept_incoming, inbox_root
from rebook.agent import Coordinator
from rebook.profile import load_profile
from rebook.web import DeskServer
from scripts.capture_demo import edit_invite, upload_proof


@contextmanager
def desk(coordinator, watch=None):
    root = inbox_root(watch) if watch else None
    scan = (lambda: accept_incoming(coordinator, root, observe=True)) if root else None
    with DeskServer(0, coordinator, scan_inbox=scan) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()
            coordinator.close()


def assert_fits(page):
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth"), f"Overflow: {page.url} {page.viewport_size}"


def inspect(page, name, captures, axe):
    assert_fits(page)
    if captures:
        page.screenshot(path=captures / f"{name}.png", full_page=True, animations="disabled")
    if axe:
        violations = page.evaluate("""async () => (await axe.run({runOnly: {type: 'tag', values: [
          'wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'best-practice'
        ]}})).violations.map(({id, nodes}) => [id, nodes.map(node => [node.target, node.failureSummary])])""")
        assert not violations, f"{name}: {json.dumps(violations)}"


def check_flow(context, address, captures, axe):
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto(address, wait_until="networkidle")
    expect(page.get_by_role("button", name="Process request")).to_be_enabled()
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="Skip to meeting desk")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#main-content")).to_be_focused()
    inspect(page, "desktop", captures, axe)

    page.locator(".engine-options summary").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#engine")).to_be_visible()
    page.locator("#engine").focus()
    page.keyboard.press("Escape")
    expect(page.locator("#engine")).to_be_hidden()
    expect(page.locator(".engine-options summary")).to_be_focused()

    page.get_by_role("button", name="Run collision demo").click()
    expect(page.locator("#result-state")).to_have_text("Calendar updated", timeout=12_000)
    original = page.locator("#run-tag").inner_text()
    expect(page.locator(".slot.stale")).to_have_count(1)
    expect(page.locator(".slot.previous")).to_have_count(2)
    page.locator(".slot.stale").click()
    expect(page.locator("#slot-title")).to_contain_text("Slot taken")
    expect(page.locator("#slot-detail")).to_contain_text("15:00")
    page.get_by_role("button", name="New York", exact=True).click()
    expect(page.locator("#slot-detail")).to_contain_text("10:00")
    page.get_by_role("button", name="Close slot details").click()
    expect(page.locator("#slot-inspection")).to_be_hidden()
    expect(page.locator(".slot.stale")).to_be_focused()
    page.get_by_role("button", name="London", exact=True).click()
    page.locator("#decisions summary").click()
    expect(page.get_by_role("table")).to_be_visible()
    assert page.get_by_role("table").get_by_role("row").count() > 5
    inspect(page, "candidate-table", None, axe)
    page.locator("#decisions summary").click()

    page.get_by_text("Read the sandbox reply", exact=True).click()
    expect(page.locator(".reply-body")).to_contain_text("15:30")
    page.get_by_role("button", name="Verify receipt").click()
    expect(page.locator("#verification")).to_contain_text("Verified:")
    with page.expect_download() as capture:
        page.get_by_role("link", name="Download proof ZIP").click()
    proof = capture.value.path().read_bytes()
    upload_proof(page, proof, "original.zip", "Proof ZIP verified")
    with ZipFile(BytesIO(proof)) as archive:
        receipt = json.loads(archive.read("receipt.json"))
    altered = edit_invite(proof, receipt["outcome"]["after"]["start"], "2026-12-01T15:00:00Z")
    upload_proof(page, altered, "changed.zip", "Proof ZIP failed")
    page.get_by_role("button", name="Verify receipt").click()
    expect(page.locator("#verification")).to_contain_text("Verified:")
    page.get_by_text("Read the sandbox reply", exact=True).click()
    page.evaluate("scrollTo(0, 0)")
    inspect(page, "completed", captures, axe)
    page.locator(".individual-files summary").click()
    expect(page.get_by_role("link", name="Invite .ics")).to_be_visible()

    page.get_by_role("link", name="Test lab", exact=True).click()
    expect(page.get_by_role("heading", name="Test lab", exact=True)).to_be_focused()
    inspect(page, "test-lab", captures, axe)
    page.locator("#busy-until").select_option("17:00")
    page.get_by_role("button", name="Run changed calendar").click()
    expect(page.locator("#run-tag")).not_to_have_text(original)
    expect(page.locator("#result-state")).to_have_text("Calendar updated")
    expect(page.locator("#meeting-time")).to_contain_text("Wed")

    page.get_by_role("link", name="Test lab", exact=True).click()
    page.get_by_role("button", name="Start stop drill").click()
    expect(page.locator('[data-kind="TOOL_WAIT"]')).to_be_visible()
    page.get_by_role("link", name="Run history", exact=True).click()
    page.get_by_role("button", name="Stop run").click()
    expect(page.get_by_role("button", name="Stop run")).to_be_disabled()
    page.locator("#history-filter").select_option("stopped")
    expect(page.locator("#run-history")).to_contain_text("Stopped")
    assert page.url.endswith("#history?outcome=stopped")
    inspect(page, "run-history", captures, axe)
    url = page.locator("#run-history a").get_attribute("href")
    page.locator("#run-history a").click()
    expect(page.locator("#result-content")).to_contain_text("Calendar and outbox unchanged")
    page.reload(wait_until="networkidle")
    assert page.url.endswith(url)
    expect(page.locator("#result-state")).to_have_text("Stopped")
    assert not errors, errors
    page.close()


def check_custom(browser, base):
    inbox = base / "inbox"
    inbox.mkdir()
    profile = load_profile(Path("examples/design-review.json"))
    raw = Path("examples/design-review.eml").read_bytes()
    with desk(Coordinator(base / "custom.db", profile), inbox) as address:
        page = browser.new_page(viewport={"width": 375, "height": 812}, has_touch=True, is_mobile=True)
        page.goto(address, wait_until="networkidle")
        expect(page.locator("#watch-status")).to_contain_text("Watching the inbox")
        expect(page.get_by_role("button", name="Run collision demo")).to_be_hidden()
        expect(page.get_by_role("button", name="Berlin", exact=True)).to_be_visible()
        for name in ("first", "second"):
            staging = base / "arrival.tmp"
            staging.write_bytes(raw.replace(b"<leni-review-move@studio.test>", f"<{name}@studio.test>".encode()))
            staging.rename(inbox / f"{name}.eml")
        expect(page.locator("#run-state")).to_have_text("Running")
        page.get_by_role("button", name="Stop run").tap()
        expect(page.locator("#watch-status")).to_contain_text("Inbox paused")
        page.get_by_role("button", name="Resume inbox").tap()
        expect(page.locator("#result-state")).to_have_text("Calendar updated", timeout=10_000)
        expect(page.locator("#meeting-time")).to_contain_text("16:15")
        page.get_by_role("button", name="Toronto", exact=True).tap()
        expect(page.locator("#meeting-time")).to_contain_text("10:15")
        page.locator("#calendar-board .slot-ledger summary").tap()
        page.locator(".entry-button").first.tap()
        expect(page.locator("#slot-inspection")).to_be_visible()
        composer = page.get_by_role("textbox", name="Scheduling message")
        composer.fill("Book a 30-minute Handoff Thursday at 4 pm Berlin time")
        page.get_by_role("button", name="Send", exact=True).tap()
        expect(page.locator(".chat-assistant").last).to_contain_text("Meeting booked")
        expect(page.locator("#meeting-title")).to_have_text("Handoff")
        assert_fits(page)
        page.close()


def check_chat(context, address, captures, axe):
    page = context.new_page()
    problems = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.goto(address, wait_until="networkidle")
    textarea = page.get_by_role("textbox", name="Scheduling message")
    expect(textarea).to_be_enabled()
    page.get_by_role("button", name="Find a shared opening").click()
    expect(textarea).to_have_value("Find a shared opening Wednesday afternoon")
    expect(textarea).to_be_focused()
    textarea.press("Enter")
    latest = page.locator(".chat-assistant").last
    expect(latest).to_contain_text("Shared openings")
    expect(page.locator("#result-state")).to_have_text("Times proposed")
    expect(page.locator("#calendar-board .cal-row")).to_have_count(4)
    latest.get_by_role("button", name="Choose option 1", exact=False).click()
    expect(latest).to_contain_text("What should I call it?")
    page.reload(wait_until="networkidle")
    expect(latest).to_contain_text("What should I call it?")
    textarea.fill("Product sync")
    page.get_by_role("button", name="Send", exact=True).click()
    expect(latest).to_contain_text("Meeting booked")
    expect(latest).to_contain_text("15:00")
    expect(page.locator("#meeting-title")).to_have_text("Product sync")
    expect(page.locator("#meeting-count")).to_have_text("2 saved meetings")
    inspect(page, "chat-booked", captures, axe)
    link = latest.get_by_role("link", name="Open run receipt")
    link.click()
    expect(page.get_by_role("heading", name="Run receipt")).to_be_focused()
    page.get_by_role("button", name="Verify receipt").click()
    expect(page.locator("#verification")).to_contain_text("Verified:")
    with page.expect_download() as capture:
        page.get_by_role("link", name="Download proof ZIP").click()
    with ZipFile(BytesIO(capture.value.path().read_bytes())) as archive:
        assert b"SUMMARY:Product sync" in archive.read("updated-invite.ics")

    with page.expect_download() as sample:
        page.get_by_role("link", name="Download editable .eml").click()
    raw = sample.value.path().read_bytes()
    assert b"Message-ID: <sample-" in raw
    original = raw.split(b"\r\n\r\n", 1)[0]
    raw = original + b"\r\n\r\nPlease move our Studio check-in to Wednesday from 15:00 to 15:30 London time.\r\n"
    page.locator("#import-file").set_input_files({"name": "judge-reschedule.eml", "mimeType": "message/rfc822", "buffer": raw})
    expect(page.locator("#result-state")).to_have_text("Needs review")
    expect(page.locator("#result-content")).to_contain_text("No opening fits both calendars")
    expect(page.locator("#meeting-count")).to_have_text("2 saved meetings")

    page.locator("#import-file").set_input_files("examples/busy-slot.eml")
    expect(page.locator("#result-state")).to_have_text("Times proposed")
    expect(page.locator("#result-content")).to_contain_text("Offer saved to the sandbox outbox")
    page.get_by_role("button", name="Verify receipt").click()
    expect(page.locator("#verification")).to_contain_text("MIME reply")
    with page.expect_download() as capture:
        page.get_by_role("link", name="Download proof ZIP").click()
    with ZipFile(BytesIO(capture.value.path().read_bytes())) as archive:
        assert set(archive.namelist()) == {"receipt.json", "trace.jsonl", "sandbox-reply.eml"}
    page.locator(".individual-files summary").click()
    expect(page.get_by_role("link", name="Offer .eml")).to_be_visible()
    expect(page.get_by_role("link", name="Invite .ics")).to_have_count(0)
    inspect(page, "email-offer", captures, axe)
    assert not problems, problems
    page.close()


def check_long_profile_and_reconnect(browser, base):
    profile = load_profile(Path("examples/design-review.json"))
    profile["event"]["title"] = "InternationalDesignReviewAndPublicationWorkflow" * 3
    profile["event"]["host"].update(name="Samantha-Elizabeth Montgomery Königsberger", label="Toronto Downtown Campus")
    profile["event"]["guest"].update(name="王 佳宁 — Alexandrina Winterberg", label="Berlin Research Campus")
    with desk(Coordinator(base / "long-profile.db", profile)) as address:
        page = browser.new_page(viewport={"width": 320, "height": 700}, has_touch=True)
        page.goto(f"{address}/#lab", wait_until="networkidle")
        expect(page.get_by_role("heading", name="Meeting desk", exact=True)).to_be_visible()
        expect(page.locator("#lab-nav")).to_be_hidden()
        assert page.url.endswith("#desk")
        expect(page.locator("#mail-subject")).to_contain_text("InternationalDesignReview")
        assert_fits(page)
        page.get_by_role("button", name="Toronto Downtown Campus").tap()
        assert_fits(page)
        page.route("**/api/view", lambda route: route.abort())
        page.reload(wait_until="networkidle")
        expect(page.get_by_role("alert")).to_contain_text("local desk")
        expect(page.get_by_role("button", name="Import .eml")).to_be_disabled()
        page.unroute("**/api/view")
        page.get_by_role("button", name="Reconnect").tap()
        expect(page.get_by_role("button", name="Import .eml")).to_be_enabled()
        expect(page.get_by_role("alert")).to_be_hidden()
        page.close()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--captures", type=Path)
    cli.add_argument("--axe", type=Path, help="path to a local axe-core script")
    args = cli.parse_args()
    if args.captures:
        args.captures.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rebook-ui-") as folder, sync_playwright() as p:
        base = Path(folder)
        browser = p.chromium.launch()
        with desk(Coordinator(base / "desk.db")) as address:
            desktop = browser.new_context(viewport={"width": 1440, "height": 940}, accept_downloads=True, reduced_motion="reduce")
            if args.axe:
                desktop.add_init_script(path=args.axe)
            check_flow(desktop, address, args.captures, args.axe)
            desktop.close()
        with desk(Coordinator(base / "responsive.db")) as address:
            for width, height in [(320, 700), (390, 844), (667, 375), (768, 1024), (1024, 768)]:
                context = browser.new_context(viewport={"width": width, "height": height}, has_touch=width <= 768)
                if args.axe and width == 390:
                    context.add_init_script(path=args.axe)
                page = context.new_page()
                page.goto(address, wait_until="networkidle")
                expect(page.get_by_role("button", name="Process request")).to_be_enabled()
                expect(page.locator(".cal-row")).to_have_count(4)
                assert_fits(page)
                if width == 390:
                    inspect(page, "mobile", args.captures, args.axe)
                context.close()
        check_custom(browser, base)
        check_long_profile_and_reconnect(browser, base)
        with desk(Coordinator(base / "chat.db")) as address:
            context = browser.new_context(viewport={"width": 1440, "height": 940}, accept_downloads=True, reduced_motion="reduce")
            if args.axe:
                context.add_init_script(path=args.axe)
            check_chat(context, address, args.captures, args.axe)
            context.close()
        browser.close()
    print("Passed: scheduling chat, shared calendar and email, receipt verification, stop, history, keyboard, touch, custom watch, and responsive desk" +
          ("; axe-core reported no violations in the checked states." if args.axe else "."))


if __name__ == "__main__":
    main()
