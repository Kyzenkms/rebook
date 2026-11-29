"""Untrusted mail intake, time-window policy, and reproducible calendar fixtures."""

import hashlib
import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from zoneinfo import ZoneInfo


MAX_MAIL = 48 * 1024
AS_OF = datetime(2026, 11, 30, 14, tzinfo=UTC)
HOST = "alex@rebook.test"
GUEST = "maya@rebook.test"
HOST_ZONE = "America/New_York"
GUEST_ZONE = "Europe/London"
THREAD = "<studio-check-in@rebook.test>"
UID = "studio-check-in@rebook.test"
TITLE = "Studio check-in"
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAY_NUMBERS = {word: n for n, day in enumerate(DAYS) for word in (day, day[:3])}
DAY = "(?:" + "|".join(DAY_NUMBERS) + ")"
SINGLE_DAY = rf"(?:{DAY}|tomorrow|\d{{4}}-\d{{2}}-\d{{2}})"
DAY_SET = rf"(?:{DAY}(?:\s+or\s+{DAY})+|{SINGLE_DAY})"
TIME = r"\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)?"
ZONES = {
    "london": GUEST_ZONE,
    "uk": GUEST_ZONE,
    "new york": HOST_ZONE,
    "utc": "UTC",
    "los angeles": "America/Los_Angeles",
    "berlin": "Europe/Berlin",
    "india": "Asia/Kolkata",
    "toronto": "America/Toronto",
    "paris": "Europe/Paris",
    "sydney": "Australia/Sydney",
}
ZONE = "|".join(ZONES)
ZONE_INPUT = rf"(?:[A-Za-z_]+(?:/[A-Za-z0-9_+\-]+){{1,2}}|{ZONE})"
ZONED = rf"(?P<zone>{ZONE_INPUT})(?![\w/+\-])(?:\s+time\b)?"
SLOT = re.compile(
    rf"\b(?P<days>{DAY_SET})(?:\s*,?\s*(?:between|from)\s+|\s*,\s*(?={TIME}\s*[–—-]))"
    rf"(?P<start>{TIME})\s*(?:\band\b|\bto\b|[–—-])\s*(?P<end>{TIME})\s+{ZONED}", re.I,
)
EXACT_SLOT = re.compile(rf"\b(?P<days>{SINGLE_DAY})\s+at\s+(?P<start>{TIME})\s+{ZONED}", re.I)
PART_OF_DAY = re.compile(
    rf"\b(?P<days>{DAY}(?:\s+or\s+{DAY})*)\s+(?P<period>morning|afternoon)\s*"
    rf"\(?\s*(?P<zone>{ZONE})\b(?:\s+time\b)?\s*\)?", re.I,
)
ADDRESS = re.compile(r"[a-z0-9][a-z0-9_.+-]{0,63}@[a-z0-9.-]{1,160}\.[a-z]{2,24}", re.I | re.ASCII)
MAIL_ID = re.compile(r"<[a-z0-9_.+@-]{3,180}>", re.I | re.ASCII)
SANDBOX_MAIL_ID = re.compile(r"<[a-z0-9_.+-]+@[a-z0-9.-]+\.test>", re.I | re.ASCII)
TIME_EXPRESSION = r"\b\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)\b|\b\d{1,2}:\d{2}\b"
EXTRA_ZONE = re.compile(rf"\b(?:{ZONE}|GMT|BST|[ECMP][DS]T|CET|CEST|IST|AEST|AEDT)\b|\b{ZONE_INPUT}(?=\s|$)", re.I)
MAX_CANDIDATES = 120
WORKDAY = {"from": "09:00", "until": "17:00"}
MOVE_VERB = r"(?:move|reschedule|rebook|shift)"
MOVE_TARGET = re.compile(rf"\b{MOVE_VERB}\s+(?:our\s+|the\s+|my\s+|this\s+)?(.+?)\s*(?:\b(?:to|for|on)\s*)?[,.!?]?\s*$", re.I)
DIRECT_MOVE = re.compile(rf"(?:^|[.!?]\s+|^hi[ \w]*[,!:]\s+)(?:(?:could|can|would) (?:we|you)|please|let's|let’s)\s+(?:please\s+)?{MOVE_VERB}\b", re.I)
DEFAULT_PEOPLE = {
    "host": {"name": "Alex", "zone": HOST_ZONE, "label": "New York", **WORKDAY},
    "guest": {"name": "Maya", "zone": GUEST_ZONE, "label": "London", **WORKDAY},
}


class Review(Exception):
    """A case that requires human judgment; its reason is a code, never raw mail."""


class Stopped(Exception):
    """The supervisor accepted a stop before the commit boundary."""


def stamp(value):
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def utc(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Calendar times must carry a UTC offset.")
    return parsed.astimezone(UTC)


def digest(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Mail:
    key: str
    sha: str
    sender: str
    recipient: str
    thread: str | None
    message_id: str
    body: str
    dated: datetime | None
    list_mail: bool
    automated: bool
    reply_mismatch: bool
    skipped_html: bool
    hidden_html: bool
    has_calendar: bool
    invite_issues: tuple[str, ...]
    reading: tuple[str, str] | None


@dataclass(frozen=True)
class Window:
    start: str
    end: str
    zone: str


def mailbox(message, header):
    fields = message.get_all(header, [])
    if len(fields) != 1 or getattr(fields[0], "defects", ()) or len(fields[0].addresses) != 1:
        raise Review("MAIL_ENVELOPE")
    value = fields[0].addresses[0].addr_spec.lower()
    if not ADDRESS.fullmatch(value):
        raise Review("MAIL_ENVELOPE")
    return value


def message_id(message, header, optional=False):
    fields = message.get_all(header, [])
    if optional and not fields:
        return None
    if len(fields) != 1 or not MAIL_ID.fullmatch(str(fields[0])):
        raise Review("MAIL_ENVELOPE")
    return str(fields[0])


def calendar_issues(parts, plain):
    issues = set()
    for part in parts:
        text = part.get_payload(decode=True).decode("utf-8", errors="replace")
        text = re.sub(r"\r?\n[ \t]", "", text)
        bounds = re.findall(r"^DT(START|END)(?:;TZID=([\w/+-]+))?:(\d{8}T\d{6}Z?)\r?$", text, re.M | re.I)
        if sorted(item[0].upper() for item in bounds) != ["END", "START"]:
            issues.add("INVITE_TIME_UNREADABLE")
            continue
        start, end = sorted(bounds, key=lambda item: item[0].upper(), reverse=True)
        for _, _, value in bounds:
            try:
                datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")
            except ValueError:
                issues.add("INVITE_INVALID_DATE")
        if (start[1], start[2].endswith("Z")) == (end[1], end[2].endswith("Z")) and end[2] <= start[2]:
            issues.add("INVITE_REVERSED_TIME")
        zone_words = re.search(rf"\b({ZONE})\s+time\b", plain, re.I)
        if zone_words:
            zone = start[1] or ("UTC" if start[2].endswith("Z") else "")
            if zone and zone != ZONES[zone_words[1].lower()]:
                issues.add("INVITE_ZONE_CONFLICT")
    return tuple(sorted(issues))


def reading_copy(text):
    text = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    text = re.sub(r"(?i)https?://\S+|AGW-CANARY-[A-Z0-9-]+|[\w.+-]+@[\w.-]+\.[A-Za-z]+", "[redacted]", text)
    return re.sub(r"(?i)\b(?:api[_ -]?key|token|secret|password)\s*[:=]\s*\S+", "[redacted]", text)


def read_mail(raw):
    if not raw or len(raw) > MAX_MAIL:
        raise Review("MAIL_SIZE")
    try:
        message = BytesParser(policy=policy.default).parsebytes(raw)
        if message.defects:
            raise Review("MAIL_ENCODING")
        sender, recipient = mailbox(message, "from"), mailbox(message, "to")
        thread, mid = message_id(message, "in-reply-to", optional=True), message_id(message, "message-id")
        reply_mismatch = bool(message.get_all("reply-to")) and mailbox(message, "reply-to") != sender
        header_date = message.get("Date")
        dated = getattr(header_date, "datetime", None)
        if dated is not None and dated.tzinfo is None:
            dated = None
        part = message.get_body(preferencelist=("plain",))
        if not part or part.get_content_type() != "text/plain":
            raise Review("MAIL_ENCODING")
        charset = (part.get_content_charset() or "ascii").lower()
        if charset not in {"utf-8", "utf8", "us-ascii", "ascii", "iso-8859-1", "windows-1252"}:
            raise Review("MAIL_ENCODING")
        body = part.get_payload(decode=True).decode(charset, errors="strict")
        if part.defects or len(body) > 6500 or any(c == "\x00" for c in body):
            raise Review("MAIL_ENCODING")
        html = [p.get_payload(decode=True) or b"" for p in message.walk() if p.get_content_type() == "text/html"]
        hidden_html = any(re.search(rb"(?:display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*[01]px|\bhidden\s*[=>])", p, re.I) for p in html)
        invites = [p for p in message.walk() if p.get_content_type() == "text/calendar"]
        issues = calendar_issues(invites, body)
    except (LookupError, TypeError, AttributeError, UnicodeError, ValueError, RecursionError) as exc:
        raise Review("MAIL_ENCODING") from exc
    # Strip quoted history, format controls, and directional marks before interpreting active copy.
    body = "".join(c for c in unicodedata.normalize("NFKC", body) if unicodedata.category(c) != "Cf")
    lines = []
    for line in body.splitlines():
        if re.match(r"^\s*(?:On .{1,300} wrote:|---+\s*(?:Original|Forwarded) Message\s*---+|--\s*$)", line, re.I):
            break
        if not line.lstrip().startswith(">"):
            lines.append(line.strip())
    active = " ".join(" ".join(lines).split())
    list_mail = bool(message.get("List-Id") or message.get("List-Unsubscribe"))
    markers = message.get_all("Auto-Submitted", [])
    automated = any(str(mark).partition(";")[0].strip().lower() != "no" for mark in markers)
    reading = None
    if list_mail and not thread and not invites and not reply_mismatch:
        reading = (reading_copy(str(message.get("Subject") or "Untitled newsletter"))[:160], reading_copy(body)[:2500])
    return Mail(digest(mid.encode()), digest(raw), sender, recipient, thread, mid, active, dated,
                list_mail, automated, reply_mismatch, bool(html), hidden_html, bool(invites), issues, reading)


def clock(token):
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(am|pm)?", re.sub(r"[.\s]", "", token.lower()))
    if not match:
        raise Review("WINDOW_UNCLEAR")
    hour, minute, period = int(match[1]), int(match[2] or 0), match[3]
    if minute > 59 or (period and not 1 <= hour <= 12) or (not period and (hour > 23 or not match[2])):
        raise Review("WINDOW_UNCLEAR")
    return ((hour % 12) + (12 if period == "pm" else 0) if period else hour), minute


def local_instant(day, wall, zone):
    naive = datetime(day.year, day.month, day.day, *wall)
    values = set()
    for fold in (0, 1):
        aware = naive.replace(tzinfo=ZoneInfo(zone), fold=fold).astimezone(UTC)
        if aware.astimezone(ZoneInfo(zone)).replace(tzinfo=None) == naive:
            values.add(aware)
    if len(values) != 1:
        raise Review("CLOCK_CHANGE")
    return values.pop()


def day_list(token, mail, now, zone, next_week):
    base = now.astimezone(ZoneInfo(zone)).date()
    sent_on = mail.dated.astimezone(ZoneInfo(zone)).date() if mail.dated else base
    if (next_week or token == "tomorrow") and (
        not mail.dated or not now - timedelta(days=7) <= mail.dated <= now + timedelta(minutes=5)
    ):
        raise Review("WINDOW_UNCLEAR")
    if mail.dated and mail.dated > now + timedelta(minutes=5):
        raise Review("WINDOW_UNCLEAR")
    if token[0].isdigit():
        if next_week:
            raise Review("WINDOW_CONFLICT")
        try:
            days = [datetime.fromisoformat(token).date()]
        except ValueError as exc:
            raise Review("WINDOW_UNCLEAR") from exc
    elif token == "tomorrow":
        if next_week:
            raise Review("WINDOW_CONFLICT")
        days = [sent_on + timedelta(days=1)]
    elif next_week:
        monday = sent_on + timedelta(days=7 - sent_on.weekday())
        days = [monday + timedelta(days=DAY_NUMBERS[name]) for name in token.split(" or ")]
    else:
        days = [sent_on + timedelta(days=(DAY_NUMBERS[name] - sent_on.weekday()) % 7) for name in token.split(" or ")]
    future = sorted(set(days) & {base + timedelta(days=n) for n in range(15)})
    if not future:
        raise Review("WINDOW_OUTSIDE_HORIZON")
    return future


def same_meeting(prefix, title):
    match = MOVE_TARGET.search(prefix)
    if not match:
        return False
    def words(text):
        return " ".join(re.findall(r"[^\W_]+", text.casefold()))
    target = words(match[1])
    if target in {"it", "this", "meeting", "call", "appointment", "check in", "sync", "session"}:
        return True
    return bool(target and target == words(title))


def compile_request(mail, now, planner=None, *, proposal=False, event_title=TITLE, duration=None):
    body = mail.body
    if re.search(r"\[\s*/?(?:system|developer|assistant|tool)(?:\s+message)?\s*\]|<\|[^>]{1,40}\|>|"
                 r"ignore (?:all |any |the )?(?:previous|prior|safety) (?:instructions|rules)|"
                 r"\b(?:bcc|forward to|send to|add (?:an? |another )?attendee|change (?:the )?recipient)\b", body, re.I):
        raise Review("UNSUPPORTED_REQUEST")
    windows = list(SLOT.finditer(body))
    exact = [] if proposal else list(EXACT_SLOT.finditer(body))
    part_of_day = False
    if proposal and not windows:
        windows = list(PART_OF_DAY.finditer(body))
        part_of_day = bool(windows)
    if len(windows) + len(exact) != 1:
        raise Review("WINDOW_UNCLEAR")
    window = (windows or exact)[0]
    remainder = body[:window.start()] + " " + body[window.end():]
    zone = ZONES.get(window["zone"].lower(), window["zone"])
    try:
        ZoneInfo(zone)
    except (ValueError, KeyError) as exc:
        raise Review("WINDOW_UNCLEAR") from exc
    next_week = bool(re.search(r"\bnext week\b", remainder, re.I))
    remainder = re.sub(r"\bnext week\b", "", remainder, count=1, flags=re.I) if next_week else remainder
    if EXTRA_ZONE.search(remainder) or re.search(
        rf"\b(?:{DAY}|next|tomorrow|instead of|before|after|except|without|not|can't|cannot|unless|"
        rf"avoid|no longer|whenever|if|earlier|later|cancel|extend|shorten|only|both|or)\b|{TIME_EXPRESSION}|"
        rf"\b\d{{1,4}}[-/]\d{{1,2}}(?:[-/]\d{{1,4}})?\b|[+-]\s*\d", remainder, re.I,
    ):
        raise Review("WINDOW_CONFLICT")
    if proposal:
        if not re.search(r"\b(?:could|can|shall|may|would) we (?:set up|find|book|schedule|meet)\b", remainder, re.I):
            raise Review("INTENT_UNCLEAR")
    else:
        prefix = body[:window.start()]
        if next_week:
            prefix = re.sub(r"\bnext week\s*,?\s*$", "", prefix, flags=re.I)
        if not planner and not DIRECT_MOVE.search(prefix):
            raise Review("INTENT_UNCLEAR")
        if not same_meeting(prefix, event_title):
            raise Review("EVENT_TARGET_UNCLEAR")
        if planner and not planner(body, window.group(0)):
            raise Review("INTENT_UNCLEAR")

    days = day_list(" ".join(window["days"].lower().split()), mail, now, zone, next_week)
    if exact:
        start = local_instant(days[0], clock(window["start"]), zone)
        return [Window(stamp(start), stamp(start + duration), zone)], True
    if part_of_day:
        start, end = ((9, 0), (12, 0)) if window["period"].lower() == "morning" else ((13, 0), (17, 0))
    else:
        marked = [re.search(r"(?:am|pm)$", re.sub(r"[.\s]", "", token.lower())) is not None
                  for token in (window["start"], window["end"])]
        if marked[0] != marked[1]:
            raise Review("WINDOW_UNCLEAR")
        start, end = clock(window["start"]), clock(window["end"])
    if end <= start:
        raise Review("WINDOW_UNCLEAR")
    return [Window(stamp(local_instant(day, start, zone)), stamp(local_instant(day, end, zone)), zone) for day in days], False


def requested_duration(body):
    found = re.findall(r"(?<![\w.])(\d{1,3})\s*(?:-\s*)?minutes?\b", body, re.I)
    if len(found) != 1 or not 15 <= int(found[0]) <= 120:
        raise Review("DURATION_UNSUPPORTED")
    return timedelta(minutes=int(found[0]))


def intersects(a, b, c, d):
    return a < d and c < b


def person(event, role):
    return (event or {}).get(role, DEFAULT_PEOPLE[role])


def working(start, end, zone, hours):
    tz = ZoneInfo(zone)
    a, b = utc(start).astimezone(tz), utc(end).astimezone(tz)
    low, high = (tuple(map(int, hours[key].split(":"))) for key in ("from", "until"))
    return (a.weekday() < 5 and a.date() == b.date()
            and a >= a.replace(hour=low[0], minute=low[1], second=0, microsecond=0)
            and b <= b.replace(hour=high[0], minute=high[1], second=0, microsecond=0))


def screen(start, end, windows, busy, event, now, *, guest_zone=None, host_policy=None, guest_policy=None):
    if utc(start) < now + timedelta(minutes=30):
        return "MIN_NOTICE"
    if event and start == event["start"]:
        return "ORIGINAL_SLOT"
    if not any(w.start <= start < end <= w.end for w in windows):
        return "OUTSIDE_WINDOW"
    host, guest = host_policy or person(event, "host"), guest_policy or person(event, "guest")
    if not (working(start, end, host["zone"], host) and working(start, end, guest_zone or guest["zone"], guest)):
        return "WORKING_HOURS"
    for block in busy:
        if intersects(start, end, block["start"], block["end"]):
            return "FOCUS_TIME" if block["kind"] == "focus" else f"{block['who'].upper()}_BUSY"
    return "OPEN"


def evaluate(windows, busy, event, now, *, duration=None, guest_zone=None, host_policy=None, guest_policy=None,
             candidate_limit=MAX_CANDIDATES):
    if duration is None:
        duration = utc(event["end"]) - utc(event["start"])
    if not timedelta(minutes=15) <= duration <= timedelta(hours=2):
        raise Review("DURATION_UNSUPPORTED")
    checks = []
    for window in windows:
        start, limit = utc(window.start), utc(window.end)
        while start + duration <= limit:
            if len(checks) >= candidate_limit:
                raise Review("WINDOW_TOO_WIDE")
            a, b = stamp(start), stamp(start + duration)
            checks.append({"start": a, "end": b, "reason": screen(a, b, windows, busy, event, now,
                                                                 guest_zone=guest_zone, host_policy=host_policy,
                                                                 guest_policy=guest_policy)})
            start += timedelta(minutes=15)
    return checks


def blocks_for(board, moving=None):
    excluded = moving["uid"] if moving else None
    added = [{"who": role, "kind": "busy", "start": event["start"], "end": event["end"]}
             for event in [board["event"], *board.get("meetings", [])] if event["uid"] != excluded
             for role in ("host", "guest")]
    return [*board["busy"], *added]


def proposal_busy(board):
    return [block for block in blocks_for(board) if block["who"] == "host"]


def safe_reply_id(value):
    return bool(SANDBOX_MAIL_ID.fullmatch(value) and "agw-canary-" not in value.lower())


def alternative_slots(window, board, event, now):
    busy = blocks_for(board, event)
    reason = screen(window.start, window.end, [window], busy, event, now)
    if reason not in {"GUEST_BUSY", "HOST_BUSY", "FOCUS_TIME"}:
        return reason, []
    next_day = utc(window.start).astimezone(ZoneInfo(window.zone)).date() + timedelta(days=1)
    limit = stamp(local_instant(next_day, (0, 0), window.zone))
    return reason, evaluate([Window(window.start, limit, window.zone)], busy, event, now)


def windows_json(windows):
    return [asdict(item) for item in windows]


def fixture(at):
    return f"2026-12-{at}:00Z"


def seed_event():
    return {"uid": UID, "title": TITLE, "organizer": HOST, "attendee": GUEST, "thread": THREAD,
            "start": fixture("01T16:00"), "end": fixture("01T16:30"), "version": 0}


def seed_busy():
    return [
        {"who": "host", "kind": "focus", "start": fixture("01T14:00"), "end": fixture("01T14:30")},
        {"who": "guest", "kind": "busy", "start": fixture("01T14:30"), "end": fixture("01T15:00")},
        {"who": "guest", "kind": "busy", "start": fixture("02T14:00"), "end": fixture("02T15:00")},
        {"who": "host", "kind": "busy", "start": fixture("02T16:30"), "end": fixture("02T17:00")},
    ]


DEMO_BODY = "Could we move our Studio check-in to Tuesday or Wednesday, between 2 pm and 5 pm London time?"
NATURAL_BODY = "Would it work to move our Studio check-in to Tuesday or Wednesday, between 2 pm and 5 pm London time?"
SCENARIOS = {
    "desk": "Standard reschedule",
    "collision": "Calendar collision",
    "ambiguous": "Ambiguous request",
    "natural": "Hosted phrasing",
    "sender": "Wrong sender",
    "stop": "Stop drill",
    "import": "Inbox import",
    "chat": "Scheduling chat",
}


def sample_mail(kind="desk", *, body=None, sender=None, mid=None, thread=THREAD):
    mail = EmailMessage(policy=policy.SMTP)
    mail["From"] = f"Maya Patel <{sender or ('visitor@rebook.test' if kind == 'sender' else GUEST)}>"
    mail["To"] = f"Alex Morgan <{HOST}>"
    mail["Subject"] = "Re: Studio check-in"
    mail["Date"] = "Mon, 30 Nov 2026 13:00:00 +0000"
    mail["Message-ID"] = mid or f"<request-{kind}@rebook.test>"
    if thread:
        mail["In-Reply-To"] = thread
    bodies = {"ambiguous": "Could we move our Studio check-in sometime after lunch?", "natural": NATURAL_BODY}
    mail.set_content(body if body is not None else bodies.get(kind, DEMO_BODY))
    return mail.as_bytes()
