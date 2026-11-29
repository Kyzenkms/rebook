import tempfile
import unittest
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from rebook.agent import Coordinator
from rebook.domain import GUEST, HOST, sample_mail, utc
from rebook.profile import load_profile
from rebook.receipts import verify_certificate
from rebook.web import receipt, trace_bytes


class ChatFlow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "desk.sqlite3"
        self.desk = Coordinator(self.db)
        self.addCleanup(self.desk.close)

    def send(self, text, *, identifier=None):
        result = self.desk.chat_message(identifier or uuid4().hex, text, observe=False)
        if result["run"]:
            self.desk.current.thread.join(5)
            self.assertFalse(self.desk.current.thread.is_alive())
            run = self.desk.store.run(result["run"])
            files = [self.desk.store.artifact(run["id"], key) for key in ("invite", "reply")]
            self.assertTrue(verify_certificate(receipt(run), run["events"], *files), run["reason"])
            return run, files
        return result["turns"][-1]["response"], []

    def test_clarification_survives_restart_and_retry_does_not_book_twice(self):
        request = "Could you book a 45-minute Design review with Maya on Wednesday?"
        prompt, _ = self.send(request)
        self.assertEqual(prompt["title"], "What time works?")
        self.assertFalse(self.desk.store.latest())
        self.desk.close()
        self.desk = Coordinator(self.db)
        self.addCleanup(self.desk.close)
        identifier = uuid4().hex
        reply = "Between 2 and 5 pm London time"
        run, (invite, email) = self.send(reply, identifier=identifier)
        event = run["output"]["event"]
        self.assertEqual((event["title"], event["start"], event["end"]), ("Design review", "2026-12-02T15:00:00Z", "2026-12-02T15:45:00Z"))
        self.assertEqual(self.desk.store.snapshot()["meetings"], [event])
        self.assertEqual(run["output"]["after"]["outbox_count"], 1)
        self.assertIn(b"SUMMARY:Design review", invite)
        message = BytesParser(policy=policy.default).parsebytes(email)
        self.assertEqual(message["To"], GUEST)
        self.assertEqual(message["Message-ID"], event["thread"])
        self.assertNotIn("In-Reply-To", message)
        self.assertNotIn(reply.encode(), trace_bytes(run))
        self.assertEqual(self.send(reply, identifier=identifier)[0]["id"], run["id"])
        self.assertEqual(len(self.desk.store.latest()), 1)
        moved, _ = self.send("Actually, move it to Thursday at 3 pm")
        revised = moved["output"]["event"]
        self.assertEqual((revised["uid"], revised["start"], revised["version"]), (event["uid"], "2026-12-03T15:00:00Z", 1))
        self.assertEqual(self.desk.store.snapshot()["event"]["version"], 0)

    def test_find_then_book_option_rechecks_after_another_booking(self):
        lookup, (invite, reply) = self.send("When can we meet on Wednesday afternoon?")
        self.assertEqual(lookup["state"], "proposed")
        self.assertEqual(lookup["output"]["options"][0]["start"], "2026-12-02T15:00:00Z")
        self.assertEqual((invite, reply), (None, None))
        prompt, _ = self.send("Book option 1")
        self.assertEqual(prompt["title"], "What should I call it?")
        prompt, _ = self.send("Yes")
        self.assertEqual(prompt["title"], "What should I call it?")
        with self.desk.store.transaction() as db:
            self.desk.store.add_busy(db, "desk", {"who": "guest", "kind": "busy", "start": "2026-12-02T15:00:00Z", "end": "2026-12-02T15:30:00Z"})
        stopped, files = self.send("Product sync")
        self.assertEqual(stopped["reason"], "NO_SHARED_SLOT")
        self.assertEqual(files, [None, None])
        self.assertEqual(stopped["output"]["before"], stopped["output"]["after"])
        moved, _ = self.send("at 4 pm")
        self.assertEqual(moved["output"]["event"]["title"], "Product sync")
        self.assertEqual(moved["output"]["event"]["start"], "2026-12-02T16:00:00Z")

    def test_email_and_chat_use_the_same_calendar_and_move_the_correct_thread(self):
        first, _ = self.send("Book a Project sync on Wednesday at 3 pm")
        meeting = first["output"]["event"]
        rejected, files = self.send("Move the Studio check-in to Wednesday at 3 pm")
        self.assertEqual(rejected["reason"], "NO_SHARED_SLOT")
        self.assertEqual(files, [None, None])
        self.desk.reset_chat()
        moved, (_, updated_email) = self.send("Move the Project sync to 3:30 pm on 3 December, London time")
        event = moved["output"]["event"]
        self.assertEqual((event["uid"], event["start"], event["version"]), (meeting["uid"], "2026-12-03T15:30:00Z", 1))
        self.assertEqual(self.desk.store.snapshot()["event"]["version"], 0)
        mail = EmailMessage(policy=policy.SMTP)
        mail["From"], mail["To"] = GUEST, HOST
        mail["Date"] = "Mon, 30 Nov 2026 13:00:00 +0000"
        mail["Message-ID"] = "<shift-booked@rebook.test>"
        mail["In-Reply-To"] = BytesParser(policy=policy.default).parsebytes(updated_email)["Message-ID"]
        mail.set_content("Please move the Project sync to Wednesday from 16:00 to 17:00 London time.")
        imported = self.desk.launch("import", raw=mail.as_bytes())
        imported.thread.join(5)
        run = self.desk.store.run(imported.id)
        self.assertEqual(run["output"]["event"]["start"], "2026-12-02T16:00:00Z")
        self.assertEqual(run["output"]["event"]["uid"], meeting["uid"])
        self.assertEqual(run["output"]["event"]["version"], 2)
        self.assertEqual(next(event["data"]["thread_source"] for event in run["events"] if event["kind"] == "AUTHORITY"), "previous_outbox_message")
        files = [self.desk.store.artifact(imported.id, key) for key in ("invite", "reply")]
        self.assertTrue(verify_certificate(receipt(run), run["events"], *files))
        protected = self.desk.launch("import", raw=sample_mail(body="Please move our check-in to Wednesday from 16:00 to 16:30 London time."))
        protected.thread.join(5)
        self.assertEqual(self.desk.store.run(protected.id)["reason"], "NO_SHARED_SLOT")

    def test_ambiguous_details_are_clarified_without_writes(self):
        for text, title in [
            ("Book Roadmap tomorrow at 4", "Which time did you mean?"),
            ("Book Roadmap Wednesday at 3 pm or 4", "Which time range?"),
            ("Book Roadmap with another person tomorrow at 3 pm", "Which participant?"),
            ("Book Roadmap tomorrow at 3 pm and invite Tom", "I didn’t change the calendar"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.send(text)[0]["title"], title)
                self.desk.reset_chat()
        self.assertFalse(self.desk.store.latest())
        self.assertEqual(self.send("Book Roadmap Wednesday at 3:30 pm Moscow time")[0]["title"], "Which time zone?")
        run, _ = self.send("London")
        self.assertEqual(run["output"]["event"]["start"], "2026-12-02T15:30:00Z")
        self.assertEqual(run["output"]["event"]["title"], "Roadmap")

    def test_corrections_never_fall_back_to_stale_time_or_default_length(self):
        self.assertEqual(self.send("Book a meeting Wednesday at 3 pm")[0]["title"], "What should I call it?")
        self.assertEqual(self.send("Actually Wednesday at 3 pm or 4 pm")[0]["title"], "Which time range?")
        self.assertEqual(self.send("Project check-in")[0]["title"], "What time works?")
        self.assertFalse(self.desk.store.latest())
        run, _ = self.send("at 4 pm")
        self.assertEqual(run["output"]["event"]["start"], "2026-12-02T16:00:00Z")
        self.assertEqual(self.send("Book a Handoff Thursday at 3 pm for 300 minutes")[0]["title"], "Which meeting length?")
        self.assertEqual(self.send("London")[0]["title"], "Which meeting length?")
        run, _ = self.send("45 minutes")
        self.assertEqual(run["output"]["event"]["end"], "2026-12-03T15:45:00Z")

    def test_custom_calendars_set_default_time_zone_and_real_stop_still_applies(self):
        profile = load_profile(Path("examples/design-review.json"))
        self.desk = Coordinator(self.db.with_name("custom.db"), profile)
        self.addCleanup(self.desk.close)
        proposal, _ = self.send("Find a 1.5-hour opening next week")
        self.assertEqual(proposal["output"]["zone"], "Europe/Berlin")
        self.assertEqual(proposal["output"]["minutes"], 90)
        candidate = self.desk.chat_message(uuid4().hex, "Book a 30-minute Review with Leni tomorrow at 4 pm", observe=True)
        self.assertTrue(self.desk.stop(candidate["run"]))
        self.desk.current.thread.join(5)
        run = self.desk.store.run(candidate["run"])
        self.assertEqual(run["state"], "stopped")
        self.assertEqual(run["output"]["before"], run["output"]["after"])
        self.assertFalse(self.desk.store.snapshot().get("meetings"))
        self.assertEqual(self.desk.store.conversation()["turns"][-1]["response"]["title"], "Run stopped")
        self.assertTrue(verify_certificate(receipt(run), run["events"]))

    def test_spoken_length_and_an_expired_this_weekday_are_not_guessed(self):
        with patch.object(self.desk, "now", return_value=utc("2026-12-03T14:00:00Z")):
            question, _ = self.send("Book a two-hour Workshop this Wednesday at 2 pm")
            self.assertEqual(question["title"], "I couldn’t use that time")
            self.assertFalse(self.desk.store.latest())
            run, _ = self.send("Friday at 2 pm")
        event = run["output"]["event"]
        self.assertEqual((event["title"], event["start"], event["end"]), ("Workshop", "2026-12-04T14:00:00Z", "2026-12-04T16:00:00Z"))
