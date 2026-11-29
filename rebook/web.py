"""Local-only operator desk. Never binds a public interface."""

import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from .agent import Busy
from .domain import DEMO_BODY, MAX_MAIL, NATURAL_BODY, SCENARIOS, sample_mail, stamp
from .receipts import ARTIFACTS, MAX_PROOF_FILE, canonical, verify_certificate, verify_proof_zip

ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/desk.css": ("desk.css", "text/css; charset=utf-8"),
    "/desk.js": ("desk.js", "text/javascript; charset=utf-8"),
    "/chat.js": ("chat.js", "text/javascript; charset=utf-8"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
    "/public-sans.woff2": ("public-sans.woff2", "font/woff2"),
}
RUN_PATH = re.compile(r"/api/run/([a-f0-9]{16})(?:/(trace|invite|reply|receipt|verify|stop|bundle))?")


def can_host():
    return bool(os.environ.get("OPENROUTER_API_KEY", "").strip())


def receipt(run):
    return {"format": "rebook-receipt/1", "run": run["id"], "engine": run["engine"], "scenario": run["scenario"],
            "state": run["state"], "tail": run["tail"], "outcome": run["output"]}


def trace_bytes(run):
    return "".join(canonical(event) + "\n" for event in run["events"]).encode()


class DeskServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, coordinator, *, scan_inbox=None):
        self.coordinator = coordinator
        self.scan_inbox = scan_inbox
        self.assets = {route: ((Path(__file__).parent / "static" / name).read_bytes(), kind)
                       for route, (name, kind) in ASSETS.items()}
        super().__init__(("127.0.0.1", port), DeskHandler)

    def service_actions(self):
        if self.scan_inbox:
            self.scan_inbox()


class DeskHandler(BaseHTTPRequestHandler):
    server_version = "Rebook/1.0"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def log_message(self, *_):
        pass

    def send(self, code, data, kind, filename=None):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def json(self, code, data):
        self.send(code, canonical(data).encode(), "application/json; charset=utf-8")

    def local(self, *, write=False):
        port = self.server.server_port
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        host, origin = self.headers.get("Host"), self.headers.get("Origin")
        if host not in allowed or (origin and origin != f"http://{host}"):
            self.json(403, {"error": "Open Rebook directly on its local address."})
            return False
        if write and self.headers.get("X-Rebook-Desk") != "1":
            self.json(403, {"error": "This action must come from the Rebook desk."})
            return False
        return True

    def get_body(self, cap, kind):
        if self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != kind:
            raise ValueError("Unexpected request format.")
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 <= length <= cap:
            raise ValueError("The request exceeds its size limit.")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError("Incomplete request.")
        return raw

    def do_GET(self):
        if not self.local():
            return
        path = urlsplit(self.path).path
        if path in self.server.assets:
            data, kind = self.server.assets[path]
            self.send(200, data, kind)
            return
        coordinator = self.server.coordinator
        if path == "/api/sample-email" and not coordinator.store.profile:
            data = sample_mail(mid=f"<sample-{uuid4().hex}@rebook.test>")
            self.send(200, data, "message/rfc822", "sample-reschedule.eml")
            return
        if path == "/api/chat":
            self.json(200, coordinator.store.conversation())
            return
        if path == "/api/view":
            runs = coordinator.store.latest()
            self.json(200, {**coordinator.store.snapshot(), "history": runs, "reading": coordinator.store.reading(),
                            "body": DEMO_BODY, "natural_body": NATURAL_BODY, "scenarios": SCENARIOS,
                            "hosted_available": can_host() and not coordinator.store.profile,
                            "custom": coordinator.store.profile is not None, "live_clock": coordinator.live_clock,
                            "as_of": stamp(coordinator.now()), "watching": self.server.scan_inbox is not None,
                            "watch_paused": coordinator.watch_paused})
            return
        match = RUN_PATH.fullmatch(path)
        if not match:
            self.json(404, {"error": "Path not found."})
            return
        run_id, action = match.groups()
        run = coordinator.store.run(run_id)
        if not run or action == "stop":
            self.json(404, {"error": "Run not found."})
        elif not action:
            self.json(200, run)
        elif action in ARTIFACTS:
            raw = coordinator.store.artifact(run_id, action)
            if raw:
                name, kind = ARTIFACTS[action]
                self.send(200, raw, kind, name)
            else:
                self.json(404, {"error": "This run does not have that artifact."})
        elif action == "verify":
            invite, reply = (coordinator.store.artifact(run_id, key) for key in ("invite", "reply"))
            self.json(200, {"valid": verify_certificate(receipt(run), run["events"], invite, reply), "tail": run["tail"],
                            "checks": ["trace chain", "decision replay", "calendar and MIME bytes" if invite else "MIME reply" if reply else "outcome"]})
        elif action == "bundle":
            if run["state"] == "running":
                self.json(409, {"error": "The run is still active."})
                return
            buffer = BytesIO()
            with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as proof:
                proof.writestr("receipt.json", canonical(receipt(run)) + "\n")
                proof.writestr("trace.jsonl", trace_bytes(run))
                for key, (filename, _) in ARTIFACTS.items():
                    if data := coordinator.store.artifact(run_id, key):
                        proof.writestr(filename, data)
            self.send(200, buffer.getvalue(), "application/zip", f"rebook-{run_id}.zip")
        elif action == "trace":
            self.send(200, trace_bytes(run), "application/x-ndjson", f"{run_id}.jsonl")
        elif action == "receipt":
            self.send(200, canonical(receipt(run)).encode(), "application/json", "receipt.json")

    def do_POST(self):
        if not self.local(write=True):
            return
        path = urlsplit(self.path).path
        coordinator = self.server.coordinator
        try:
            if path == "/api/chat":
                raw = json.loads(self.get_body(8192, "application/json"))
                if not isinstance(raw, dict) or set(raw) != {"id", "text"}:
                    raise ValueError("Send a chat message with an ID and text.")
                value = coordinator.chat_message(raw["id"], raw["text"])
                self.json(202 if value["run"] else 200, value)
                return
            if path == "/api/chat/new":
                self.get_body(32, "application/json")
                self.json(200, coordinator.reset_chat())
                return
            if path == "/api/proof":
                raw = self.get_body(MAX_PROOF_FILE, "application/zip")
                try:
                    valid = verify_proof_zip(BytesIO(raw))
                except (OSError, ValueError, KeyError, BadZipFile, RuntimeError):
                    valid = False
                self.json(200, {"valid": valid})
                return
            if path == "/api/watch/resume" and self.server.scan_inbox:
                self.get_body(32, "application/json")
                coordinator.resume_watch()
                self.json(200, {"watch_paused": False})
                return
            if path == "/api/inbox":
                job = coordinator.launch("import", raw=self.get_body(MAX_MAIL, "message/rfc822"), observe=True)
            elif path == "/api/run":
                data = json.loads(self.get_body(1024, "application/json"))
                if not isinstance(data, dict) or data.keys() - {"scenario", "engine", "busy_until"}:
                    raise ValueError("Unexpected scenario fields.")
                scenario, engine, busy = data.get("scenario", "desk"), data.get("engine", "rules"), data.get("busy_until")
                if not isinstance(scenario, str) or not isinstance(engine, str) or (busy is not None and not isinstance(busy, str)):
                    raise ValueError("Unexpected scenario fields.")
                if engine == "hosted" and not can_host():
                    raise ValueError("This desk does not have a hosted classifier key.")
                job = coordinator.launch(scenario, engine=engine, busy_until=busy, observe=True)
            else:
                match = RUN_PATH.fullmatch(path)
                if not match or match[2] != "stop":
                    self.json(404, {"error": "Path not found."})
                    return
                self.get_body(32, "application/json")
                ok = coordinator.stop(match[1], pause_watch=self.server.scan_inbox is not None)
                self.json(202 if ok else 409, {"accepted": True} if ok else {"error": "The run already ended."})
                return
            self.json(202, {"id": job.id})
        except Busy as exc:
            self.json(409, {"error": str(exc)})
        except (ValueError, UnicodeError, TimeoutError) as exc:
            self.json(400, {"error": str(exc) if path.startswith("/api/chat") and not isinstance(exc, (UnicodeError, json.JSONDecodeError))
                            else "Check the input, format, and size. Imported mail must be an .eml under 48 KB."})
