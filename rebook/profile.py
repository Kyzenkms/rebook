"""Read a trusted organizer's sandbox calendar export, never an email attachment."""

import json
import re
import unicodedata
from datetime import timedelta
from zoneinfo import ZoneInfo

from .domain import ADDRESS, MAIL_ID, stamp, utc

MAX_PROFILE = 128 * 1024
WALL = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def fields(value, keys):
    if not isinstance(value, dict) or value.keys() != set(keys.split()):
        raise ValueError(f"Expected JSON fields: {keys}")


def label(value, maximum, field):
    if (not isinstance(value, str) or not 1 <= len(value) <= maximum or value != value.strip()
            or any(unicodedata.category(c).startswith("C") for c in value) or "AGW-CANARY-" in value.upper()):
        raise ValueError(f"Invalid {field}")
    return value


def instant(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})", value):
        raise ValueError("Use ISO 8601 calendar timestamps with Z or an explicit offset.")
    result = utc(value)
    if not 2000 <= result.year <= 2100:
        raise ValueError("Calendar timestamps must be between 2000 and 2100.")
    return result


def interval(item):
    start, end = instant(item["start"]), instant(item["end"])
    if end <= start:
        raise ValueError("A calendar interval must end after it starts.")
    return start, end


def person_policy(item):
    fields(item, "name zone label from until")
    result = {key: label(item[key], 48, key) for key in ("name", "zone", "label")}
    try:
        ZoneInfo(result["zone"])
    except (ValueError, KeyError) as exc:
        raise ValueError("Use a valid IANA time zone such as Europe/Berlin.") from exc
    if (not all(isinstance(item[key], str) and WALL.fullmatch(item[key]) for key in ("from", "until"))
            or item["from"] >= item["until"]):
        raise ValueError("Working hours must be an increasing HH:MM interval.")
    return {**result, "from": item["from"], "until": item["until"]}


def load_profile(path):
    with path.open("rb") as source:
        raw = source.read(MAX_PROFILE + 1)
    if len(raw) > MAX_PROFILE:
        raise ValueError("Workspace JSON exceeds 128 KB.")
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_keys)
    fields(data, "as_of event busy")
    event = data["event"]
    fields(event, "uid title organizer attendee thread start end host guest")
    normalized = {key: label(event[key], 160 if key not in {"title", "thread"} else 120, key)
                  for key in ("uid", "title", "organizer", "attendee", "thread")}
    for address in ("organizer", "attendee"):
        normalized[address] = normalized[address].lower()
        if not ADDRESS.fullmatch(normalized[address]) or not normalized[address].endswith(".test"):
            raise ValueError("Custom calendar profiles use reserved .test participant addresses.")
    if normalized["organizer"] == normalized["attendee"]:
        raise ValueError("Organizer and attendee must be different.")
    if not re.fullmatch(r"[a-zA-Z0-9_.+@-]{1,160}", normalized["uid"]) or not MAIL_ID.fullmatch(normalized["thread"]):
        raise ValueError("Provide a simple UID and a bracketed thread Message-ID.")
    start, end = interval(event)
    if not timedelta(minutes=15) <= end - start <= timedelta(hours=2):
        raise ValueError("Meeting duration must be 15 to 120 minutes.")
    as_of = instant(data["as_of"]) if data["as_of"] is not None else None
    if as_of and start <= as_of:
        raise ValueError("Replay clock must be before the original meeting.")
    for key in ("host", "guest"):
        normalized[key] = person_policy(event[key])
    normalized.update(start=stamp(start), end=stamp(end), version=0)
    blocks = data["busy"]
    if not isinstance(blocks, list) or len(blocks) > 300:
        raise ValueError("Provide up to 300 busy or focus intervals.")
    busy = []
    for block in blocks:
        fields(block, "who kind start end")
        if block["who"] not in ("host", "guest") or block["kind"] not in ("busy", "focus"):
            raise ValueError("A block needs host/guest and busy/focus.")
        start, end = interval(block)
        busy.append({**block, "start": stamp(start), "end": stamp(end)})
    return {"event": normalized, "busy": busy, "as_of": stamp(as_of) if as_of else None}


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Workspace contains a duplicate field: {key}")
        result[key] = value
    return result
