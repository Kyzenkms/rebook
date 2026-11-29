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
DAY = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
TIME = r"\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)?"
ZONES = {
    "london": GUEST_ZONE,
    "uk": GUEST_ZONE,
    "new york": HOST_ZONE,
    "utc": "UTC",
    "los angeles": "America/Los_Angeles",
    "berlin": "Europe/Berlin",
    "india": "Asia/Kolkata",
}
ZONE = "|".join(ZONES)
SLOT = re.compile(
    rf"\b(?P<days>{DAY}(?:\s+or\s+{DAY})*)\s*,?\s*"
    rf"(?:between|from)\s+(?P<start>{TIME})\s*(?P<join>\band\b|\bto\b)\s*"
    rf"(?P<end>{TIME})\s+(?P<zone>{ZONE})\b(?:\s+time\b)?", re.I,
)
PART_OF_DAY = re.compile(
    rf"\b(?P<days>{DAY}(?:\s+or\s+{DAY})*)\s+(?P<period>morning|afternoon)\s*"
    rf"\(?\s*(?P<zone>{ZONE})\b(?:\s+time\b)?\s*\)?", re.I,
)
ADDRESS = re.compile(r"[a-z0-9][a-z0-9_.+-]{0,63}@[a-z0-9.-]{1,160}\.[a-z]{2,24}", re.I | re.ASCII)
MAIL_ID = re.compile(r"<[a-z0-9_.+@-]{3,180}>", re.I | re.ASCII)
TIME_EXPRESSION = r"\b\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)\b|\b\d{1,2}:\d{2}\b"
MAX_CANDIDATES = 120


class Review(Exception):
    """A case that requires human judgment; its reason is a code, never raw mail."""


class Stopped(Exception):
    """The supervisor accepted a stop before the commit boundary."""


def stamp(value):
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def utc(value):
    return datetime.fromisoformat(value).astimezone(UTC)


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
    reading = None
    if list_mail and not thread and not invites and not reply_mismatch:
        reading = (reading_copy(str(message.get("Subject") or "Untitled newsletter"))[:160], reading_copy(body)[:2500])
    return Mail(digest(mid.encode()), digest(raw), sender, recipient, thread, mid, active, dated,
                list_mail, reply_mismatch, bool(html), hidden_html, bool(invites), issues, reading)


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


def compile_request(mail, now, planner=None, *, proposal=False):
    body = mail.body
    if re.search(r"\[\s*/?(?:system|developer|assistant|tool)(?:\s+message)?\s*\]|<\|[^>]{1,40}\|>|"
                 r"ignore (?:all |any |the )?(?:previous|prior|safety) (?:instructions|rules)|"
                 r"\b(?:bcc|forward to|send to|add (?:an? |another )?attendee|change (?:the )?recipient)\b", body, re.I):
        raise Review("UNSUPPORTED_REQUEST")
    windows = list(SLOT.finditer(body))
    part_of_day = False
    if proposal and not windows:
        windows = list(PART_OF_DAY.finditer(body))
        part_of_day = bool(windows)
    if len(windows) != 1:
        raise Review("WINDOW_UNCLEAR")
    window = windows[0]
    remainder = body[:window.start()] + " " + body[window.end():]
    zone = ZONES[window["zone"].lower()]
    tz = ZoneInfo(zone)
    base = now.astimezone(tz).date()
    if proposal and re.search(r"\bnext week\b", remainder, re.I):
        if not mail.dated or not now - timedelta(days=7) <= mail.dated <= now + timedelta(minutes=5):
            raise Review("WINDOW_UNCLEAR")
        dated = mail.dated.astimezone(tz).date()
        base = dated + timedelta(days=7 - dated.weekday())
        remainder = re.sub(r"\bnext week\b", "", remainder, count=1, flags=re.I)
    if re.search(
        rf"\b(?:{DAY}|next|tomorrow|instead of|before|after|except|without|not|can't|cannot|unless|"
        rf"avoid|no longer|whenever|if|earlier|later|cancel|extend|shorten|only|both)\b|{TIME_EXPRESSION}|"
        rf"\b\d{{1,4}}[-/]\d{{1,2}}(?:[-/]\d{{1,4}})?\b", remainder, re.I,
    ):
        raise Review("WINDOW_CONFLICT")
    if proposal:
        if not re.search(r"\b(?:could|can|shall|may|would) we (?:set up|find|book|schedule|meet)\b", remainder, re.I):
            raise Review("INTENT_UNCLEAR")
    else:
        if not planner and not re.search(r"(?:^|[.!?]\s+|^hi[ \w]*[,!:]\s+)(?:(?:could|can|would) (?:we|you)|please|let's|let’s)\s+(?:please\s+)?(?:move|reschedule|rebook|shift)\s+(?:our|the|this|my|it)\b", remainder, re.I):
            raise Review("INTENT_UNCLEAR")
        if planner and not planner(body, window.group(0)):
            raise Review("INTENT_UNCLEAR")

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
    result = []
    for name in set(re.split(r"\s+or\s+", window["days"].lower())):
        day = base + timedelta(days=(DAYS.index(name) - base.weekday()) % 7)
        result.append(Window(stamp(local_instant(day, start, zone)), stamp(local_instant(day, end, zone)), zone))
    return sorted(result, key=lambda item: item.start)


def requested_duration(body):
    found = re.findall(r"(?<![\w.])(\d{1,3})\s*(?:-\s*)?minutes?\b", body, re.I)
    if len(found) != 1 or not 15 <= int(found[0]) <= 120:
        raise Review("DURATION_UNSUPPORTED")
    return timedelta(minutes=int(found[0]))


def intersects(a, b, c, d):
    return a < d and c < b


def working(start, end, zone):
    tz = ZoneInfo(zone)
    a, b = utc(start).astimezone(tz), utc(end).astimezone(tz)
    return (a.weekday() < 5 and a.date() == b.date() and a.hour >= 9
            and b <= b.replace(hour=17, minute=0, second=0, microsecond=0))


def screen(start, end, windows, busy, event, now, *, guest_zone=GUEST_ZONE):
    if utc(start) < now + timedelta(minutes=30):
        return "MIN_NOTICE"
    if event and start == event["start"]:
        return "ORIGINAL_SLOT"
    if not any(w.start <= start < end <= w.end for w in windows):
        return "OUTSIDE_WINDOW"
    if not (working(start, end, HOST_ZONE) and working(start, end, guest_zone)):
        return "WORKING_HOURS"
    for block in busy:
        if intersects(start, end, block["start"], block["end"]):
            return "FOCUS_TIME" if block["kind"] == "focus" else f"{block['who'].upper()}_BUSY"
    return "OPEN"


def evaluate(windows, busy, event, now, *, duration=None, guest_zone=GUEST_ZONE):
    if duration is None:
        duration = utc(event["end"]) - utc(event["start"])
    if not timedelta(minutes=15) <= duration <= timedelta(hours=2):
        raise Review("DURATION_UNSUPPORTED")
    checks = []
    for window in windows:
        start, limit = utc(window.start), utc(window.end)
        while start + duration <= limit:
            if len(checks) >= MAX_CANDIDATES:
                raise Review("WINDOW_TOO_WIDE")
            a, b = stamp(start), stamp(start + duration)
            checks.append({"start": a, "end": b, "reason": screen(a, b, windows, busy, event, now, guest_zone=guest_zone)})
            start += timedelta(minutes=15)
    return checks


def proposal_busy(board):
    current = board["event"]
    return [block for block in board["busy"] if block["who"] == "host"] + [
        {"who": "host", "kind": "busy", "start": current["start"], "end": current["end"]},
    ]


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
}


def sample_mail(kind="desk", *, body=None, sender=None, mid=None):
    mail = EmailMessage(policy=policy.SMTP)
    mail["From"] = f"Maya Patel <{sender or ('visitor@rebook.test' if kind == 'sender' else GUEST)}>"
    mail["To"] = f"Alex Morgan <{HOST}>"
    mail["Subject"] = "Re: Studio check-in"
    mail["Date"] = "Mon, 30 Nov 2026 13:00:00 +0000"
    mail["Message-ID"] = mid or f"<request-{kind}@rebook.test>"
    mail["In-Reply-To"] = THREAD
    bodies = {"ambiguous": "Could we move our Studio check-in sometime after lunch?", "natural": NATURAL_BODY}
    mail.set_content(body if body is not None else bodies.get(kind, DEMO_BODY))
    return mail.as_bytes()
