"""Portable calendar/mail artifacts and independent audit verification."""

import json
import re
from datetime import timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from . import chat
from .domain import Review, Window, blocks_for, digest, evaluate, person, proposal_busy, screen, utc

GENESIS = "0" * 64
TERMINAL = {"COMMITTED", "PROPOSED", "FILED", "REVIEW", "DUPLICATE", "STOPPED", "FAILED", "RECOVERED"}
STATES = {"COMMITTED": "complete", "PROPOSED": "proposed", "FILED": "filed", "REVIEW": "review",
          "DUPLICATE": "duplicate", "STOPPED": "stopped", "FAILED": "failed", "RECOVERED": "failed"}
ARTIFACTS = {"invite": ("updated-invite.ics", "text/calendar"), "reply": ("sandbox-reply.eml", "message/rfc822")}
MAX_PROOF_FILE = 4 * 1024 * 1024


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def fingerprint(value):
    return digest(canonical(value).encode())


def calendar_time(value):
    return utc(value).strftime("%Y%m%dT%H%M%SZ")


def ical_text(value):
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def ical_fold(line):
    current = bytearray()
    lines = []
    for char in line:
        encoded = char.encode("utf-8")
        if len(current) + len(encoded) > 75:
            lines.append(bytes(current))
            current = bytearray(b" ")
        current.extend(encoded)
    return b"\r\n".join([*lines, bytes(current)])


def calendar_invite(event, at):
    values = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Rebook//Calendar Sandbox//EN",
              "CALSCALE:GREGORIAN", "METHOD:REQUEST", "BEGIN:VEVENT", f"UID:{event['uid']}",
              f"DTSTAMP:{calendar_time(at)}", f"DTSTART:{calendar_time(event['start'])}",
              f"DTEND:{calendar_time(event['end'])}", f"SEQUENCE:{event['version']}",
              f"SUMMARY:{ical_text(event['title'])}", f"ORGANIZER:mailto:{event['organizer']}",
              f"ATTENDEE;RSVP=TRUE:mailto:{event['attendee']}", "STATUS:CONFIRMED", "END:VEVENT", "END:VCALENDAR"]
    return b"\r\n".join(map(ical_fold, values)) + b"\r\n"


def time_label(start, end, zone):
    first, last = (utc(value).astimezone(ZoneInfo(zone)) for value in (start, end))
    return f"{first:%a, %d %b}, {first:%H:%M}–{last:%H:%M}"


def render_reply(event, chat_action=None):
    a, b = event["start"], event["end"]
    host, guest = person(event, "host"), person(event, "guest")
    host_time, guest_time = (time_label(a, b, profile["zone"]) for profile in (host, guest))
    verb = "scheduled" if chat_action == "create" else "moved"
    attachment = "calendar invite" if chat_action == "create" else "updated invite"
    return (f"Hi {guest['name']},\n\nI {verb} our {event['title']} to {guest_time} {guest['label']} time "
            f"({host_time} {host['label']} time). The {attachment} is attached.\n\n"
            f"Rebook • Automated calendar update from {host['name']}'s sandbox\n")


def mail_artifact(event, invite, run_id, at, in_reply_to, *, chat_action=None):
    message = EmailMessage(policy=policy.SMTP)
    message["From"] = event["organizer"]
    message["To"] = event["attendee"]
    prefix = "Invitation" if chat_action == "create" else "Updated" if chat_action else "Re"
    message["Subject"] = f"{prefix}: {event['title']}"
    message["Date"] = utc(at)
    message["Message-ID"] = event["thread"] if chat_action == "create" else f"<reply-{run_id}@rebook.test>"
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
        message["References"] = f"{event['thread']} {in_reply_to}"
    message["Auto-Submitted"] = "auto-generated" if chat_action else "auto-replied"
    message["X-Rebook-Transport"] = "sandbox"
    # Quoted-printable keeps naturally long Unicode lines below the SMTP line limit without changing content.
    message.set_content(render_reply(event, chat_action), cte="quoted-printable")
    message.add_attachment(invite, maintype="text", subtype="calendar", filename="updated-invite.ics",
                           params={"method": "REQUEST"})
    message.set_boundary(f"rebook-{run_id}")
    return message.as_bytes()


def verify_delivery(event, invite, reply, in_reply_to, *, chat_action=None):
    lines = re.sub(r"\r\n[ \t]", "", invite.decode("utf-8")).splitlines()
    required = {
        "METHOD:REQUEST", f"UID:{event['uid']}", f"DTSTART:{calendar_time(event['start'])}",
        f"DTEND:{calendar_time(event['end'])}", f"SEQUENCE:{event['version']}",
        f"ATTENDEE;RSVP=TRUE:mailto:{event['attendee']}", f"ORGANIZER:mailto:{event['organizer']}",
    }
    msg = BytesParser(policy=policy.default).parsebytes(reply)
    attachments = list(msg.iter_attachments())
    body = msg.get_body(preferencelist=("plain",))
    sole = {"To": event["attendee"], "From": event["organizer"], "X-Rebook-Transport": "sandbox"}
    if chat_action:
        sole.update({"Auto-Submitted": "auto-generated", "Subject": f"{'Invitation' if chat_action == 'create' else 'Updated'}: {event['title']}"})
        if chat_action == "create":
            sole["Message-ID"] = event["thread"]
        required.add(f"SUMMARY:{ical_text(event['title'])}")
    if in_reply_to:
        sole.update({"In-Reply-To": in_reply_to, "References": f"{event['thread']} {in_reply_to}"})
    return (all(lines.count(line) == 1 for line in required) and not msg.defects
            and all(len(msg.get_all(key, [])) == 1 and " ".join(str(msg[key]).split()) == " ".join(value.split()) for key, value in sole.items())
            and (in_reply_to or not (msg.get_all("In-Reply-To") or msg.get_all("References")))
            and not msg.get_all("Bcc") and not msg.get_all("Cc")
            and body and body.get_content().replace("\r\n", "\n") == render_reply(event, chat_action)
            and len(attachments) == 1 and attachments[0].get_content_type() == "text/calendar"
            and attachments[0].get_payload(decode=True) == invite)


def verify_trace(events, anchored=None):
    previous = GENESIS
    try:
        if not events or events[0]["kind"] != "RECEIVED":
            return False
        run = events[0]["run"]
        for seq, event in enumerate(events, 1):
            actual = event["hash"]
            if event["run"] != run or event["seq"] != seq or event["prev"] != previous:
                return False
            if (event["kind"] in TERMINAL and seq != len(events)
                    or fingerprint({k: v for k, v in event.items() if k != "hash"}) != actual):
                return False
            previous = actual
        return events[-1]["kind"] in TERMINAL and (anchored is None or previous == anchored)
    except (KeyError, TypeError, AttributeError, ValueError):
        return False


def verify_run(events, anchored, invite=None, reply=None):
    """Replay the policy inputs; separately check the persisted outputs of a successful move."""
    if not anchored or not verify_trace(events, anchored):
        return False
    try:
        final = events[-1]
        kind, result = final["kind"], final["data"]
        source = next((row["data"] for row in events if row["kind"] == "REQUEST"), None)
        plan = source.get("plan") if source else None
        if plan and (source["mode"] != "chat" or plan["windows"] != source["windows"]):
            return False
        windows = [Window(**window) for window in source["windows"]] if source else []
        as_of = utc(source["as_of"]) if source else None
        calend = None
        choices = []
        picked = None
        approved = None
        approved_board = None
        candidates = []
        for row in events:
            stage, data = row["kind"], row["data"]
            if stage == "CALENDARS":
                calend = data
            elif stage == "SCAN":
                scan_time = utc(data["at_used"]) if "at_used" in data else as_of
                if plan:
                    checks = chat.scan(plan, calend, scan_time)
                elif source["mode"] == "proposal":
                    checks = evaluate(windows, proposal_busy(calend), None, scan_time,
                                      duration=timedelta(minutes=source["minutes"]), guest_zone=windows[0].zone,
                                      host_policy=person(calend["event"], "host"))
                else:
                    moving = chat.by_uid(calend, source.get("target", calend["event"]["uid"]))
                    if not moving:
                        return False
                    checks = evaluate(windows, blocks_for(calend, moving), moving, scan_time)
                if checks != data["candidates"]:
                    return False
                choices = [slot for slot in checks if slot["reason"] == "OPEN"]
                candidates = checks
            elif stage == "CHOSEN":
                if not choices or choices[0] != data["slot"]:
                    return False
                picked = data["slot"]
            elif stage == "COLLISION" and data.get("source") == "second_calendar_process":
                if (not picked or (data["start"], data["end"]) != (picked["start"], picked["end"])
                        or data["writer_pid"] == events[0]["data"]["agent_pid"]):
                    return False
            elif stage in {"WRITE_REJECTED", "COMMIT_CHECK"}:
                board = data["board"]
                pair = (data["start"], data["end"])
                if not picked or pair != (picked["start"], picked["end"]):
                    return False
                checked_at = utc(data["checked_at"]) if "checked_at" in data else as_of
                if plan:
                    target, busy, host, guest = chat.context(plan, board)
                    reason = screen(*pair, windows, busy, target, checked_at, host_policy=host, guest_policy=guest)
                else:
                    moving = chat.by_uid(board, source.get("target", board["event"]["uid"]))
                    if not moving or moving != chat.by_uid(calend, moving["uid"]):
                        return False
                    reason = screen(*pair, windows, blocks_for(board, moving), moving, checked_at)
                if reason != data["reason"] or (reason == "OPEN") != (stage == "COMMIT_CHECK"):
                    return False
                approved = pair if stage == "COMMIT_CHECK" else None
                approved_board = board if approved else None
        if kind == "PROPOSED":
            return (bool(choices) and result["options"] == (chat.options(candidates) if plan else choices[:3]) and not invite and not reply
                    and result["before"] == result["after"])
        if kind != "COMMITTED":
            return invite is None and reply is None and ("before" not in result or result["before"] == result["after"])
        before, after = result["before"], result["after"]
        if plan:
            if not approved or approved_board is None or plan["action"] not in {"create", "move"}:
                return False
            expected = chat.revised_event(plan, approved_board, picked, final["run"])
            old = chat.context(plan, approved_board)[0]
            primary = approved_board["event"]
            updated_primary = expected if expected["uid"] == primary["uid"] else primary
            state_fields = ("version", "start", "end")
            return bool(expected == result["event"] and old == result["old_event"] and result["chat_action"] == plan["action"]
                        and approved == (expected["start"], expected["end"])
                        and all(before[k] == primary[k] and after[k] == updated_primary[k] for k in state_fields)
                        and after["outbox_count"] == before["outbox_count"] + 1
                        and invite and reply and digest(invite) == result["invite_sha256"] and digest(reply) == result["reply_sha256"]
                        and verify_delivery(expected, invite, reply, None, chat_action=plan["action"]))
        original = chat.by_uid(calend, source.get("target", calend["event"]["uid"]))
        if not (approved == (after["start"], after["end"])
                and (before["start"], before["end"], before["version"]) == (original["start"], original["end"], original["version"])
                and after["version"] == before["version"] + 1 and after["outbox_count"] == before["outbox_count"] + 1
                and invite and reply and digest(invite) == result["invite_sha256"] and digest(reply) == result["reply_sha256"]):
            return False
        revised = {**original, "start": after["start"], "end": after["end"], "version": after["version"]}
        if "event" in result and (revised != result["event"] or original != result["old_event"]):
            return False
        return bool(verify_delivery(revised, invite, reply, result["reply_to_message"]))
    except (Review, KeyError, TypeError, ValueError, AttributeError, IndexError):
        return False


def verify_certificate(certificate, events, invite=None, reply=None):
    try:
        first, final = events[0], events[-1]
        if certificate != {
            "format": "rebook-receipt/1", "run": first["run"], "engine": first["data"]["engine"],
            "scenario": first["data"]["scenario"], "state": STATES[final["kind"]], "tail": final["hash"],
            "outcome": {key: value for key, value in final["data"].items() if key != "reason"},
        }:
            return False
        return verify_run(events, certificate["tail"], invite, reply)
    except (KeyError, TypeError, AttributeError, IndexError):
        return False


def read_proof_member(source):
    with source as stream:
        data = stream.read(MAX_PROOF_FILE + 1)
    if len(data) > MAX_PROOF_FILE:
        raise ValueError("A proof file exceeds 4 MB.")
    return data


def verify_proof_parts(read):
    certificate = json.loads(read("receipt.json"))
    events = [json.loads(line) for line in read("trace.jsonl").splitlines()]
    artifacts = [read(filename, optional=True) for filename, _ in ARTIFACTS.values()]
    return verify_certificate(certificate, events, *artifacts)


def verify_proof_zip(source):
    with ZipFile(source) as archive:
        names = archive.namelist()
        expected = {"receipt.json", "trace.jsonl", *(name for name, _ in ARTIFACTS.values())}
        if len(names) != len(set(names)) or set(names) - expected:
            return False

        def read(name, *, optional=False):
            return None if optional and name not in names else read_proof_member(archive.open(name))

        return verify_proof_parts(read)
