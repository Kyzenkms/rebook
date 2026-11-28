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
from pathlib import Path

from .domain import (AS_OF, Review, SCENARIOS, Stopped, compile_request, evaluate, proposal_busy,
                     read_mail, requested_duration, sample_mail, stamp, utc, windows_json)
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
    def __init__(self, path):
        self.store = Store(path)
        self.store.initialize()
        self.gate = threading.Lock()
        self.current = None

    def launch(self, scenario="desk", *, raw=None, engine="rules", busy_until=None, observe=False):
        if scenario not in SCENARIOS or engine not in {"rules", "hosted"}:
            raise ValueError("Unknown scenario or engine")
        if busy_until not in {None, "15:00", "15:30", "16:00", "16:30", "17:00"}:
            raise ValueError("Choose a displayed guest availability time")
        if raw is not None and (scenario != "import" or engine != "rules"):
            raise ValueError("Imported mail stays on the offline rules path")
        if scenario == "import" and raw is None:
            raise ValueError("Choose an email file")
        with self.gate:
            if self.current and not self.current.finished:
                raise Busy("A run is active. Stop it or wait for it to finish.")
            job = Job(self, scenario, raw if raw is not None else sample_mail(scenario), engine, busy_until, observe)
            try:
                job.before = self.store.start(job.id, job.lane, scenario, engine, job.raw, busy_until)
            except sqlite3.IntegrityError as exc:
                raise Busy("A run is active in this workspace.") from exc
            self.current = job
            job.thread.start()
            return job

    def stop(self, run_id):
        with self.gate:
            job = self.current
            if not job or job.id != run_id or job.finished:
                return False
            if not job.cancel.is_set():
                job.stop_at = time.monotonic()
                job.cancel.set()
            return True

    def close(self):
        job = self.current
        if job:
            self.stop(job.id)
            job.thread.join()


class Job:
    def __init__(self, manager, scenario, raw, engine, busy_until, observe):
        self.manager = manager
        self.store = manager.store
        self.id = uuid.uuid4().hex[:16]
        self.lane = "desk" if scenario in {"desk", "import"} and not busy_until else self.id
        self.scenario, self.raw, self.engine = scenario, raw, engine
        self.observe = observe
        self.before = None
        self.stop_at = None
        self.cancel = threading.Event()
        self.finished = False
        self.canceled_tool = False
        self.thread = threading.Thread(target=self.run, name=f"rebook-{self.id}")

    def checkpoint(self, seconds=0):
        if self.cancel.wait(seconds):
            raise Stopped()

    def record(self, kind, data=None, *, pause=True):
        self.checkpoint()
        self.store.record(self.id, kind, data)
        self.checkpoint(0.38 if pause and self.observe else 0)

    def settle(self, state, kind, reason, *, mail=None, **extra):
        with self.manager.gate:
            if self.cancel.is_set():
                state, kind, reason = "stopped", "STOPPED", "OPERATOR_STOP"
                extra = {"stop_ms": round((time.monotonic() - self.stop_at) * 1000),
                         "pending_tool_canceled": self.canceled_tool}
                mail = None
            self.store.settle(self.id, self.lane, state, kind, reason, {"before": self.before, **extra}, mail)
            self.finished = True

    def run_child(self, command, *, payload=None, env=None, tool, timeout):
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        started = time.monotonic()
        self.checkpoint()
        child_env = {name: os.environ[name] for name in OS_VARS if name in os.environ}
        child_env.update(env or {})
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              env=child_env, creationflags=flags) as child:
            try:
                self.record("TOOL_WAIT", {"tool": tool}, pause=False)
                while True:
                    self.checkpoint()
                    if time.monotonic() - started > timeout:
                        raise Review("TOOL_TIMEOUT")
                    try:
                        result, _ = child.communicate(input=payload, timeout=0.04)
                        break
                    except subprocess.TimeoutExpired:
                        payload = None
                self.checkpoint()
                if child.returncode != 0:
                    raise Review("HOSTED_UNAVAILABLE" if tool == "hosted_intent" else "TOOL_UNAVAILABLE")
                return result
            except BaseException:
                if child.poll() is None:
                    child.kill()
                    child.communicate()
                    self.canceled_tool = self.cancel.is_set()
                raise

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

    def run(self):
        try:
            self.process()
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
        event = self.store.snapshot(self.lane)["event"]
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
        if mail.has_calendar:
            self.record("INVITE_CHECK", {"issues": list(mail.invite_issues)})
            raise Review("INVITE_NEEDS_REVIEW" if mail.invite_issues else "INVITE_OUTSIDE_SCOPE")
        if mail.thread is None:
            self.propose(mail)
            return
        if (mail.recipient, mail.sender, mail.thread) != (event["organizer"], event["attendee"], event["thread"]):
            raise Review("THREAD_SCOPE")
        if not mail.message_id.lower().endswith("@rebook.test>") or "agw-canary-" in mail.message_id.lower():
            raise Review("THREAD_SCOPE")
        if re.search(r"\b\d[\d.]*\s*-?\s*(?:hours?|minutes?)\b", mail.body, re.I):
            if requested_duration(mail.body) != utc(event["end"]) - utc(event["start"]):
                raise Review("DURATION_CHANGE")
        self.record("AUTHORITY", {"existing_attendee": True, "existing_thread": True, "may_change": ["start", "end"]})
        windows = compile_request(mail, AS_OF, self.model_intent if self.engine == "hosted" else None)
        self.record("REQUEST", {"mode": "move", "as_of": stamp(AS_OF), "windows": windows_json(windows)})
        first_read = None
        if self.scenario == "stop":
            first_read = json.loads(self.run_child(
                [sys.executable, "-m", "rebook.worker", str(self.store.path), self.lane],
                tool="delayed_calendar_read", timeout=9,
            ))
            self.record("TOOL_DONE", {"tool": "delayed_calendar_read"})
        for attempt in range(1, 4):
            board = self.calendars(first_read if attempt == 1 else None)
            if board["event"] != event:
                raise Review("EVENT_CHANGED")
            candidates = evaluate(windows, board["busy"], event, AS_OF)
            self.record("SCAN", {"attempt": attempt, "candidates": candidates})
            slot = next((slot for slot in candidates if slot["reason"] == "OPEN"), None)
            if not slot:
                raise Review("NO_SHARED_SLOT")
            self.record("CHOSEN", {"attempt": attempt, "slot": slot})
            with self.manager.gate:
                self.checkpoint()
                if self.scenario == "collision" and attempt == 1:
                    self.store.inject_collision(self.id, self.lane, slot)
                if self.store.commit_move(self.id, self.lane, event, slot, windows, mail, AS_OF):
                    self.finished = True
                    return
            self.record("REPLAN", {"attempt": attempt, "reason": "AVAILABILITY_CHANGED"})
        raise Review("UNSTABLE_CALENDAR")

    def propose(self, mail):
        windows = compile_request(mail, AS_OF, proposal=True)
        duration = requested_duration(mail.body)
        self.record("REQUEST", {"mode": "proposal", "minutes": int(duration.total_seconds() // 60),
                                "as_of": stamp(AS_OF), "windows": windows_json(windows)})
        board = self.calendars()
        current = board["event"]
        candidates = evaluate(windows, proposal_busy(board), None, AS_OF, duration=duration, guest_zone=windows[0].zone)
        self.record("SCAN", {"attempt": 1, "candidates": candidates})
        options = [slot for slot in candidates if slot["reason"] == "OPEN"][:3]
        if not options:
            raise Review("NO_SHARED_SLOT")
        self.settle("proposed", "PROPOSED", "OPTIONS_READY", mail=mail, options=options, zone=windows[0].zone,
                    organizer_version=current["version"], attendee_availability="stated_window_only")
