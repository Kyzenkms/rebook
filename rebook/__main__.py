"""Run Rebook's desk, unattended CLI, or independent receipt verifier."""

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from zipfile import BadZipFile

from .agent import Busy, Coordinator, workspace
from .domain import MAX_MAIL, SCENARIOS, digest, sample_mail
from .profile import load_profile
from .receipts import ARTIFACTS, calendar_time, canonical, read_proof_member, verify_certificate, verify_proof_parts, verify_proof_zip
from .web import DeskServer, receipt, trace_bytes


def export_run(store, run, directory):
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "receipt.json").write_text(canonical(receipt(run)) + "\n", encoding="utf-8")
    (directory / "trace.jsonl").write_bytes(trace_bytes(run))
    for key, (filename, _) in ARTIFACTS.items():
        if data := store.artifact(run["id"], key):
            (directory / filename).write_bytes(data)


def verify_proof(path):
    if path.is_dir():
        def read(name, *, optional=False):
            item = path / name
            return None if optional and not item.exists() else read_proof_member(item.open("rb"))

        return verify_proof_parts(read)
    return verify_proof_zip(path)


def email_bytes(path):
    with path.open("rb") as source:
        return source.read(MAX_MAIL + 1)


def run_cli(coordinator, args):
    if args.command == "inbox":
        job = coordinator.launch("import", raw=email_bytes(args.file))
    else:
        job = coordinator.launch(args.scenario, engine=args.engine, busy_until=args.guest_busy_until)
    return wait_for(coordinator, job, stop_in_flight=getattr(args, "stop_in_flight", False), proof_dir=args.proof_dir)


def wait_for(coordinator, job, *, stop_in_flight=False, proof_dir=None):
    seen = 0
    try:
        while True:
            row = coordinator.store.run(job.id)
            for event in row["events"][seen:]:
                print(f"{job.id} {event['seq']:02d} {event['kind']} {event['data'].get('reason', '')}", flush=True)
                if stop_in_flight and event["kind"] == "TOOL_WAIT":
                    coordinator.stop(job.id)
            seen = len(row["events"])
            if row["state"] != "running":
                break
            time.sleep(0.04)
    except KeyboardInterrupt:
        coordinator.stop(job.id)
        job.thread.join()
        row = coordinator.store.run(job.id)
    finally:
        coordinator.close()
    if proof_dir:
        export_run(coordinator.store, row, proof_dir)
    print(json.dumps({"run": row["id"], "state": row["state"], "reason": row["reason"], "outcome": row["output"]},
                     ensure_ascii=True, indent=2))
    return {"stopped": 3, "failed": 1}.get(row["state"], 0)


def inbox_root(directory):
    root = directory.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Watch expects an inbox directory.")
    return root


def accept_incoming(coordinator, root, *, observe=False):
    """Scan the canonical inbox returned by inbox_root."""
    if coordinator.watch_paused or (coordinator.current and not coordinator.current.finished):
        return None
    for path in sorted(root.glob("*.eml")):
        try:
            if not path.is_file() or path.is_symlink() or path.resolve().parent != root:
                continue
            raw = email_bytes(path)
        except OSError:
            continue
        if not coordinator.store.inbox_seen(digest(raw)):
            try:
                return coordinator.launch("import", raw=raw, observe=observe, watched=True)
            except Busy:
                return None
    return None


def watch(coordinator, directory, once, resume):
    root = inbox_root(directory)
    if resume:
        coordinator.resume_watch()
    elif coordinator.watch_paused:
        raise ValueError("Inbox is paused. Use watch --resume, or resume in the web desk.")
    print(f"Watching for .eml files (PID {os.getpid()}). Deliver via atomic rename; Ctrl+C stops watching.", flush=True)
    try:
        while True:
            if job := accept_incoming(coordinator, root):
                if result := wait_for(coordinator, job):
                    return result
            elif once:
                return 0
            else:
                time.sleep(0.7)
    except KeyboardInterrupt:
        coordinator.close()
        return 0


def judge_challenge(profile, file, proof):
    if profile and not file:
        raise ValueError("Provide a matching .eml for the custom profile.")
    raw = email_bytes(file) if file else sample_mail(
        body="Please move our check-in to Wednesday from 10:15 to 11:30 New York time.",
        mid="<judge-challenge@rebook.test>",
    )
    if proof and proof.exists():
        raise ValueError("Choose a new proof directory; existing receipts will not be overwritten.")
    with tempfile.TemporaryDirectory(prefix="rebook-challenge-") as directory:
        coordinator = Coordinator(Path(directory) / "challenge.sqlite3", profile)
        try:
            job = coordinator.launch("import", raw=raw, contest=True)
            job.thread.join()
            result = coordinator.store.run(job.id)
            events = result["events"]
            competing = next((event["data"] for event in events if event["kind"] == "COLLISION"), {})
            denied = next((event["data"] for event in events if event["kind"] == "WRITE_REJECTED"), {})
            invite, reply = (coordinator.store.artifact(job.id, key) for key in ("invite", "reply"))
            valid = verify_certificate(receipt(result), events, invite, reply)
            summary = {"run": job.id, "state": result["state"], "reason": result["reason"], "verified": valid,
                       "agent_pid": events[0]["data"]["agent_pid"], "calendar_writer_pid": competing.get("writer_pid"),
                       "stolen_slot": competing.get("start"), "write_blocked_by": denied.get("reason")}
            blocked = bool(competing and denied.get("start") == competing["start"] and denied.get("reason") == "GUEST_BUSY"
                           and summary["agent_pid"] != summary["calendar_writer_pid"])
            success = False
            if result["state"] == "complete" and valid and blocked:
                before, after = (result["output"][key] for key in ("before", "after"))
                old = f"DTSTART:{calendar_time(after['start'])}".encode()
                edit = invite.replace(old, f"DTSTART:{calendar_time(competing['start'])}".encode(), 1)
                bad_edit = edit != invite and not verify_certificate(receipt(result), events, edit, reply)
                second = coordinator.launch("import", raw=raw, contest=True)
                second.thread.join()
                duplicate = coordinator.store.run(second.id)
                deduped = (duplicate["state"] == "duplicate" and duplicate["output"]["after"] == after
                           and verify_certificate(receipt(duplicate), duplicate["events"]))
                deliveries = after["outbox_count"] - before["outbox_count"]
                success = bad_edit and deduped and deliveries == 1
                summary.update(new_slot=after["start"], new_replies=deliveries, edited_invite_rejected=bad_edit,
                               duplicate_kept_outbox_unchanged=deduped, duplicate_run=second.id)
                if proof:
                    export_run(coordinator.store, duplicate, proof / "duplicate")
            elif result["reason"] == "NO_SHARED_SLOT" and valid and blocked:
                success = result["output"]["before"] == result["output"]["after"]
                summary.update(new_replies=0, write_unchanged=success)
            if proof:
                export_run(coordinator.store, result, proof / "run")
                (proof / "challenge.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
            print(json.dumps(summary, indent=2))
            return 0 if success else 1
        finally:
            coordinator.close()


def parse():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(".rebook/desk.sqlite3"))
    parser.add_argument("--profile", type=Path, help="initialize a new desk with organizer-approved calendar JSON")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="open the loopback-only operator desk")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--watch", type=Path, help="process .eml arrivals while the desk is open")
    demo = commands.add_parser("demo", help="run a fixture through the live workflow")
    demo.add_argument("--scenario", choices=[name for name in SCENARIOS if name not in {"import", "chat"}], default="desk")
    demo.add_argument("--engine", choices=("rules", "hosted"), default="rules")
    demo.add_argument("--guest-busy-until", choices=("15:00", "15:30", "16:00", "16:30", "17:00"))
    demo.add_argument("--stop-in-flight", action="store_true", help="request stop when the first tool starts")
    demo.add_argument("--proof-dir", type=Path)
    inbox = commands.add_parser("inbox", help="deliver one .eml to the sandbox inbox")
    inbox.add_argument("file", type=Path)
    inbox.add_argument("--proof-dir", type=Path)
    watcher = commands.add_parser("watch", help="process newly delivered .eml files unattended")
    watcher.add_argument("directory", type=Path)
    watcher.add_argument("--once", action="store_true", help="scan once and exit")
    watcher.add_argument("--resume", action="store_true", help="resume a paused inbox before scanning")
    example = commands.add_parser("sample-email", help="write an example .eml to stdout")
    example.add_argument("--scenario", choices=[name for name in SCENARIOS if name not in {"import", "chat"}], default="desk")
    example.add_argument("-o", "--output", type=Path)
    verify = commands.add_parser("verify", help="replay a receipt folder or ZIP with no database or credentials")
    verify.add_argument("proof", type=Path)
    challenge = commands.add_parser("challenge", help="let a separate calendar process take the first chosen slot")
    challenge.add_argument("file", type=Path, nargs="?", help="your own request instead of the bundled challenge email")
    challenge.add_argument("--proof-dir", type=Path)
    return parser.parse_args()


def main():
    args = parse()
    try:
        if args.command == "sample-email":
            data = sample_mail(args.scenario)
            if args.output:
                with args.output.open("xb") as out:
                    out.write(data)
            else:
                sys.stdout.buffer.write(data)
            return 0
        if args.command == "verify":
            valid = verify_proof(args.proof)
            print("Receipt verified: trace, policy replay, and persisted outcome." if valid else "Receipt verification failed.")
            return 0 if valid else 1
        profile = load_profile(args.profile) if args.profile else None
        if args.command == "challenge":
            return judge_challenge(profile, args.file, args.proof_dir)
        with workspace(args.db):
            coordinator = Coordinator(args.db, profile)
            if args.command == "watch":
                return watch(coordinator, args.directory, args.once, args.resume)
            if args.command != "serve":
                return run_cli(coordinator, args)
            root = inbox_root(args.watch) if args.watch else None
            scan = (lambda: accept_incoming(coordinator, root, observe=True)) if root else None
            with DeskServer(args.port, coordinator, scan_inbox=scan) as server:
                print(f"Rebook desk: http://127.0.0.1:{server.server_port}", flush=True)
                try:
                    server.serve_forever(poll_interval=0.2)
                except KeyboardInterrupt:
                    pass
                finally:
                    coordinator.close()
            return 0
    except (Busy, OSError, ValueError, KeyError, TypeError, BadZipFile, RuntimeError) as exc:
        print(f"Rebook: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
