import json
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from unittest.mock import patch

from rebook.agent import Busy, Coordinator, workspace
from rebook.domain import Review, local_instant, sample_mail
from rebook.receipts import verify_certificate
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
        self.assertEqual(run["output"]["after"], {
            "start": "2026-12-01T15:30:00Z", "end": "2026-12-01T16:00:00Z", "outbox_count": 1, "version": 1,
        })
        self.assertEqual(self.desk.store.snapshot()["event"]["version"], 0)
        self.verified(run)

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
        self.assertLess(stopped["output"]["stop_ms"], 1000)
        self.assertTrue(stopped["output"]["pending_tool_canceled"])
        self.assertEqual(stopped["output"]["before"], stopped["output"]["after"])
        self.assertFalse(self.desk.stop(job.id))
        time.sleep(max(0, 6.25 - (time.monotonic() - started)))
        self.assertEqual(self.desk.store.run(job.id), stopped)
        self.verified(stopped)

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

    def test_dst_nonexistent_and_repeated_times_require_review(self):
        for day, time_ in [(date(2026, 3, 8), (2, 30)), (date(2026, 11, 1), (1, 30))]:
            with self.subTest(day=day), self.assertRaisesRegex(Review, "CLOCK_CHANGE"):
                local_instant(day, time_, "America/New_York")


if __name__ == "__main__":
    unittest.main()
