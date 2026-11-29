"""One unattended decision loop, with a supervisor-owned stop/commit gate."""

import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from . import chat
from .domain import (AS_OF, Review, SCENARIOS, Stopped, Window, blocks_for, compile_request, digest, evaluate,
                     person, proposal_busy, read_mail, requested_duration, safe_reply_id, sample_mail, stamp, utc,
                     windows_json)
from .hosted import MODEL
from .store import Store

OS_VARS = ("SYSTEMROOT", "WINDIR", "PATH", "SSL_CERT_FILE", "SSL_CERT_DIR", "USERPROFILE", "APPDATA",
           "LOCALAPPDATA", "TEMP", "TMP", "COMPUTERNAME", "SYSTEMDRIVE")


class Busy(Exception):
    pass


@contextmanager
def workspace(path):
    """Only the current writer may recover an interrupted job on the same database."""
    lock = Path(path).resolve().with_suffix(".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Busy("That workspace is already open. Use its running desk or choose another database.") from exc
        yield


class Coordinator:
    def __init__(self, path, profile=None):
        self.store = Store(path)
        self.store.initialize(profile)
        self.live_clock = self.store.profile is not None and self.store.profile["as_of"] is None
        self.gate = threading.Lock()
        self.current = None
        self.watch_paused = self.store.inbox_paused()

    def now(self):
        if self.live_clock:
            return utc(stamp(datetime.now(UTC)))
        return utc(self.store.profile["as_of"]) if self.store.profile else AS_OF

    def launch(self, scenario="desk", *, raw=None, engine="rules", busy_until=None, observe=False, contest=False, watched=False):
        if scenario not in SCENARIOS or scenario == "chat" or engine not in {"rules", "hosted"}:
            raise ValueError("Unknown scenario or engine")
        if busy_until not in {None, "15:00", "15:30", "16:00", "16:30", "17:00"}:
            raise ValueError("Choose a displayed guest availability time")
        if raw is not None and (scenario != "import" or engine != "rules"):
            raise ValueError("Imported mail stays on the offline rules path")
        if scenario == "import" and raw is None:
            raise ValueError("Choose an email file")
        if self.store.profile and (scenario != "import" or busy_until):
            raise ValueError("Choose an email addressed to this workspace's calendar.")
        if contest and scenario != "import":
            raise ValueError("The judge challenge expects an email file.")
        with self.gate:
            if watched and self.watch_paused:
                raise Busy("Watched inbox is paused.")
            if self.current and not self.current.finished:
                raise Busy("A run is active. Stop it or wait for it to finish.")
            job = Job(self, scenario, raw if raw is not None else sample_mail(scenario), engine, busy_until, observe, contest)
            return self._start_job(job, busy_until, watched=watched)

    def _start_job(self, job, busy_until=None, *, turn=None, watched=False):
        try:
            job.before = self.store.start(job.id, job.lane, job.scenario, job.engine, job.raw, busy_until,
                                          turn=turn, watched=watched)
        except sqlite3.IntegrityError as exc:
            raise Busy("A run is active in this workspace.") from exc
        self.current = job
        job.thread.start()
        return job

    def chat_message(self, identifier, text, *, observe=True):
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{32}", identifier):
            raise ValueError("Send a valid message ID.")
        chat.clean(text)
        with self.gate:
            previous = self.store.chat_turn(identifier)
            if previous:
                if previous["input_sha"] != digest(text.encode()):
                    raise ValueError("That message ID belongs to a different request.")
                run_id = previous["run"]
            else:
                if self.current and not self.current.finished:
                    raise Busy("Wait for the active run to finish, or stop it first.")
                drafted = chat.interpret(text, self.store.chat_draft(), self.store.snapshot(), self.now())
                if "plan" in drafted:
                    job = Job(self, "chat", text.encode(), "rules", None, observe, False, plan=drafted["plan"])
                    run_id = self._start_job(job, turn=(identifier, text, drafted["draft"])).id
                else:
                    self.store.save_chat_note(identifier, text, drafted["draft"], drafted["message"])
                    run_id = None
        return {**self.store.conversation(), "run": run_id}

    def reset_chat(self):
        with self.gate:
            if self.current and not self.current.finished:
                raise Busy("Wait for the active run to finish, or stop it first.")
            self.store.clear_chat_draft()
        return self.store.conversation()

    def stop(self, run_id, *, pause_watch=False):
        with self.gate:
            job = self.current
            if not job or job.id != run_id or job.finished:
                return False
            if pause_watch:
                self.watch_paused = True
            if not job.cancel.is_set():
                job.stop_at = time.monotonic()
                job.cancel.set()
                if job.child is not None:
                    job.canceled_tool = kill_if_running(job.child)
            return True

    def resume_watch(self):
        with self.gate:
            if self.current and not self.current.finished:
                raise Busy("Wait for the stopped run to settle.")
            with self.store.transaction() as db:
                self.store.pause_inbox(db, False)
            self.watch_paused = False

    def close(self):
        job = self.current
        if job:
            self.stop(job.id)
            job.thread.join()


def kill_if_running(child):
    if child.poll() is not None:
        return False
    try:
        child.kill()
        return True
    except OSError:
        if child.poll() is None:
            raise
        return False


class Job:
    def __init__(self, manager, scenario, raw, engine, busy_until, observe, contest, *, plan=None):
        self.manager = manager
        self.store = manager.store
        self.id = uuid.uuid4().hex[:16]
        self.lane = "desk" if scenario in {"desk", "import", "chat"} and not busy_until else self.id
        self.scenario, self.raw, self.engine = scenario, raw, engine
        self.plan = plan
        self.contest = contest or scenario == "collision"
        self.now = manager.now()
        self.observe = observe
        self.before = None
        self.stop_at = None
        self.cancel = threading.Event()
        self.finished = False
        self.canceled_tool = False
        self.child = None
        self.thread = threading.Thread(target=self.run, name=f"rebook-{self.id}")

    def checkpoint(self, seconds=0):
        if self.cancel.wait(seconds):
            raise Stopped()

    def record(self, kind, data=None, *, pause=True):
        self.checkpoint()
        self.store.record(self.id, kind, data)
        self.checkpoint(0.38 if pause and self.observe else 0)

    def settle(self, state, kind, reason, *, mail=None, **extra):
        with self.store.transaction() as db, self.manager.gate:
            if self.cancel.is_set():
                state, kind, reason = "stopped", "STOPPED", "OPERATOR_STOP"
                extra = {"stop_ms": round((time.monotonic() - self.stop_at) * 1000),
                         "pending_tool_canceled": self.canceled_tool}
                if self.manager.watch_paused:
                    self.store.pause_inbox(db, True)
                    extra["inbox_paused"] = True
                mail = None
            self.store.settle(db, self.id, self.lane, state, kind, reason, {"before": self.before, **extra}, mail)
            db.commit()
            self.finished = True

    def run_child(self, command, *, payload=None, env=None, tool, timeout):
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        child_env = {name: os.environ[name] for name in OS_VARS if name in os.environ}
        child_env.update(env or {})
        with self.manager.gate:
            self.checkpoint()
            child = self.child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                  stderr=subprocess.DEVNULL, env=child_env, creationflags=flags)
        with child:
            try:
                self.record("TOOL_WAIT", {"tool": tool}, pause=False)
                try:
                    result, _ = child.communicate(input=payload, timeout=timeout)
                except subprocess.TimeoutExpired as exc:
                    raise Review("TOOL_TIMEOUT") from exc
                self.checkpoint()
                if child.returncode != 0:
                    raise Review("HOSTED_UNAVAILABLE" if tool == "hosted_intent" else "TOOL_UNAVAILABLE")
                return result
            except BaseException:
                with self.manager.gate:
                    killed = kill_if_running(child)
                    self.canceled_tool = self.canceled_tool or (killed and self.cancel.is_set())
                child.communicate()
                raise
            finally:
                with self.manager.gate:
                    self.child = None

    def model_intent(self, body, window):
        key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        if not key:
            raise Review("HOSTED_UNAVAILABLE")
        result = self.run_child([sys.executable, "-m", "rebook.hosted"],
                                payload=json.dumps({"body": body, "window": window}).encode(),
                                env={"OPENROUTER_API_KEY": key}, tool="hosted_intent", timeout=16)
        try:
            proof = json.loads(result)
            if "error" in proof:
                self.record("TOOL_ERROR", proof)
                raise Review("HOSTED_UNAVAILABLE")
            verdict = proof["reschedule"] is True
            self.record("INTENT", {"accepted": verdict, "requested_model": MODEL, "model": proof["model"],
                                   "tokens": proof["tokens"], "cost_usd": proof["cost_usd"]})
            return verdict
        except (ValueError, TypeError, KeyError) as exc:
            raise Review("HOSTED_UNAVAILABLE") from exc

    def calendars(self, board=None):
        if board is None:
            board = self.store.snapshot(self.lane)
        self.record("CALENDARS", board)
        return board

    def move_windows(self, mail, event, duration):
        context = {"event_title": event["title"], "duration": duration}
        if self.engine == "rules":
            return compile_request(mail, self.now, **context)
        try:
            return compile_request(mail, self.now, self.model_intent, **context)
        except Review as unavailable:
            if str(unavailable) not in {"HOSTED_UNAVAILABLE", "TOOL_TIMEOUT"}:
                raise
            try:
                windows = compile_request(mail, self.now, **context)
            except Review:
                raise unavailable from None
            self.record("INTENT_FALLBACK", {"reason": str(unavailable), "engine": "rules"})
            return windows

    def run(self):
        try:
            if self.plan is None:
                self.process()
            else:
                self.process_chat()
        except Stopped:
            self.settle("stopped", "STOPPED", "OPERATOR_STOP")
        except Review as exc:
            self.settle("review", "REVIEW", str(exc))
        except Exception:
            if not self.finished:
                self.settle("failed", "FAILED", "INTERNAL_FAILURE")
        finally:
            self.raw = b""

    def process(self):
        mail = read_mail(self.raw)
        self.record("MAIL_PARSED", {"plain_text_only": True, "html_skipped": mail.skipped_html,
                                    "hidden_html_indicator": mail.hidden_html, "calendar_attachment": mail.has_calendar})
        board = self.store.snapshot(self.lane)
        if mail.reply_mismatch:
            raise Review("REPLY_IDENTITY_MISMATCH")
        previous = self.store.previous(self.lane, mail.key)
        if previous:
            if previous["sha"] != mail.sha:
                raise Review("MESSAGE_ID_CONFLICT")
            self.settle("duplicate", "DUPLICATE", "ALREADY_PROCESSED", prior_run=previous["run"])
            return
        if mail.list_mail and not mail.thread and not mail.has_calendar:
            self.settle("filed", "FILED", "READING_LIST", folder="Reading", mail=mail)
            return
        if mail.automated or (mail.list_mail and mail.thread):
            raise Review("AUTOMATED_MAIL")
        if mail.has_calendar:
            self.record("INVITE_CHECK", {"issues": list(mail.invite_issues)})
            raise Review("INVITE_NEEDS_REVIEW" if mail.invite_issues else "INVITE_OUTSIDE_SCOPE")
        if mail.thread is None:
            self.propose(mail)
            return
        event = next((item for item in chat.meetings(board) if item["thread"] == mail.thread), None)
        thread_source = "original_invite"
        if not event:
            if offer_match := re.fullmatch(r"<offer-([a-f0-9]{16})@rebook\.test>", mail.thread):
                self.choose_offer(board, mail, offer_match[1])
                return
            event = chat.by_uid(board, self.store.reply_parent_uid(self.lane, mail.thread))
            thread_source = "previous_outbox_message"
        if not event or (event["organizer"], event["attendee"]) != (mail.recipient, mail.sender):
            raise Review("THREAD_SCOPE")
        mail = replace(mail, thread=event["thread"])
        if not safe_reply_id(mail.message_id):
            raise Review("THREAD_SCOPE")
        if utc(event["start"]) <= self.now:
            raise Review("EVENT_EXPIRED")
        duration = utc(event["end"]) - utc(event["start"])
        if re.search(r"\b\d[\d.]*\s*-?\s*(?:hours?|minutes?)\b", mail.body, re.I):
            if requested_duration(mail.body) != duration:
                raise Review("DURATION_CHANGE")
        self.record("AUTHORITY", {"existing_attendee": True, "existing_thread": True, "thread_source": thread_source, "may_change": ["start", "end"]})
        windows, exact = self.move_windows(mail, event, duration)
        self.record("REQUEST", {"mode": "move", "as_of": stamp(self.now), "windows": windows_json(windows),
                                "target": event["uid"], "exact": exact})
        self.schedule(event, windows, mail=mail, offer_if_busy=exact and self.scenario == "import" and not self.contest)

    def choose_offer(self, board, mail, offer_run):
        offer = self.store.previous_offer(self.lane, offer_run)
        if not offer:
            raise Review("OFFER_NOT_FOUND")
        event = chat.by_uid(board, offer["event_uid"])
        if (not event or (event["organizer"], offer["recipient"]) != (mail.recipient, mail.sender)
                or event["attendee"] != mail.sender or not safe_reply_id(mail.message_id)):
            raise Review("THREAD_SCOPE")
        if event["version"] != offer["event_version"]:
            raise Review("OFFER_STALE")
        choice = re.fullmatch(r"(?:option\s+)?([1-3])[.!]?", mail.body, re.I)
        if not choice or (number := int(choice[1])) > len(offer["options"]):
            raise Review("OFFER_CHOICE_UNCLEAR")
        selected = offer["options"][number - 1]
        windows = [Window(selected["start"], selected["end"], offer["zone"])]
        self.record("AUTHORITY", {"existing_attendee": True, "existing_thread": True,
                                  "thread_source": "sandbox_offer", "may_change": ["start", "end"]})
        self.record("REQUEST", {"mode": "offer-choice", "as_of": stamp(self.now), "windows": windows_json(windows),
                                "target": event["uid"], "offer": offer, "choice": number, "parent": mail.thread})
        self.schedule(event, windows, mail=replace(mail, thread=event["thread"]), offer_parent=mail.thread)

    def process_chat(self):
        self.record("CHAT_PARSED", {"action": self.plan["action"], "minutes": self.plan["minutes"]})
        self.record("REQUEST", {"mode": "chat", "as_of": stamp(self.now), "windows": self.plan["windows"], "plan": self.plan})
        self.schedule(None, None)

    def schedule(self, event, windows, *, mail=None, offer_if_busy=False, offer_parent=None):
        first_read = None
        if self.scenario == "stop":
            first_read = json.loads(self.run_child(
                [sys.executable, "-m", "rebook.worker", str(self.store.path), self.lane],
                tool="delayed_calendar_read", timeout=9,
            ))
            self.record("TOOL_DONE", {"tool": "delayed_calendar_read"})
        for attempt in range(1, 4):
            board = self.calendars(first_read if attempt == 1 else None)
            scan_time = self.manager.now() if self.manager.live_clock else self.now
            if self.plan:
                event = chat.context(self.plan, board)[0]
            elif event not in chat.meetings(board):
                raise Review("EVENT_CHANGED")
            if event and utc(event["start"]) <= scan_time:
                raise Review("EVENT_EXPIRED")
            candidates = (chat.scan(self.plan, board, scan_time) if self.plan else
                          evaluate(windows, blocks_for(board, event), event, scan_time))
            self.record("SCAN", {"attempt": attempt, "at_used": stamp(scan_time), "candidates": candidates})
            if self.plan and self.plan["action"] == "availability":
                choices = chat.options(candidates)
                if not choices:
                    raise Review("NO_SHARED_SLOT")
                self.settle("proposed", "PROPOSED", "OPTIONS_READY", options=choices, minutes=self.plan["minutes"],
                            zone=self.plan["zone"], shared_calendars=True)
                return
            slot = next((slot for slot in candidates if slot["reason"] == "OPEN"), None)
            if not slot:
                if offer_if_busy:
                    with self.store.transaction() as db, self.manager.gate:
                        self.checkpoint()
                        if self.store.commit_offer(db, self.id, self.lane, event, windows[0], mail, self.manager.now()):
                            db.commit()
                            self.finished = True
                            return
                    continue
                raise Review("NO_SHARED_SLOT")
            self.record("CHOSEN", {"attempt": attempt, "slot": slot})
            if self.contest and attempt == 1:
                self.run_child([sys.executable, "-m", "rebook.worker", "reserve", str(self.store.path), self.id],
                               payload=b"\n", tool="competing_booking", timeout=5)
            # SQLite can wait on another writer. Keep stop available until this short commit boundary.
            with self.store.transaction() as db, self.manager.gate:
                self.checkpoint()
                if self.plan:
                    applied = self.store.commit_chat(db, self.id, self.lane, self.plan, slot, self.now, live_clock=self.manager.live_clock)
                else:
                    applied = self.store.commit_move(db, self.id, self.lane, event, slot, windows, mail, self.now,
                                                      live_clock=self.manager.live_clock, offer_parent=offer_parent)
                db.commit()
                if applied:
                    self.finished = True
                    return
            self.record("REPLAN", {"attempt": attempt, "reason": "AVAILABILITY_CHANGED"})
        raise Review("UNSTABLE_CALENDAR")

    def propose(self, mail):
        windows, _ = compile_request(mail, self.now, proposal=True)
        duration = requested_duration(mail.body)
        self.record("REQUEST", {"mode": "proposal", "minutes": int(duration.total_seconds() // 60),
                                "as_of": stamp(self.now), "windows": windows_json(windows)})
        board = self.calendars()
        current = board["event"]
        candidates = evaluate(windows, proposal_busy(board), None, self.now, duration=duration,
                              guest_zone=windows[0].zone, host_policy=person(current, "host"))
        self.record("SCAN", {"attempt": 1, "candidates": candidates})
        options = [slot for slot in candidates if slot["reason"] == "OPEN"][:3]
        if not options:
            raise Review("NO_SHARED_SLOT")
        self.settle("proposed", "PROPOSED", "OPTIONS_READY", mail=mail, options=options, zone=windows[0].zone,
                    organizer_version=current["version"], attendee_availability="stated_window_only")
