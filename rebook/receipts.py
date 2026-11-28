"""Portable calendar/mail artifacts and independent audit verification."""

import json
from datetime import timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from zoneinfo import ZoneInfo

from .domain import GUEST_ZONE, HOST_ZONE, Window, digest, evaluate, proposal_busy, screen, utc

GENESIS = "0" * 64
TERMINAL = {"COMMITTED", "PROPOSED", "FILED", "REVIEW", "DUPLICATE", "STOPPED", "FAILED", "RECOVERED"}
STATES = {"COMMITTED": "complete", "PROPOSED": "proposed", "FILED": "filed", "REVIEW": "review",
          "DUPLICATE": "duplicate", "STOPPED": "stopped", "FAILED": "failed", "RECOVERED": "failed"}


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def fingerprint(value):
    return digest(canonical(value).encode())


def calendar_time(value):
    return utc(value).strftime("%Y%m%dT%H%M%SZ")


def ical_text(value):
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def calendar_invite(event, at):
    values = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Rebook//Calendar Sandbox//EN",
              "CALSCALE:GREGORIAN", "METHOD:REQUEST", "BEGIN:VEVENT", f"UID:{event['uid']}",
              f"DTSTAMP:{calendar_time(at)}", f"DTSTART:{calendar_time(event['start'])}",
              f"DTEND:{calendar_time(event['end'])}", f"SEQUENCE:{event['version']}",
              f"SUMMARY:{ical_text(event['title'])}", f"ORGANIZER:mailto:{event['organizer']}",
              f"ATTENDEE;RSVP=TRUE:mailto:{event['attendee']}", "STATUS:CONFIRMED", "END:VEVENT", "END:VCALENDAR"]
    return ("\r\n".join(values) + "\r\n").encode("utf-8")


def time_label(start, end, zone):
    first, last = (utc(value).astimezone(ZoneInfo(zone)) for value in (start, end))
    return f"{first:%a, %d %b}, {first:%H:%M}–{last:%H:%M}"


def render_reply(event):
    a, b = event["start"], event["end"]
    host = time_label(a, b, HOST_ZONE)
    guest = time_label(a, b, GUEST_ZONE)
    return (f"Hi Maya,\n\nI moved our {event['title']} to {guest} London time "
            f"({host} New York time). The updated invite is attached.\n\n"
            "Rebook • Automated calendar update from Alex's sandbox\n")


def mail_artifact(event, invite, run_id, at, in_reply_to):
    message = EmailMessage(policy=policy.SMTP)
    message["From"] = event["organizer"]
    message["To"] = event["attendee"]
    message["Subject"] = f"Re: {event['title']}"
    message["Date"] = utc(at)
    message["Message-ID"] = f"<reply-{run_id}@rebook.test>"
    message["In-Reply-To"] = in_reply_to
    message["References"] = f"{event['thread']} {in_reply_to}"
    message["Auto-Submitted"] = "auto-replied"
    message["X-Rebook-Transport"] = "sandbox"
    message.set_content(render_reply(event))
    message.add_attachment(invite, maintype="text", subtype="calendar", filename="updated-invite.ics",
                           params={"method": "REQUEST"})
    message.set_boundary(f"rebook-{run_id}")
    return message.as_bytes()


def verify_delivery(event, invite, reply, in_reply_to):
    lines = invite.decode("utf-8").splitlines()
    required = {
        "METHOD:REQUEST", f"UID:{event['uid']}", f"DTSTART:{calendar_time(event['start'])}",
        f"DTEND:{calendar_time(event['end'])}", f"SEQUENCE:{event['version']}",
        f"ATTENDEE;RSVP=TRUE:mailto:{event['attendee']}", f"ORGANIZER:mailto:{event['organizer']}",
    }
    msg = BytesParser(policy=policy.default).parsebytes(reply)
    attachments = list(msg.iter_attachments())
    body = msg.get_body(preferencelist=("plain",))
    return (required.issubset(lines) and not msg.defects and msg.get("To") == event["attendee"]
            and msg.get("From") == event["organizer"] and msg.get("In-Reply-To") == in_reply_to
            and msg.get("References") == f"{event['thread']} {in_reply_to}"
            and msg.get("X-Rebook-Transport") == "sandbox" and not msg.get("Bcc") and not msg.get("Cc")
            and body and body.get_content().replace("\r\n", "\n") == render_reply(event)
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
        windows = [Window(**window) for window in source["windows"]] if source else []
        as_of = utc(source["as_of"]) if source else None
        calend = None
        choices = []
        picked = None
        approved = None
        for row in events:
            stage, data = row["kind"], row["data"]
            if stage == "CALENDARS":
                calend = data
            elif stage == "SCAN":
                if source["mode"] == "proposal":
                    checks = evaluate(windows, proposal_busy(calend), None, as_of,
                                      duration=timedelta(minutes=source["minutes"]), guest_zone=windows[0].zone)
                else:
                    checks = evaluate(windows, calend["busy"], calend["event"], as_of)
                if checks != data["candidates"]:
                    return False
                choices = [slot for slot in checks if slot["reason"] == "OPEN"]
            elif stage == "CHOSEN":
                if not choices or choices[0] != data["slot"]:
                    return False
                picked = data["slot"]
            elif stage in {"WRITE_REJECTED", "COMMIT_CHECK"}:
                board = data["board"]
                pair = (data["start"], data["end"])
                if not picked or pair != (picked["start"], picked["end"]) or board["event"] != calend["event"]:
                    return False
                reason = screen(*pair, windows, board["busy"], board["event"], as_of)
                if reason != data["reason"] or (reason == "OPEN") != (stage == "COMMIT_CHECK"):
                    return False
                approved = pair if stage == "COMMIT_CHECK" else None
        if kind == "PROPOSED":
            return (bool(choices) and result["options"] == choices[:3] and not invite and not reply
                    and result["before"] == result["after"])
        if kind != "COMMITTED":
            return invite is None and reply is None and ("before" not in result or result["before"] == result["after"])
        before, after = result["before"], result["after"]
        original = calend["event"]
        if not (approved == (after["start"], after["end"])
                and (before["start"], before["end"], before["version"]) == (original["start"], original["end"], original["version"])
                and after["version"] == before["version"] + 1 and after["outbox_count"] == before["outbox_count"] + 1
                and invite and reply and digest(invite) == result["invite_sha256"] and digest(reply) == result["reply_sha256"]):
            return False
        revised = {**original, "start": after["start"], "end": after["end"], "version": after["version"]}
        return bool(verify_delivery(revised, invite, reply, result["reply_to_message"]))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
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
