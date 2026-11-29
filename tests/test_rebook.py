import json
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from datetime import date
from email import policy
from email.parser import BytesParser
from io import BytesIO
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch
from zipfile import ZipFile

from rebook.__main__ import accept_incoming, inbox_root
from rebook.agent import Busy, Coordinator, Job, workspace
from rebook.domain import Review, local_instant, sample_mail
from rebook.profile import load_profile
from rebook.receipts import verify_certificate, verify_proof_zip
from rebook.web import receipt, trace_bytes


class RebookFlow(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "workspace.sqlite3"
        self.desk = Coordinator(self.path)
        self.addCleanup(self.desk.close)

    def run_to_end(self, scenario="desk", **kwargs):
        job = self.desk.launch(scenario, **kwargs)
        job.thread.join(8)
        self.assertFalse(job.thread.is_alive())
        return self.desk.store.run(job.id)

    def files(self, run):
        return [self.desk.store.artifact(run["id"], name) for name in ("invite", "reply")]

    def verified(self, run):
        self.assertTrue(verify_certificate(receipt(run), run["events"], *self.files(run)))

    def test_normal_write_and_repeat_preserve_uid_and_historical_receipt(self):
        first = self.run_to_end()
        second = self.run_to_end()
        self.assertEqual(first["state"], "complete")
        self.assertEqual(first["event"]["start"], "2026-12-01T15:00:00Z")
        self.assertIn(b"In-Reply-To: <request-desk@rebook.test>", self.files(first)[1])
        self.assertEqual(first["event"]["uid"], second["event"]["uid"])
        self.assertEqual(second["state"], "duplicate")
        self.assertEqual(second["output"]["prior_run"], first["id"])
        self.assertEqual(second["output"]["after"]["outbox_count"], 1)
        self.assertEqual(self.files(second), [None, None])
        self.verified(first)
        self.verified(second)

    def test_collision_rejects_stale_write_and_only_delivers_replacement(self):
        run = self.run_to_end("collision")
        rejected, = [event["data"] for event in run["events"] if event["kind"] == "WRITE_REJECTED"]
        self.assertEqual((rejected["start"], rejected["reason"]), ("2026-12-01T15:00:00Z", "GUEST_BUSY"))
        competing, = [event["data"] for event in run["events"] if event["kind"] == "COLLISION"]
        self.assertEqual(competing["start"], rejected["start"])
        self.assertNotEqual(competing["writer_pid"], run["events"][0]["data"]["agent_pid"])
        self.assertEqual(run["output"]["after"], {
            "start": "2026-12-01T15:30:00Z", "end": "2026-12-01T16:00:00Z", "outbox_count": 1, "version": 1,
        })
        self.assertEqual(self.desk.store.snapshot()["event"]["version"], 0)
        self.verified(run)

    def test_collision_with_no_replacement_leaves_original_and_sends_nothing(self):
        raw = sample_mail(body="Please move our check-in to Wednesday from 15:00 to 15:30 UTC.")
        run = self.run_to_end("import", raw=raw, contest=True)
        self.assertEqual(run["reason"], "NO_SHARED_SLOT")
        self.assertIn("WRITE_REJECTED", [event["kind"] for event in run["events"]])
        self.assertEqual(run["output"]["before"], run["output"]["after"])
        self.assertEqual(self.files(run), [None, None])
        self.verified(run)

    def test_email_offer_binds_choice_to_attendee_version_and_current_availability(self):
        first = self.run_to_end("import", raw=Path("examples/busy-slot.eml").read_bytes())
        self.assertEqual(first["reason"], "ALTERNATIVES_OFFERED")
        self.assertEqual(first["event"]["version"], 0)
        self.assertEqual([slot["start"] for slot in first["output"]["options"]], [
            "2026-12-01T15:00:00Z", "2026-12-01T15:30:00Z", "2026-12-01T16:15:00Z",
        ])
        invite, outgoing = self.files(first)
        self.assertIsNone(invite)
        parent = str(BytesParser(policy=policy.default).parsebytes(outgoing)["Message-ID"])
        self.verified(first)
        self.assertFalse(verify_certificate(receipt(first), first["events"], None, outgoing.replace(b"Option 1", b"Option 3")))

        def choose(body, name, sender=None):
            return self.run_to_end("import", raw=sample_mail(body=body, mid=f"<{name}@rebook.test>", sender=sender, thread=parent))

        self.desk.close()
        self.desk = Coordinator(self.path)
        self.addCleanup(self.desk.close)
        with self.desk.store.transaction() as db:
            self.desk.store.add_busy(db, "desk", {"who": "guest", "kind": "busy", "start": "2026-12-01T15:00:00Z",
                                                  "end": "2026-12-01T15:30:00Z"})
        for body, mid, sender, reason in [
            ("Option 2", "wrong-sender", "visitor@rebook.test", "THREAD_SCOPE"),
            ("Option 2 or 3", "unclear-option", None, "OFFER_CHOICE_UNCLEAR"),
            ("Option 1", "slot-taken", None, "NO_SHARED_SLOT"),
        ]:
            run = choose(body, mid, sender)
            self.assertEqual((run["reason"], run["output"]["after"]["outbox_count"]), (reason, 1))
            self.assertEqual(run["event"], first["event"])
            self.verified(run)
        booked = choose("Option 2.", "chosen-option")
        after = booked["output"]["event"]
        self.assertEqual((after["uid"], after["version"], after["start"], after["end"]), (
            first["event"]["uid"], 1, "2026-12-01T15:30:00Z", "2026-12-01T16:00:00Z",
        ))
        self.assertEqual(booked["output"]["after"]["outbox_count"], 2)
        message = BytesParser(policy=policy.default).parsebytes(self.files(booked)[1])
        self.assertIn(parent, message["References"])
        self.assertEqual(message["In-Reply-To"], "<chosen-option@rebook.test>")
        self.verified(booked)
        self.assertEqual(choose("Option 3", "stale-option")["reason"], "OFFER_STALE")

    def test_mutated_availability_spills_into_wednesday(self):
        run = self.run_to_end(busy_until="17:00")
        self.assertEqual(run["state"], "complete")
        self.assertEqual(run["event"]["start"], "2026-12-02T15:00:00Z")
        self.verified(run)

    def test_no_cross_thread_write_and_no_guessing(self):
        for scenario, reason in [("ambiguous", "WINDOW_UNCLEAR"), ("sender", "THREAD_SCOPE"), ("natural", "INTENT_UNCLEAR")]:
            with self.subTest(scenario=scenario):
                run = self.run_to_end(scenario)
                self.assertEqual(run["reason"], reason)
                self.assertEqual(run["output"]["before"], run["output"]["after"])
                self.verified(run)

    def test_receipt_detects_modified_trace_calendar_and_certificate(self):
        run = self.run_to_end("collision")
        invite, reply = self.files(run)
        events = json.loads("[" + ",".join(trace_bytes(run).decode().splitlines()) + "]")
        events[2]["data"]["existing_attendee"] = False
        self.assertFalse(verify_certificate(receipt(run), events, invite, reply))
        self.assertFalse(verify_certificate(receipt(run), run["events"], invite.replace(b"SEQUENCE:1", b"SEQUENCE:2"), reply))
        altered = {**receipt(run), "state": "stopped"}
        self.assertFalse(verify_certificate(altered, run["events"], invite, reply))

    def test_portable_zip_verifies_without_db_and_rejects_modified_invite(self):
        run = self.run_to_end()
        invite, reply = self.files(run)
        for replacement, expected in [(invite, True), (invite.replace(b"SEQUENCE:1", b"SEQUENCE:0"), False)]:
            blob = BytesIO()
            with ZipFile(blob, "w") as zip_:
                zip_.writestr("receipt.json", json.dumps(receipt(run)))
                zip_.writestr("trace.jsonl", trace_bytes(run))
                zip_.writestr("updated-invite.ics", replacement)
                zip_.writestr("sandbox-reply.eml", reply)
            self.assertEqual(verify_proof_zip(blob), expected)

    def test_write_aborts_if_artifacts_fail_before_commit(self):
        with patch("rebook.store.verify_delivery", return_value=False):
            run = self.run_to_end()
        self.assertEqual(run["state"], "failed")
        self.assertEqual(run["output"]["before"], run["output"]["after"])
        self.assertEqual(self.files(run), [None, None])
        self.assertEqual(self.run_to_end()["state"], "complete")

    def test_midflight_stop_kills_real_read_and_has_no_late_write(self):
        job = self.desk.launch("stop")
        started = time.monotonic()
        while time.monotonic() - started < 3:
            run = self.desk.store.run(job.id)
            if run["events"][-1]["kind"] == "TOOL_WAIT":
                break
            time.sleep(0.02)
        else:
            self.fail("Read-only tool did not start")
        self.assertTrue(self.desk.stop(job.id))
        job.thread.join(2)
        self.assertFalse(job.thread.is_alive())
        stopped = self.desk.store.run(job.id)
        self.assertEqual(stopped["state"], "stopped")
        self.assertLess(stopped["output"]["stop_ms"], 2000)
        self.assertTrue(stopped["output"]["pending_tool_canceled"])
        self.assertEqual(stopped["output"]["before"], stopped["output"]["after"])
        self.assertFalse(self.desk.stop(job.id))
        time.sleep(max(0, 6.25 - (time.monotonic() - started)))
        self.assertEqual(self.desk.store.run(job.id), stopped)
        self.verified(stopped)

    def test_stop_beats_commit_while_waiting_for_another_database_writer(self):
        chosen, proceed = Event(), Event()
        record = Job.record

        def hold(job, kind, data=None, **kwargs):
            record(job, kind, data, **kwargs)
            if kind == "CHOSEN":
                chosen.set()
                if not proceed.wait(3):
                    raise RuntimeError("Test did not release the candidate")

        with patch.object(Job, "record", hold):
            job = self.desk.launch()
            self.assertTrue(chosen.wait(2))
            accepted = []
            with self.desk.store.transaction():
                proceed.set()
                time.sleep(.1)
                stop = Thread(target=lambda: accepted.append(self.desk.stop(job.id)))
                stop.start()
                stop.join(1)
                self.assertEqual(accepted, [True])
            job.thread.join(2)
        run = self.desk.store.run(job.id)
        self.assertEqual(run["state"], "stopped")
        self.assertEqual(run["output"]["before"], run["output"]["after"])
        self.verified(run)

    def test_provider_failure_falls_back_only_for_an_explicit_request(self):
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": ""}):
            result = self.run_to_end(engine="hosted")
            self.assertEqual(result["state"], "complete")
            self.assertIn("INTENT_FALLBACK", [item["kind"] for item in result["events"]])
            self.assertEqual(self.run_to_end("natural", engine="hosted")["reason"], "HOSTED_UNAVAILABLE")
        self.verified(result)

    def test_custom_workspace_enforces_its_own_hours_duration_and_recipient(self):
        profile = load_profile(Path("examples/design-review.json"))
        desk = Coordinator(self.path.with_name("studio.sqlite3"), profile)
        self.addCleanup(desk.close)
        job = desk.launch("import", raw=Path("examples/design-review.eml").read_bytes(), contest=True)
        job.thread.join(8)
        run = desk.store.run(job.id)
        self.assertEqual((run["event"]["start"], run["event"]["end"], run["event"]["attendee"]),
                         ("2026-12-02T16:00:00Z", "2026-12-02T16:45:00Z", "leni@studio.test"))
        invite, reply = (desk.store.artifact(job.id, item) for item in ("invite", "reply"))
        self.assertIn(b"DTSTART:20261202T160000Z", invite)
        self.assertIn(b"To: leni@studio.test", reply)
        self.assertTrue(verify_certificate(receipt(run), run["events"], invite, reply))
        self.assertEqual(Coordinator(desk.store.path).store.profile, profile)

    def test_different_meeting_name_does_not_override_the_thread_target(self):
        raw = sample_mail(body="Please move our budget review to Wednesday between 2 pm and 5 pm London time.")
        run = self.run_to_end("import", raw=raw)
        self.assertEqual(run["reason"], "EVENT_TARGET_UNCLEAR")
        self.assertEqual(self.files(run), [None, None])

    def test_interrupted_run_recovery_and_workspace_lock(self):
        with workspace(self.path):
            with self.assertRaises(Busy), workspace(self.path):
                pass
            run_id = "00000000aabbccdd"
            self.desk.store.start(run_id, "desk", "desk", "rules", sample_mail())
        with workspace(self.path):
            restarted = Coordinator(self.path)
        recovered = restarted.store.run(run_id)
        self.assertEqual((recovered["state"], recovered["reason"]), ("failed", "INTERRUPTED"))
        self.assertEqual(recovered["output"]["after"]["outbox_count"], 0)
        self.verified(recovered)

    def test_unfamiliar_valid_message_and_changed_duplicate_remain_safe(self):
        request = "Please move our check-in to Wednesday from 15:30 to 16:00 London time."
        raw = sample_mail("import", body=request, mid="<fresh-fixture@rebook.test>")
        run = self.run_to_end("import", raw=raw)
        self.assertEqual(run["event"]["start"], "2026-12-02T15:30:00Z")
        altered = sample_mail("import", body=request.replace("Wednesday", "Tuesday"), mid="<fresh-fixture@rebook.test>")
        review = self.run_to_end("import", raw=altered)
        self.assertEqual(review["reason"], "MESSAGE_ID_CONFLICT")
        self.assertEqual(review["output"]["after"]["version"], 1)

    def test_declines_a_duration_change_without_delivering(self):
        raw = sample_mail(body="Could we move our check-in to Wednesday, between 2 pm and 5 pm London time for 45 minutes?")
        run = self.run_to_end("import", raw=raw)
        self.assertEqual(run["reason"], "DURATION_CHANGE")
        self.assertEqual(run["output"]["before"], run["output"]["after"])

    def test_mixed_clock_formats_leave_the_meeting_unchanged(self):
        for window in ("09:00 to 5 pm", "2 pm to 17:00"):
            with self.subTest(window=window):
                raw = sample_mail(body=f"Please move our check-in to Wednesday from {window} London time.")
                run = self.run_to_end("import", raw=raw)
                self.assertEqual(run["reason"], "WINDOW_UNCLEAR")
                self.assertEqual(run["output"]["before"], run["output"]["after"])
                self.assertEqual(self.files(run), [None, None])
                self.verified(run)

    def test_watch_restarts_without_reprocessing_the_same_delivery(self):
        root = self.path.parent / "inbox"
        root.mkdir()
        (root / "new.eml").write_bytes(sample_mail("import"))
        command = [sys.executable, "-m", "rebook", "--db", str(self.path), "watch", str(root), "--once"]
        for _ in range(2):
            run = subprocess.run(command, capture_output=True, timeout=8, check=True)
            self.assertIn(b"Watching", run.stdout)
        with closing(self.desk.store.open()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)

    def test_watch_retries_after_a_crash_inside_the_write_transaction(self):
        root = self.path.parent / "incoming"
        root.mkdir()
        raw = Path("examples/watched-request.eml").read_bytes()
        (root / "request.eml").write_bytes(raw)
        cut = """
import os
from rebook.__main__ import main
from rebook.store import Store
finish = Store.finish

def exit_before_commit(db, run, state, kind, reason, output):
    finish(db, run, state, kind, reason, output)
    if kind == 'COMMITTED':
        os._exit(73)

Store.finish = staticmethod(exit_before_commit)
main()
"""
        args = ["--db", str(self.path), "watch", str(root), "--once"]
        crashed = subprocess.run([sys.executable, "-c", cut, *args], capture_output=True, timeout=8)
        self.assertEqual(crashed.returncode, 73, crashed.stderr)
        with closing(self.desk.store.open()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)
        self.assertEqual(self.desk.store.snapshot()["event"]["version"], 0)
        for _ in range(2):
            subprocess.run([sys.executable, "-m", "rebook", *args], capture_output=True, timeout=8, check=True)
        with closing(self.desk.store.open()) as db:
            interrupted, retry = db.execute("SELECT id,state,reason FROM runs ORDER BY rowid").fetchall()
            self.assertEqual((interrupted["state"], interrupted["reason"]), ("failed", "INTERRUPTED"))
            self.assertEqual((retry["state"], retry["reason"]), ("complete", "RESCHEDULED"))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 1)
        for row in (interrupted, retry):
            self.verified(self.desk.store.run(row["id"]))
        event = self.desk.store.snapshot()["event"]
        self.assertEqual((event["version"], event["start"]), (1, "2026-12-02T15:15:00Z"))

    def test_operator_stop_pauses_queued_mail_until_resume(self):
        root = self.path.parent / "queue"
        root.mkdir()
        root = inbox_root(root)
        (root / "a.eml").write_bytes(sample_mail(mid="<first@rebook.test>"))
        (root / "b.eml").write_bytes(sample_mail(mid="<second@rebook.test>"))
        first = accept_incoming(self.desk, root, observe=True)
        self.assertIsNotNone(first)
        self.assertTrue(self.desk.stop(first.id, pause_watch=True))
        first.thread.join(3)
        self.assertEqual(self.desk.store.run(first.id)["state"], "stopped")
        self.assertIsNone(accept_incoming(self.desk, root))
        self.assertTrue(Coordinator(self.path).watch_paused)
        self.desk.resume_watch()
        second = accept_incoming(self.desk, root)
        self.assertIsNotNone(second)
        second.thread.join(3)
        run = self.desk.store.run(second.id)
        self.assertEqual(run["state"], "complete")
        self.assertEqual(run["output"]["reply_to_message"], "<second@rebook.test>")
        self.assertIsNone(accept_incoming(self.desk, root))
        self.assertFalse(Coordinator(self.path).watch_paused)

    def test_dst_nonexistent_and_repeated_times_require_review(self):
        for day, time_ in [(date(2026, 3, 8), (2, 30)), (date(2026, 11, 1), (1, 30))]:
            with self.subTest(day=day), self.assertRaisesRegex(Review, "CLOCK_CHANGE"):
                local_instant(day, time_, "America/New_York")


if __name__ == "__main__":
    unittest.main()
