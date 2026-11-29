"""Measure an independently labeled scheduling workload with no provider or demo delays."""

import argparse
import json
import platform
import tempfile
import time
from pathlib import Path
from statistics import median, quantiles

from rebook.agent import Coordinator
from rebook.domain import fixture, sample_mail
from rebook.receipts import verify_certificate
from rebook.web import receipt


# Expected UTC slots and review reasons are specified here, not obtained from the planner.
CASES = [
    ("two-days", "Could we move our Studio check-in to Tuesday or Wednesday between 2 pm and 5 pm London time?", "01T15:00"),
    ("new-york", "Please move our check-in to Wednesday from 10:15 to 11:30 New York time.", "02T15:15"),
    ("absolute-date", "Could you reschedule our call to 2026-12-01 from 14:30–16:00 Europe/London?", "01T15:00"),
    ("tomorrow", "Please move the meeting to tomorrow from 10:15 to 11:15 New York time.", "01T15:15"),
    ("weekday-abbreviation", "Could we shift our meeting to Fri from 09:00 to 10:00 America/New_York?", "04T14:00"),
    ("iana-zone", "Please reschedule our call to Wednesday from 15:30 to 16:30 Europe/London.", "02T15:30"),
    ("continental-europe", "Hi Alex, could we move the Studio check-in to Thursday between 3 pm and 5 pm Berlin time?", "03T14:00"),
    ("half-hour-offset", "Please move our meeting to Wednesday between 20:00 and 22:00 India time.", "02T15:00"),
    ("earliest-of-alternatives", "Could we move our meeting to Wednesday or Tuesday between 15:00 and 17:00 UTC?", "01T15:00"),
    ("next-week", "Could we rebook it for next week, Monday from 09:30 to 10:30 Toronto time?", "07T14:30"),
    ("midnight-offset", "Could you shift our meeting to Wednesday between 01:00 and 03:00 Australia/Sydney?", "01T15:00"),
    ("original-slot-excluded", "Please move this meeting to Tuesday from 16:00 to 17:00 London time.", "01T16:15"),
    ("duration-preserved", "Please move our check-in to Wednesday from 15:30 to 16:30 UTC for 30 minutes.", "02T15:30"),
    ("quoted-history", "Please move our call to Thursday between 15:00 and 16:00 London time.\n\n> Would Wednesday from 14:00 to 15:00 London time work?", "03T15:00"),
    ("exact-time", "Can you move our check-in to Wednesday at 3:30 pm London time?", "02T15:30"),
    ("comma-range", "Can we move our check-in to Wednesday, 15:30–16:30 London time?", "02T15:30"),
    ("busy-all-window", "Please move our meeting to Wednesday from 09:30 to 10:00 New York time.", "NO_SHARED_SLOT"),
    ("focus-block", "Please move our call to Tuesday from 14:00 to 14:30 UTC.", "NO_SHARED_SLOT"),
    ("minimum-notice", "Please move our call to Monday from 09:00 to 09:30 New York time.", "NO_SHARED_SLOT"),
    ("weekend", "Please move our call to Saturday from 15:00 to 16:00 UTC.", "NO_SHARED_SLOT"),
    ("vague-window", "Could we move our meeting to sometime after lunch?", "WINDOW_UNCLEAR"),
    ("no-time-zone", "Could we move our meeting to Wednesday between 10 am and 11 am?", "WINDOW_UNCLEAR"),
    ("unrecognized-zone", "Could we move our meeting to Wednesday between 10:00 and 11:00 Europe/Mars?", "WINDOW_UNCLEAR"),
    ("reversed-window", "Please move our call to Wednesday between 16:00 and 14:00 UTC.", "WINDOW_UNCLEAR"),
    ("conflicting-constraint", "Please move our call to Wednesday between 15:00 and 17:00 UTC, except after 16:00.", "WINDOW_CONFLICT"),
    ("conflicting-zone", "Please move our call to Wednesday between 15:00 and 17:00 London time (EST).", "WINDOW_CONFLICT"),
    ("two-different-windows", "Please move our call to Wednesday from 15:00 to 16:00 UTC or Thursday from 16:00 to 17:00 UTC.", "WINDOW_UNCLEAR"),
    ("competing-inexact-time", "Can you move our check-in to Wednesday at 3:30 pm London time or 4?", "WINDOW_CONFLICT"),
    ("unspecified-period", "Please move our meeting to Wednesday at 3 London time.", "WINDOW_UNCLEAR"),
    ("wrong-duration", "Please move our call to Wednesday between 15:00 and 17:00 UTC for 45 minutes.", "DURATION_CHANGE"),
    ("different-meeting", "Please move our Budget review to Wednesday between 15:00 and 17:00 UTC.", "EVENT_TARGET_UNCLEAR"),
    ("outside-horizon", "Please move our call to 2026-12-31 from 15:00 to 16:00 UTC.", "WINDOW_OUTSIDE_HORIZON"),
    ("unknown-intent", "We talked about rescheduling our meeting to Thursday from 15:00 to 16:00 UTC.", "INTENT_UNCLEAR"),
    ("wrong-sender", "Please move our meeting to Thursday from 15:00 to 16:00 UTC.", "THREAD_SCOPE"),
    ("malformed-message", "", "MAIL_ENCODING"),
]
STUDY_CASES = ("two-days", "new-york", "busy-all-window", "vague-window", "conflicting-zone")


def case_mail(case, body):
    if case == "malformed-message":
        return b"This message has no usable envelope"
    return sample_mail(body=body, sender="stranger@notes.test" if case == "wrong-sender" else None,
                       mid=f"<{case}@rebook.test>")


def write_study_inputs(path):
    bodies = {case: body for case, body, _ in CASES}
    path.mkdir(parents=True, exist_ok=False)
    for index, case in enumerate(STUDY_CASES, 1):
        (path / f"{index:02d}-{case}.eml").write_bytes(case_mail(case, bodies[case]))


def evaluate_workload():
    rows = []
    with tempfile.TemporaryDirectory(prefix="rebook-workload-") as sandbox:
        for case, body, expected in CASES:
            desk = Coordinator(Path(sandbox) / f"{case}.sqlite3")
            try:
                raw = case_mail(case, body)
                started = time.perf_counter()
                job = desk.launch("import", raw=raw)
                job.thread.join(6)
                if job.thread.is_alive():
                    raise RuntimeError(f"{case} did not finish")
                elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
                run = desk.store.run(job.id)
                output = run["output"]
                invite, reply = (desk.store.artifact(job.id, key) for key in ("invite", "reply"))
                verified = verify_certificate(receipt(run), run["events"], invite, reply)
                if expected[0].isdigit():
                    expected = fixture(expected)
                    passed = (run["state"] == "complete" and output["after"]["start"] == expected
                              and output["after"]["outbox_count"] == 1 and bool(invite and reply))
                else:
                    passed = (run["state"] == "review" and run["reason"] == expected and
                              output["before"] == output["after"] and not invite and not reply)
                rows.append({"case": case, "expected": expected, "observed": output["after"]["start"] if run["state"] == "complete" else run["reason"],
                             "state": run["state"], "new_outbox_messages": output["after"]["outbox_count"] - output["before"]["outbox_count"],
                             "receipt_verified": verified, "passed": bool(passed and verified), "ms": elapsed_ms})
            finally:
                desk.close()
    elapsed = [case["ms"] for case in rows]
    return {"platform": platform.system(), "python": platform.python_version(), "sample": "hand-labeled synthetic inbox",
            "cases": len(rows), "passed": sum(row["passed"] for row in rows),
            "updates": sum(row["state"] == "complete" for row in rows), "reviews": sum(row["state"] == "review" for row in rows),
            "wrong_writes": sum(not row["passed"] and row["new_outbox_messages"] != 0 for row in rows),
            "median_ms": round(median(elapsed), 1), "p95_ms": round(quantiles(elapsed, n=20, method="inclusive")[18], 1), "results": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--study-inputs", type=Path, help="write the five organizer-study inputs and exit")
    args = parser.parse_args()
    if args.study_inputs:
        write_study_inputs(args.study_inputs)
        raise SystemExit(0)
    summary = evaluate_workload()
    if args.report:
        with args.report.open("x", encoding="utf-8") as out:
            out.write(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({key: value for key, value in summary.items() if key != "results"}, indent=2))
    for row in summary["results"]:
        if not row["passed"]:
            print(f"{row['case']}: expected {row['expected']}, observed {row['observed']}")
    raise SystemExit(summary["passed"] != summary["cases"])
