"""Run Rebook's desk, unattended CLI, or independent receipt verifier."""

import argparse
import json
import sys
import time
from pathlib import Path

from .agent import Busy, Coordinator, workspace
from .domain import MAX_MAIL, SCENARIOS, digest, sample_mail
from .receipts import canonical, verify_certificate
from .web import ARTIFACTS, DeskServer, receipt, trace_bytes


def export_run(store, run, directory):
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "receipt.json").write_text(canonical(receipt(run)) + "\n", encoding="utf-8")
    (directory / "trace.jsonl").write_bytes(trace_bytes(run))
    for key, (filename, _) in ARTIFACTS.items():
        if data := store.artifact(run["id"], key):
            (directory / filename).write_bytes(data)


def run_cli(coordinator, args):
    if args.command == "inbox":
        with args.file.open("rb") as source:
            raw = source.read(MAX_MAIL + 1)
        job = coordinator.launch("import", raw=raw)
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


def watch(coordinator, directory, once):
    root = directory.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Watch expects an inbox directory.")
    print("Watching for .eml files. Deliver via atomic rename; Ctrl+C stops watching.", flush=True)
    try:
        while True:
            for path in sorted(root.glob("*.eml")):
                try:
                    if not path.is_file() or path.is_symlink() or path.resolve().parent != root:
                        continue
                    with path.open("rb") as source:
                        raw = source.read(MAX_MAIL + 1)
                except OSError:
                    continue
                if not coordinator.store.inbox_seen(digest(raw)):
                    result = wait_for(coordinator, coordinator.launch("import", raw=raw))
                    if result:
                        return result
            if once:
                return 0
            time.sleep(0.7)
    except KeyboardInterrupt:
        coordinator.close()
        return 0


def parse():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(".rebook/desk.sqlite3"))
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="open the loopback-only operator desk")
    serve.add_argument("--port", type=int, default=8765)
    demo = commands.add_parser("demo", help="run a fixture through the live workflow")
    demo.add_argument("--scenario", choices=[name for name in SCENARIOS if name != "import"], default="desk")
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
    example = commands.add_parser("sample-email", help="write an example .eml to stdout")
    example.add_argument("--scenario", choices=[name for name in SCENARIOS if name != "import"], default="desk")
    example.add_argument("-o", "--output", type=Path)
    verify = commands.add_parser("verify", help="replay a receipt with no database or credentials")
    verify.add_argument("directory", type=Path)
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
            folder = args.directory
            certificate = json.loads((folder / "receipt.json").read_text(encoding="utf-8"))
            events = [json.loads(line) for line in (folder / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
            files = [folder / name for name, _ in ARTIFACTS.values()]
            valid = verify_certificate(certificate, events, *(file.read_bytes() if file.is_file() else None for file in files))
            print("Receipt verified: trace, policy replay, and persisted outcome." if valid else "Receipt verification failed.")
            return 0 if valid else 1
        with workspace(args.db):
            coordinator = Coordinator(args.db)
            if args.command == "watch":
                return watch(coordinator, args.directory, args.once)
            if args.command != "serve":
                return run_cli(coordinator, args)
            with DeskServer(args.port, coordinator) as server:
                print(f"Rebook desk: http://127.0.0.1:{server.server_port}", flush=True)
                try:
                    server.serve_forever(poll_interval=0.2)
                except KeyboardInterrupt:
                    pass
                finally:
                    coordinator.close()
            return 0
    except (Busy, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Rebook: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
