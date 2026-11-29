"""SQLite is the single calendar, outbox, and journal commit boundary."""

import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from . import chat
from .domain import Review, Window, alternative_slots, blocks_for, digest, screen, seed_busy, seed_event, stamp, utc
from .receipts import (GENESIS, calendar_invite, canonical, fingerprint, mail_artifact, offer_reply, offer_terms,
                       offer_text, render_reply, verify_delivery)


SCHEMA = """
CREATE TABLE IF NOT EXISTS workspace_profile (singleton INTEGER PRIMARY KEY CHECK(singleton=1), config TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inbox_pause (singleton INTEGER PRIMARY KEY CHECK(singleton=1));
CREATE TABLE IF NOT EXISTS calendar (lane TEXT PRIMARY KEY, event TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meetings (
  lane TEXT NOT NULL REFERENCES calendar(lane), uid TEXT NOT NULL, start TEXT NOT NULL, event TEXT NOT NULL,
  PRIMARY KEY(lane, uid)
);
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
CREATE TABLE IF NOT EXISTS chat_draft (singleton INTEGER PRIMARY KEY CHECK(singleton=1), draft TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chat_turns (
  id TEXT PRIMARY KEY, input_sha TEXT NOT NULL, text TEXT NOT NULL, response TEXT, run TEXT UNIQUE REFERENCES runs(id)
);
"""


def now_stamp():
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.profile = None

    def open(self):
        db = sqlite3.connect(self.path, timeout=3, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def initialize(self, profile=None):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.open()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        with self.transaction() as db:
            saved = db.execute("SELECT config FROM workspace_profile WHERE singleton=1").fetchone()
            if saved:
                self.profile = json.loads(saved["config"])
                if profile is not None and profile != self.profile:
                    raise ValueError("This database already has a different calendar profile. Choose a new --db path.")
            elif profile is not None:
                if db.execute("SELECT 1 FROM calendar LIMIT 1").fetchone():
                    raise ValueError("This database already contains the sample desk. Choose a new --db path.")
                db.execute("INSERT INTO workspace_profile VALUES (1,?)", (canonical(profile),))
                self.profile = profile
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
                if db.in_transaction:
                    db.commit()
            except BaseException:
                db.rollback()
                raise

    def seed(self, db, lane, busy_until=None):
        event = self.profile["event"] if self.profile else seed_event()
        if not db.execute("INSERT OR IGNORE INTO calendar VALUES (?,?)", (lane, canonical(event))).rowcount:
            return
        blocks = self.profile["busy"] if self.profile else seed_busy()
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
        board = {"event": json.loads(row["event"]), "busy": [dict(record) for record in db.execute(
            "SELECT who,kind,start,end FROM busy WHERE lane=? ORDER BY start,who,kind,end", (lane,),
        )]}
        meetings = [json.loads(row["event"]) for row in db.execute(
            "SELECT event FROM meetings WHERE lane=? ORDER BY start,uid", (lane,))]
        if meetings:
            board["meetings"] = meetings
        return board

    def snapshot(self, lane="desk"):
        with closing(self.open()) as db:
            db.execute("BEGIN")
            return self.board(db, lane)

    @staticmethod
    def delivery_state(db, lane, event=None):
        if event is None:
            event = json.loads(db.execute("SELECT event FROM calendar WHERE lane=?", (lane,)).fetchone()["event"])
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

    def start(self, run_id, lane, scenario, engine, raw, busy_until=None, *, turn=None, watched=False):
        sha = digest(raw)
        with self.transaction() as db:
            self.seed(db, lane, busy_until)
            db.execute("INSERT INTO runs(id,lane,scenario,engine,started,input_sha) VALUES (?,?,?,?,?,?)",
                       (run_id, lane, scenario, engine, now_stamp(), sha))
            self.append(db, run_id, "RECEIVED", {"input_sha256": sha, "bytes": len(raw), "scenario": scenario,
                                                "engine": engine, "external_mail": False, "board": self.board(db, lane),
                                                 "agent_pid": os.getpid(), "watched": watched})
            before = self.delivery_state(db, lane)
            if busy_until:
                self.append(db, run_id, "LAB_INPUT", {"guest_busy_until_utc": busy_until})
            if turn:
                identifier, text, draft = turn
                self._save_chat_turn(db, identifier, text, sha, draft, run=run_id)
            return before

    @staticmethod
    def _save_chat_turn(db, identifier, text, sha, draft, *, run=None, response=None):
        db.execute("INSERT INTO chat_turns VALUES (?,?,?,?,?)",
                   (identifier, sha, text, canonical(response) if response else None, run))
        if draft:
            db.execute("INSERT OR REPLACE INTO chat_draft VALUES (1,?)", (canonical(draft),))
        else:
            db.execute("DELETE FROM chat_draft")

    def save_chat_note(self, identifier, text, draft, response):
        with self.transaction() as db:
            self._save_chat_turn(db, identifier, text, digest(text.encode()), draft, response=response)

    def chat_draft(self):
        with closing(self.open()) as db:
            row = db.execute("SELECT draft FROM chat_draft WHERE singleton=1").fetchone()
        return json.loads(row["draft"]) if row else None

    def clear_chat_draft(self):
        with self.transaction() as db:
            db.execute("DELETE FROM chat_draft")

    def chat_turn(self, identifier):
        with closing(self.open()) as db:
            row = db.execute("SELECT input_sha,run FROM chat_turns WHERE id=?", (identifier,)).fetchone()
        return dict(row) if row else None

    def conversation(self):
        with closing(self.open()) as db:
            db.execute("BEGIN")
            rows = db.execute("SELECT id,text,response,run FROM chat_turns ORDER BY rowid DESC LIMIT 24").fetchall()
            draft = db.execute("SELECT 1 FROM chat_draft WHERE singleton=1").fetchone() is not None
        return {"turns": [{"id": row["id"], "text": row["text"], "run": row["run"],
                           "response": json.loads(row["response"]) if row["response"] else None}
                          for row in reversed(rows)], "draft": draft}

    def previous(self, lane, key):
        with closing(self.open()) as db:
            row = db.execute("SELECT sha,run FROM processed WHERE lane=? AND mail_key=?", (lane, key)).fetchone()
        return dict(row) if row else None

    def reply_parent_uid(self, lane, thread):
        match = re.fullmatch(r"<reply-([a-f0-9]{16})@rebook\.test>", thread)
        if not match:
            return None
        with closing(self.open()) as db:
            row = db.execute("SELECT runs.output FROM runs JOIN outbox ON outbox.run=runs.id "
                             "WHERE runs.id=? AND runs.lane=? AND runs.state='complete'", (match[1], lane)).fetchone()
        return json.loads(row["output"])["event_uid"] if row else None

    def previous_offer(self, lane, run_id):
        with closing(self.open()) as db:
            row = db.execute("SELECT runs.tail,runs.output FROM runs JOIN outbox ON outbox.run=runs.id "
                             "WHERE runs.id=? AND runs.lane=? AND runs.state='proposed'", (run_id, lane)).fetchone()
        return offer_terms(run_id, row["tail"], json.loads(row["output"])) if row else None

    def inbox_paused(self):
        with closing(self.open()) as db:
            return db.execute("SELECT 1 FROM inbox_pause").fetchone() is not None

    @staticmethod
    def pause_inbox(db, paused):
        db.execute("INSERT OR IGNORE INTO inbox_pause VALUES (1)" if paused else "DELETE FROM inbox_pause")

    def inbox_seen(self, sha):
        with closing(self.open()) as db:
            # Recovery closes the abandoned audit trail, not the delivery. A normal stop stays final.
            return db.execute("SELECT 1 FROM runs WHERE scenario='import' AND input_sha=? "
                              "AND state<>'running' AND (state<>'failed' OR reason<>'INTERRUPTED') LIMIT 1",
                              (sha,)).fetchone() is not None

    def reserve_selected(self, run_id):
        """Independent sandbox calendar writer. Read the live candidate instead of guessing a start time."""
        with self.transaction() as db:
            row = db.execute("SELECT lane,state FROM runs WHERE id=?", (run_id,)).fetchone()
            latest = db.execute("SELECT entry FROM journal WHERE run=? ORDER BY seq DESC LIMIT 2", (run_id,)).fetchall()
            entries = [json.loads(record["entry"]) for record in latest]
            if (not row or row["state"] != "running" or len(entries) != 2
                    or entries[0]["kind"] != "TOOL_WAIT" or entries[0]["data"]["tool"] != "competing_booking"
                    or entries[1]["kind"] != "CHOSEN"):
                raise ValueError("The challenge has no live calendar candidate.")
            lane = row["lane"]
            slot = entries[1]["data"]["slot"]
            self.add_busy(db, lane, {"who": "guest", "kind": "busy", "start": slot["start"], "end": slot["end"]})
            self.append(db, run_id, "COLLISION", {"start": slot["start"], "end": slot["end"], "calendar": "guest",
                                                 "writer_pid": os.getpid(), "source": "second_calendar_process"})

    @staticmethod
    def finish(db, run_id, state, kind, reason, output):
        tail = Store.append(db, run_id, kind, {"reason": reason, **output})
        changed = db.execute("UPDATE runs SET state=?,ended=?,reason=?,tail=?,output=? WHERE id=? AND state='running'",
                             (state, now_stamp(), reason, tail, canonical(output), run_id)).rowcount
        if changed != 1:
            raise RuntimeError("Run already finalized")
        if db.execute("SELECT 1 FROM chat_turns WHERE run=?", (run_id,)).fetchone():
            db.execute("UPDATE chat_turns SET response=? WHERE run=?", (canonical(chat.reply_for(state, reason, output)), run_id))
            if state == "complete":
                db.execute("INSERT OR REPLACE INTO chat_draft VALUES (1,?)", (canonical({"focus": output["event"]["uid"]}),))
            elif state in {"stopped", "failed"} or reason in {"EVENT_CHANGED", "EVENT_EXPIRED"}:
                db.execute("DELETE FROM chat_draft")
            elif state == "proposed":
                row = db.execute("SELECT draft FROM chat_draft WHERE singleton=1").fetchone()
                draft = json.loads(row["draft"]) if row else {}
                draft["offered"] = {"slots": output["options"], "minutes": output["minutes"], "zone": output["zone"]}
                db.execute("INSERT OR REPLACE INTO chat_draft VALUES (1,?)", (canonical(draft),))

    def settle(self, db, run_id, lane, state, kind, reason, extra, mail):
        if mail:
            db.execute("INSERT INTO processed VALUES (?,?,?,?)", (lane, mail.key, mail.sha, run_id))
        if kind == "FILED":
            db.execute("INSERT INTO reading VALUES (?,?,?,?)", (run_id, mail.sha, *mail.reading))
        after = self.delivery_state(db, lane)
        self.finish(db, run_id, state, kind, reason, {"after": after, **extra})

    def commit_offer(self, db, run_id, lane, original, window, mail, now):
        board = self.board(db, lane)
        event = chat.by_uid(board, original["uid"])
        if event != original:
            raise Review("EVENT_CHANGED")
        if utc(event["start"]) <= now:
            raise Review("EVENT_EXPIRED")
        if (event["organizer"], event["attendee"], event["thread"]) != (mail.recipient, mail.sender, mail.thread):
            raise Review("THREAD_SCOPE")
        reason, candidates = alternative_slots(window, board, event, now)
        if reason == "OPEN":
            return False
        options = chat.options(candidates)
        if not options:
            raise Review("NO_SHARED_SLOT")
        at = stamp(now)
        self.append(db, run_id, "OFFER_CHECK", {"board": board, "at_used": at, "reason": reason, "candidates": candidates})
        before = self.delivery_state(db, lane)
        reply = offer_reply(event, options, window.zone, run_id, at, mail.message_id)
        # Keep existing workspaces readable: a reply-only outbox item has no invite bytes.
        db.execute("INSERT INTO outbox VALUES (?,?,?)", (run_id, b"", reply))
        saved = db.execute("SELECT reply FROM outbox WHERE run=?", (run_id,)).fetchone()[0]
        if saved != reply:
            raise RuntimeError("The offer failed outbox read-back")
        self.settle(db, run_id, lane, "proposed", "OFFERED", "ALTERNATIVES_OFFERED", {
            "before": before, "event_uid": event["uid"], "event_version": event["version"],
            "zone": window.zone, "options": options, "recipient": event["attendee"], "shared_calendars": True,
            "reply_to_message": mail.message_id, "reply_sha256": digest(saved),
            "reply_preview": offer_text(event, options, window.zone),
        }, mail)
        return True

    def commit_move(self, db, run_id, lane, original, slot, windows, mail, now, *, live_clock=False, offer_parent=None):
        """Recheck availability and the email thread before writing an update."""
        current = self.board(db, lane)
        event = chat.by_uid(current, original["uid"])
        if event != original:
            raise Review("EVENT_CHANGED")
        if live_clock:
            now = utc(stamp(datetime.now(UTC)))
        if utc(event["start"]) <= now:
            raise Review("EVENT_EXPIRED")
        if (event["organizer"], event["attendee"], event["thread"]) != (mail.recipient, mail.sender, mail.thread):
            raise Review("THREAD_SCOPE")
        start, end = slot["start"], slot["end"]
        if utc(end) - utc(start) != utc(event["end"]) - utc(event["start"]):
            raise Review("DURATION_UNSUPPORTED")
        result = screen(start, end, windows, blocks_for(current, event), event, now)
        guard = {"start": start, "end": end, "reason": result, "board": current, "checked_at": stamp(now)}
        if result != "OPEN":
            self.append(db, run_id, "WRITE_REJECTED", guard)
            return False
        self.append(db, run_id, "COMMIT_CHECK", guard)
        before = self.delivery_state(db, lane, event)
        revised = {**event, "start": start, "end": end, "version": event["version"] + 1}
        details = self._save_delivery(db, run_id, lane, current, revised, now, in_reply_to=mail.message_id, offer_parent=offer_parent)
        if offer_parent:
            details["offer_parent"] = offer_parent
        db.execute("INSERT INTO processed VALUES (?,?,?,?)", (lane, mail.key, mail.sha, run_id))
        self.finish(db, run_id, "complete", "COMMITTED", "RESCHEDULED", {
            **details, "before": before, "after": self.delivery_state(db, lane, revised),
            "reply_to_message": mail.message_id, "event": revised, "old_event": event,
        })
        return True

    def commit_chat(self, db, run_id, lane, plan, slot, now, *, live_clock=False):
        current = self.board(db, lane)
        if live_clock:
            now = utc(stamp(datetime.now(UTC)))
        target, busy, host, guest = chat.context(plan, current)
        if target and utc(target["start"]) <= now:
            raise Review("EVENT_EXPIRED")
        if plan["action"] == "create" and any(chat.words(item["title"]) == chat.words(plan["title"]) for item in chat.meetings(current)):
            raise Review("EVENT_CHANGED")
        if plan["action"] == "create" and len(chat.meetings(current)) >= chat.MAX_MEETINGS:
            raise Review("WORKSPACE_FULL")
        start, end = slot["start"], slot["end"]
        if (utc(end) - utc(start)).total_seconds() != plan["minutes"] * 60:
            raise Review("DURATION_UNSUPPORTED")
        windows = [Window(**window) for window in plan["windows"]]
        reason = screen(start, end, windows, busy, target, now, host_policy=host, guest_policy=guest)
        guard = {"start": start, "end": end, "reason": reason, "board": current, "checked_at": stamp(now)}
        self.append(db, run_id, "COMMIT_CHECK" if reason == "OPEN" else "WRITE_REJECTED", guard)
        if reason != "OPEN":
            return False
        before = self.delivery_state(db, lane)
        revised = chat.revised_event(plan, current, slot, run_id)
        details = self._save_delivery(db, run_id, lane, current, revised, now, chat_action=plan["action"])
        self.finish(db, run_id, "complete", "COMMITTED", "BOOKED" if target is None else "RESCHEDULED", {
            **details, "before": before, "after": self.delivery_state(db, lane), "event": revised,
            "old_event": target, "chat_action": plan["action"], "zone": plan["zone"],
        })
        return True

    def _save_delivery(self, db, run_id, lane, current, revised, now, *, in_reply_to=None, chat_action=None, offer_parent=None):
        invite = calendar_invite(revised, stamp(now))
        reply = mail_artifact(revised, invite, run_id, stamp(now), in_reply_to, chat_action=chat_action, offer_parent=offer_parent)
        if revised["uid"] == current["event"]["uid"]:
            db.execute("UPDATE calendar SET event=? WHERE lane=?", (canonical(revised), lane))
        else:
            db.execute("INSERT INTO meetings VALUES (?,?,?,?) ON CONFLICT(lane,uid) DO UPDATE SET start=excluded.start,event=excluded.event",
                       (lane, revised["uid"], revised["start"], canonical(revised)))
        db.execute("INSERT INTO outbox VALUES (?,?,?)", (run_id, invite, reply))
        saved = db.execute("SELECT invite,reply FROM outbox WHERE run=?", (run_id,)).fetchone()
        if self.board(db, lane) != chat.state_after(current, revised) or not verify_delivery(
                revised, saved["invite"], saved["reply"], in_reply_to, chat_action=chat_action, offer_parent=offer_parent):
            raise RuntimeError("Calendar and outbox failed read-back")
        return {"event_uid": revised["uid"], "recipient": revised["attendee"], "reply_preview": render_reply(revised, chat_action),
                "invite_sha256": digest(saved["invite"]), "reply_sha256": digest(saved["reply"]), "verified": True}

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
                board = next((entry["data"]["board"] if entry["kind"] in {"COMMIT_CHECK", "WRITE_REJECTED"} else entry["data"]
                              for entry in reversed(events) if entry["kind"] in {"COMMIT_CHECK", "WRITE_REJECTED", "CALENDARS"}),
                             events[0]["data"]["board"])
                if output.get("event"):
                    board = chat.state_after(board, output["event"])
                else:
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
        return (row[name] or None) if row else None
