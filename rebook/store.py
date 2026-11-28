"""SQLite is the single calendar, outbox, and journal commit boundary."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .domain import Review, digest, screen, seed_busy, seed_event, stamp, utc
from .receipts import GENESIS, calendar_invite, canonical, fingerprint, mail_artifact, render_reply, verify_delivery


SCHEMA = """
CREATE TABLE IF NOT EXISTS calendar (lane TEXT PRIMARY KEY, event TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS busy (
  lane TEXT NOT NULL, who TEXT NOT NULL, kind TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
  PRIMARY KEY(lane, who, kind, start, end)
);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, lane TEXT NOT NULL, scenario TEXT NOT NULL, engine TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'running', started TEXT NOT NULL, ended TEXT, reason TEXT,
  input_sha TEXT NOT NULL, tail TEXT, output TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS only_one_run ON runs(state) WHERE state='running';
CREATE INDEX IF NOT EXISTS inbox_seen ON runs(input_sha) WHERE scenario='import';
CREATE TABLE IF NOT EXISTS journal (
  run TEXT NOT NULL REFERENCES runs(id), seq INTEGER NOT NULL, entry TEXT NOT NULL, hash TEXT NOT NULL,
  PRIMARY KEY(run, seq)
);
CREATE TABLE IF NOT EXISTS processed (
  lane TEXT NOT NULL, mail_key TEXT NOT NULL, sha TEXT NOT NULL, run TEXT NOT NULL REFERENCES runs(id),
  PRIMARY KEY(lane, mail_key)
);
CREATE TABLE IF NOT EXISTS outbox (
  run TEXT PRIMARY KEY REFERENCES runs(id), invite BLOB NOT NULL, reply BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS reading (
  run TEXT PRIMARY KEY REFERENCES runs(id), input_sha TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL
);
"""


def now_stamp():
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Store:
    def __init__(self, path):
        self.path = Path(path)

    def open(self):
        db = sqlite3.connect(self.path, timeout=3, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.open()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        with self.transaction() as db:
            self.seed(db, "desk")
            for row in db.execute("SELECT id,lane FROM runs WHERE state='running'").fetchall():
                state = self.delivery_state(db, row["lane"])
                self.finish(db, row["id"], "failed", "RECOVERED", "INTERRUPTED", {"after": state})

    @contextmanager
    def transaction(self):
        with closing(self.open()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @staticmethod
    def seed(db, lane, busy_until=None):
        if not db.execute("INSERT OR IGNORE INTO calendar VALUES (?,?)", (lane, canonical(seed_event()))).rowcount:
            return
        blocks = seed_busy()
        if busy_until:
            blocks[1]["end"] = f"2026-12-01T{busy_until}:00Z"
        for block in blocks:
            Store.add_busy(db, lane, block)

    @staticmethod
    def add_busy(db, lane, block):
        db.execute("INSERT OR IGNORE INTO busy VALUES (?,?,?,?,?)", (
            lane, block["who"], block["kind"], block["start"], block["end"],
        ))

    @staticmethod
    def board(db, lane):
        row = db.execute("SELECT event FROM calendar WHERE lane=?", (lane,)).fetchone()
        return {"event": json.loads(row["event"]), "busy": [dict(record) for record in db.execute(
            "SELECT who,kind,start,end FROM busy WHERE lane=? ORDER BY start,who,kind,end", (lane,),
        )]}

    def snapshot(self, lane="desk"):
        with closing(self.open()) as db:
            db.execute("BEGIN")
            return self.board(db, lane)

    @staticmethod
    def delivery_state(db, lane):
        event = Store.board(db, lane)["event"]
        count = db.execute("SELECT COUNT(*) FROM outbox JOIN runs ON runs.id=outbox.run WHERE runs.lane=?",
                           (lane,)).fetchone()[0]
        return {"version": event["version"], "start": event["start"], "end": event["end"], "outbox_count": count}

    @staticmethod
    def append(db, run_id, kind, data):
        last = db.execute("SELECT seq,hash FROM journal WHERE run=? ORDER BY seq DESC LIMIT 1", (run_id,)).fetchone()
        entry = {"run": run_id, "seq": last["seq"] + 1 if last else 1, "at": now_stamp(), "kind": kind,
                 "data": data, "prev": last["hash"] if last else GENESIS}
        entry["hash"] = fingerprint(entry)
        db.execute("INSERT INTO journal VALUES (?,?,?,?)", (run_id, entry["seq"], canonical(entry), entry["hash"]))
        return entry["hash"]

    def record(self, run_id, kind, data=None):
        with self.transaction() as db:
            return self.append(db, run_id, kind, data or {})

    def start(self, run_id, lane, scenario, engine, raw, busy_until=None):
        sha = digest(raw)
        with self.transaction() as db:
            self.seed(db, lane, busy_until)
            db.execute("INSERT INTO runs(id,lane,scenario,engine,started,input_sha) VALUES (?,?,?,?,?,?)",
                       (run_id, lane, scenario, engine, now_stamp(), sha))
            self.append(db, run_id, "RECEIVED", {"input_sha256": sha, "bytes": len(raw), "scenario": scenario,
                                                "engine": engine, "external_mail": False, "board": self.board(db, lane)})
            before = self.delivery_state(db, lane)
            if busy_until:
                self.append(db, run_id, "LAB_INPUT", {"guest_busy_until_utc": busy_until})
            return before

    def previous(self, lane, key):
        with closing(self.open()) as db:
            row = db.execute("SELECT sha,run FROM processed WHERE lane=? AND mail_key=?", (lane, key)).fetchone()
            return dict(row) if row else None

    def inbox_seen(self, sha):
        with closing(self.open()) as db:
            return db.execute("SELECT 1 FROM runs WHERE scenario='import' AND input_sha=? "
                              "AND state IN ('complete','proposed','filed','duplicate','review') LIMIT 1", (sha,)).fetchone() is not None

    def inject_collision(self, run_id, lane, slot):
        with self.transaction() as db:
            self.add_busy(db, lane, {"who": "guest", "kind": "busy", "start": slot["start"], "end": slot["end"]})
            self.append(db, run_id, "COLLISION", {"start": slot["start"], "end": slot["end"], "calendar": "guest"})

    @staticmethod
    def finish(db, run_id, state, kind, reason, output):
        tail = Store.append(db, run_id, kind, {"reason": reason, **output})
        changed = db.execute("UPDATE runs SET state=?,ended=?,reason=?,tail=?,output=? WHERE id=? AND state='running'",
                             (state, now_stamp(), reason, tail, canonical(output), run_id)).rowcount
        if changed != 1:
            raise RuntimeError("Run already finalized")

    def settle(self, run_id, lane, state, kind, reason, extra=None, mail=None):
        with self.transaction() as db:
            if mail:
                db.execute("INSERT INTO processed VALUES (?,?,?,?)", (lane, mail.key, mail.sha, run_id))
            if kind == "FILED":
                db.execute("INSERT INTO reading VALUES (?,?,?,?)", (run_id, mail.sha, *mail.reading))
            after = self.delivery_state(db, lane)
            self.finish(db, run_id, state, kind, reason, {"after": after, **(extra or {})})

    def commit_move(self, run_id, lane, original, slot, windows, mail, now):
        """Compare-and-check immediately before making the only allowed write."""
        with self.transaction() as db:
            current = self.board(db, lane)
            event = current["event"]
            if event != original:
                raise Review("EVENT_CHANGED")
            if (event["organizer"], event["attendee"], event["thread"]) != (mail.recipient, mail.sender, mail.thread):
                raise Review("THREAD_SCOPE")
            start, end = slot["start"], slot["end"]
            if utc(end) - utc(start) != utc(event["end"]) - utc(event["start"]):
                raise Review("DURATION_UNSUPPORTED")
            result = screen(start, end, windows, current["busy"], event, now)
            guard = {"start": start, "end": end, "reason": result, "board": current}
            if result != "OPEN":
                self.append(db, run_id, "WRITE_REJECTED", guard)
                return False
            self.append(db, run_id, "COMMIT_CHECK", guard)
            before = self.delivery_state(db, lane)
            revised = {**event, "start": start, "end": end, "version": event["version"] + 1}
            invite = calendar_invite(revised, stamp(now))
            reply = mail_artifact(revised, invite, run_id, stamp(now), mail.message_id)
            db.execute("UPDATE calendar SET event=? WHERE lane=?", (canonical(revised), lane))
            db.execute("INSERT INTO outbox VALUES (?,?,?)", (run_id, invite, reply))
            db.execute("INSERT INTO processed VALUES (?,?,?,?)", (lane, mail.key, mail.sha, run_id))
            saved = db.execute("SELECT invite,reply FROM outbox WHERE run=?", (run_id,)).fetchone()
            saved_event = self.board(db, lane)["event"]
            if saved_event != revised or not verify_delivery(saved_event, saved["invite"], saved["reply"], mail.message_id):
                raise RuntimeError("Calendar and outbox failed read-back")
            self.finish(db, run_id, "complete", "COMMITTED", "RESCHEDULED", {
                "event_uid": revised["uid"], "before": before, "after": self.delivery_state(db, lane),
                "recipient": revised["attendee"], "reply_to_message": mail.message_id, "reply_preview": render_reply(revised),
                "invite_sha256": digest(saved["invite"]), "reply_sha256": digest(saved["reply"]), "verified": True,
            })
            return True

    def run(self, run_id):
        with closing(self.open()) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                return None
            events = [json.loads(entry["entry"]) for entry in db.execute(
                "SELECT entry FROM journal WHERE run=? ORDER BY seq", (run_id,),
            )]
            output = json.loads(row["output"]) if row["output"] else None
            if output:
                board = next((entry["data"] for entry in reversed(events) if entry["kind"] == "CALENDARS"),
                             events[0]["data"]["board"])
                after = output["after"]
                board = {**board, "event": {**board["event"], **{k: after[k] for k in ("start", "end", "version")}}}
            else:
                board = self.board(db, row["lane"])
            return {**dict(row), "output": output, "events": events, **board}

    def latest(self):
        with closing(self.open()) as db:
            return [dict(row) for row in db.execute(
                "SELECT id,scenario,engine,state,started,ended,reason FROM runs ORDER BY rowid DESC LIMIT 16",
            )]

    def reading(self):
        with closing(self.open()) as db:
            return [dict(row) for row in db.execute(
                "SELECT reading.run,reading.input_sha,reading.subject,reading.body,runs.ended FROM reading JOIN runs ON runs.id=reading.run "
                "ORDER BY runs.rowid DESC LIMIT 16",
            )]

    def artifact(self, run_id, name):
        with closing(self.open()) as db:
            row = db.execute("SELECT invite,reply FROM outbox WHERE run=?", (run_id,)).fetchone()
            return row[name] if row else None
