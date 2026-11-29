"""Exercise a real watched inbox across a forced exit; verify the exported chain offline."""

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from email import policy
from email.parser import BytesParser
from pathlib import Path

from rebook.__main__ import export_run, verify_proof
from rebook.domain import digest, sample_mail
from rebook.receipts import offer_terms
from rebook.store import Store, now_stamp

# Fault injection only in the harness. Run normal intake and writes, exit before SQLite commits.
CRASH_WATCH = """
import os
from rebook.__main__ import main
from rebook.store import Store
finish = Store.finish

def exit_before_commit(db, run, state, kind, reason, output):
    finish(db, run, state, kind, reason, output)
    if kind == 'COMMITTED' and output['reply_to_message'] == '<watch-acceptance@rebook.test>':
        os._exit(73)

Store.finish = staticmethod(exit_before_commit)
raise SystemExit(main())
"""

ORIGINAL = "2026-12-01T16:00:00Z"
OFFERED = "2026-12-01T15:30:00Z"
RECOVERED = "2026-12-02T15:15:00Z"
FINAL = "2026-12-03T15:00:00Z"
# label, terminal state, terminal reason, saved start, invite version, cumulative outbox size
EXPECTED = (
    ("offer", "proposed", "ALTERNATIVES_OFFERED", ORIGINAL, 0, 1),
    ("wrong-sender", "review", "THREAD_SCOPE", ORIGINAL, 0, 1),
    ("chosen", "complete", "RESCHEDULED", OFFERED, 1, 2),
    ("stale-choice", "review", "OFFER_STALE", OFFERED, 1, 2),
    ("newsletter", "filed", "READING_LIST", OFFERED, 1, 2),
    ("automated", "review", "AUTOMATED_MAIL", OFFERED, 1, 2),
    ("malformed", "review", "MAIL_ENCODING", OFFERED, 1, 2),
    ("interrupted", "failed", "INTERRUPTED", OFFERED, 1, 2),
    ("recovered", "complete", "RESCHEDULED", RECOVERED, 2, 3),
    ("next-delivery", "complete", "RESCHEDULED", FINAL, 3, 4),
)


def wait_for(check, message):
    until = time.monotonic() + 12
    while time.monotonic() < until:
        if result := check():
            return result
        time.sleep(.04)
    raise RuntimeError(message)


@contextmanager
def watcher(store, inbox, *, crash=False):
    cmd = [sys.executable, "-c", CRASH_WATCH] if crash else [sys.executable, "-m", "rebook"]
    log = store.path.parent / "watch.log"
    with log.open("wb") as output:
        process = subprocess.Popen([*cmd, "--db", str(store.path), "watch", str(inbox)], stdout=output, stderr=output)
        try:
            # A Windows virtualenv can launch Python in a separate process from its redirector.
            ready = wait_for(lambda: re.search(r"Watching for \.eml files \(PID (\d+)\)",
                                               log.read_text(encoding="utf-8", errors="replace")),
                             "Watcher did not announce readiness")
            yield process, int(ready[1])
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=8)


def deliver(inbox, name, raw):
    staging = inbox.parent / "delivery.tmp"
    staging.write_bytes(raw)
    staging.replace(inbox / f"{name}.eml")


def snapshot(store):
    with closing(store.open()) as db:
        return (store.delivery_state(db, "desk"), db.execute("SELECT COUNT(*) FROM reading").fetchone()[0],
                db.execute("SELECT COUNT(*) FROM runs").fetchone()[0])


def capture(root):
    root.mkdir(parents=True, exist_ok=True)
    result = {"kind": "continuous, keyless watched sandbox", "started_at": now_stamp(), "deliveries": [], "runs": []}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="rebook-inbox-proof-") as scratch:
        sandbox = Path(scratch)
        inbox = sandbox / "incoming"
        inbox.mkdir()
        store = Store(sandbox / "workspace.sqlite3")

        def arrival(name, raw):
            label = f"{len(result['deliveries']) + 1:02d}-{name}"
            result["deliveries"].append({"input": label, "sha256": digest(raw), "at": now_stamp()})
            deliver(inbox, label, raw)
            return digest(raw)

        def record(label, sha):
            def terminal():
                # On fast disks the interrupted attempt and its retry can both be terminal by now.
                for row in reversed(store.latest()):
                    if row["state"] != "running" and row["id"] not in seen:
                        run = store.run(row["id"])
                        if run["input_sha"] == sha:
                            return run
                return None

            run = wait_for(terminal, f"Missing run for {label}")
            seen.add(run["id"])
            export_run(store, run, root / label)
            result["runs"].append({"proof": label, "run": run["id"], "state": run["state"], "reason": run["reason"],
                                   "after": run["output"]["after"], "sha256": sha})
            return run

        seen = set()
        raw = Path("examples/busy-slot.eml").read_bytes()
        restart_mail = Path("examples/watched-request.eml").read_bytes()
        with watcher(store, inbox, crash=True) as (first, pid):
            result["first_watcher_pid"] = pid
            offer = record("offer", arrival("busy-slot", raw))
            arrival("duplicate-request", raw)
            offer_bytes = store.artifact(offer["id"], "reply")
            parent = str(BytesParser(policy=policy.default).parsebytes(offer_bytes)["Message-ID"])

            def choice(number, name, sender=None):
                return sample_mail(body=f"Option {number}.", mid=f"<{name}@rebook.test>", sender=sender, thread=parent)

            record("wrong-sender", arrival("wrong-sender", choice(2, "out-of-scope", "visitor@rebook.test")))
            selected = choice(2, "choose-slot")
            record("chosen", arrival("choice", selected))
            arrival("duplicate-choice", selected)
            record("stale-choice", arrival("stale-choice", choice(3, "stale-choice")))
            newsletter = sample_mail(body="Weekly studio notes and upcoming events.", mid="<newsletter@rebook.test>", thread=None)
            record("newsletter", arrival("newsletter", b"List-Id: <weekly.rebook.test>\r\n" + newsletter))
            auto = sample_mail(body="Please move our check-in to Wednesday at 4 pm London time.", mid="<auto@rebook.test>")
            record("automated", arrival("automated", b"Auto-Submitted: auto-replied\r\n" + auto))
            record("malformed", arrival("malformed", b"This is not a valid mail envelope.\r\n"))
            cut_sha = arrival("crash-before-commit", restart_mail)
            if first.wait(timeout=12) != 73:
                raise RuntimeError("Forced exit did not reach the pre-commit boundary")
            after_crash, reading, count = snapshot(store)
            if (after_crash["start"], after_crash["version"], after_crash["outbox_count"], reading, count) != (OFFERED, 1, 2, 1, 8):
                raise RuntimeError(f"Unexpected persisted state after the forced exit: {after_crash}")
            result["after_crash_before_restart"] = after_crash
            result["forced_exit_code"] = first.returncode

        with watcher(store, inbox) as (_, pid):
            result["resumed_watcher_pid"] = pid
            record("interrupted", cut_sha)
            record("recovered", cut_sha)
            arrival("redelivery-after-commit", restart_mail)
        with watcher(store, inbox) as (_, pid):
            result["post_commit_restart_pid"] = pid
            next_mail = sample_mail(body="Can we move our check-in to Thursday, 15:00–16:00 London time?", mid="<next-request@rebook.test>")
            record("next-delivery", arrival("next-delivery", next_mail))
            final, reading, count = snapshot(store)
            if (final["start"], final["version"], final["outbox_count"], reading, count) != (FINAL, 3, 4, 1, len(EXPECTED)):
                raise RuntimeError(f"Unexpected final workspace: {final}, reading={reading}, runs={count}")
            result["reading_entries"] = reading
    result["elapsed_seconds"] = round(time.monotonic() - started, 2)
    (root / "summary.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


def verify_recording(root):
    summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    deliveries, rows = summary["deliveries"], summary["runs"]
    if len(deliveries) != 12 or len(rows) != len(EXPECTED) or {row["proof"] for row in rows} != {row[0] for row in EXPECTED}:
        raise ValueError("Incomplete inbox recording")
    certs, traces = {}, {}
    for row, (label, state, reason, start, version, count) in zip(rows, EXPECTED):
        directory = root / label
        cert = certs[label] = json.loads((directory / "receipt.json").read_text(encoding="utf-8"))
        events = traces[label] = [json.loads(line) for line in (directory / "trace.jsonl").read_bytes().splitlines()]
        first, last = events[0]["data"], events[-1]["data"]
        after = cert["outcome"]["after"]
        if (not verify_proof(directory) or first["watched"] is not True or cert["engine"] != "rules"
                or row != {"proof": label, "run": cert["run"], "state": cert["state"], "reason": last["reason"],
                           "after": after, "sha256": first["input_sha256"]}
                or (row["state"], row["reason"], after["start"], after["version"], after["outbox_count"]) != (state, reason, start, version, count)):
            raise ValueError(f"Run does not verify: {label}")
    offer = certs["offer"]
    selected = next(event["data"] for event in traces["chosen"] if event["kind"] == "REQUEST")
    interrupted, recovered = traces["interrupted"], traces["recovered"]
    pids = [summary[key] for key in ("first_watcher_pid", "resumed_watcher_pid", "post_commit_restart_pid")]
    input_order = [rows[index]["sha256"] for index in (0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 7, 9)]
    arrivals = (0, 2, 3, 5, 6, 7, 8, 9, 9, 11)
    intake = [traces[row["proof"]][0] for row in rows]
    if (selected["offer"] != offer_terms(offer["run"], offer["tail"], offer["outcome"])
            or selected["choice"] != 2 or rows[7]["sha256"] != rows[8]["sha256"]
            or interrupted[-1]["kind"] != "RECOVERED" or recovered[-1]["kind"] != "COMMITTED"
            or certs["interrupted"]["outcome"]["after"] != summary["after_crash_before_restart"]
            or certs["recovered"]["outcome"]["before"] != summary["after_crash_before_restart"]
            or [item["sha256"] for item in deliveries] != input_order or len(set(input_order)) != 9
            or any(event["at"] < deliveries[index]["at"] for event, index in zip(intake, arrivals))
            or len(set(pids)) != 3 or [event["data"]["agent_pid"] for event in intake] != [pids[0]] * 8 + pids[1:]
            or summary["forced_exit_code"] != 73 or summary["reading_entries"] != 1):
        raise ValueError("Offer, restart, or redelivery evidence does not match")
    return f"PASS: {len(deliveries)} deliveries, {len(rows)} verified receipts, 3 calendar updates, 4 sandbox replies, 3 redeliveries skipped."


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    paths = cli.add_mutually_exclusive_group()
    paths.add_argument("--output", type=Path, help="write receipts and summary to a new directory")
    paths.add_argument("--verify", type=Path, help="check a recording without its database")
    args = cli.parse_args()
    if args.verify:
        print(verify_recording(args.verify))
    elif args.output:
        if args.output.exists():
            cli.error("Choose a new evidence directory")
        capture(args.output)
        print(verify_recording(args.output))
    else:
        with tempfile.TemporaryDirectory(prefix="rebook-verify-") as folder:
            capture(Path(folder))
            print(verify_recording(Path(folder)))
