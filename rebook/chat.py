"""Interpret local scheduling conversations; return a draft or a calendar plan."""

import re
import unicodedata
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from .domain import (DAY, TIME, ZONES, Review, Window, blocks_for, clock, day_list, evaluate,
                     local_instant, person, stamp, utc, windows_json)

MAX_MESSAGE = 800
MAX_MEETINGS = 120
ACTION = re.compile(r"^(?:(?:hi|hey|actually)(?:[,!])?\s+)?(?:(?:please|can you|could you|can we|could we|would you|i(?:'d| would) like to|i want to|let's)\s+)*(move|reschedule|rebook|shift|push|book|schedule|set up|create|arrange|add|find|check|show|look for|when|what's|meet|do)\b", re.I)
MONTHS = "January February March April May June July August September October November December".lower().split()
MONTH_NUMBERS = {alias: index for index, name in enumerate(MONTHS, 1) for alias in (name, name[:3])}
MONTH = "(?:" + "|".join(MONTH_NUMBERS) + ")"
DATE_NUMBER = r"\d{1,2}(?:st|nd|rd|th)?"
NAMED_DATE = rf"(?:{MONTH}\s+{DATE_NUMBER}|{DATE_NUMBER}\s+{MONTH})(?:,?\s+\d{{4}}(?![:\d]))?"
DATES = re.compile(rf"\b(?:(?P<next>next)\s+|(?P<this>this)\s+)?(?P<days>\d{{4}}-\d{{2}}-\d{{2}}|{NAMED_DATE}|today|tomorrow|{DAY}(?:\s+or\s+{DAY})*|(?:(?<=next )|(?<=this ))week)\b", re.I)
PERIOD = re.compile(r"\b(morning|afternoon|evening|any\s*time|whenever|all day)\b", re.I)
DURATION_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "fifteen": 15, "twenty": 20, "thirty": 30,
                  "forty-five": 45, "forty five": 45, "sixty": 60, "ninety": 90}
DURATION_NUMBER = "|".join(DURATION_WORDS)
DURATION = re.compile(rf"\b(?P<phrase>half an hour|(?:an|one) hour and a half|an hour)\b|(?<![\w.])(?P<number>\d{{1,3}}(?:\.\d{{1,2}})?|{DURATION_NUMBER})\s*-?\s*(?P<unit>minutes?|mins?|hours?|hrs?)\b", re.I)
CLOCK = rf"(?:{TIME}|noon|midday|midnight)"
RANGE = re.compile(rf"(?<![\w:])(?:(?:between|from)\s+)?(?P<first>{CLOCK})\s*(?:\band\b|\bto\b|[-–—])\s*(?P<last>{CLOCK})(?![\w:-])", re.I)
EXACT = re.compile(rf"(?:^\s*(?:(?:actually|try|how about),?\s+)?|\b(?:at|to|for|after|before)\s+)(?P<time>{CLOCK})(?![\w:-])", re.I)
OTHER_CLOCK = re.compile(r"\b(?:\d{1,2}:\d{2}|\d{1,2}\s*[ap]\.?m\.?|noon|midday|midnight)\b", re.I)
ALTERNATE_CLOCK = re.compile(r"\b(?:or|and|at|before|after)\s+(?:at\s+)?\d{1,2}(?![\w:-])", re.I)
UNKNOWN_ZONE = re.compile(r"\b(?!any\b|some\b|my\b|local\b|same\b|a\b)[a-z]{3,}\s+time[?.!]*$", re.I)
AMBIGUOUS_ZONE = re.compile(r"\b(?:EST|EDT|PST|PDT|CST|CDT|IST|BST|GMT|CET)\b", re.I)
OUT_OF_SCOPE = re.compile(r"\b(?:cancel|delete|drop|erase|bcc|forward|notify|send|invite|recurring|every week|weekly|ignore|override|unless|except|not|don't|cannot|can't|if)\b|[\[\]<>]|https?://", re.I)
UNSUPPORTED_DETAILS = re.compile(r"\b(?:include|cc|add)\s+(?:another|other|also|[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\b)|\b(?:zoom|teams|meet)\s+(?:link|call)\b|\b(?:video|conference)\s+link\b", re.I)
MULTIPLE_ACTIONS = re.compile(r"\b(?:and|then)\s+(?:also\s+)?(?:book|schedule|move|reschedule|set up|create|arrange)\b|\b(?:multiple|two|three|[2-9])\s+(?:meetings|calls|events)\b", re.I)
OFFER = re.compile(r"^(?:(?:please\s+)?(?:book|take|use)\s+)?(?:the\s+)?(?:option\s+(\d{1,2})|(first|second|third)(?:\s+(?:one|option))?)(?:\s+works)?(?:\s+(?:as|called|named)\s+(.+?))?[.!?]*$", re.I)
GENERIC = {"", "meeting", "the meeting", "this meeting", "my meeting", "our meeting", "it", "this", "check in", "call"}
ACKNOWLEDGEMENTS = {"yes", "no", "ok", "okay", "sure", "thanks", "thank you", "sounds good", "great", "go ahead"}
MODE = {
    **dict.fromkeys(("move", "reschedule", "rebook", "shift", "push"), "move"),
    **dict.fromkeys(("book", "schedule", "set up", "create", "arrange", "add"), "create"),
}
PERIODS = {"morning": [540, 720], "afternoon": [780, 1020], "evening": [1020, 1260],
           "any time": [540, 1020], "anytime": [540, 1020], "whenever": [540, 1020], "all day": [540, 1020]}


def clean(text):
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_MESSAGE:
        raise ValueError("Enter a scheduling message of up to 800 characters.")
    if any(unicodedata.category(c) in {"Cc", "Cs"} and c not in "\r\n\t" for c in text):
        raise ValueError("Use plain text for the scheduling message.")
    return " ".join("".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf").split()).replace("’", "'")


def words(text):
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def participants(board):
    base = board["event"]
    return [person(base, role)["name"] for role in ("host", "guest")]


def meetings(board):
    return [board["event"], *board.get("meetings", [])]


def zone_patterns(board):
    aliases = {**ZONES, "pacific time": "America/Los_Angeles", "eastern time": "America/New_York",
               "central time": "America/Chicago", "mountain time": "America/Denver"}
    for role in ("host", "guest"):
        policy = person(board["event"], role)
        aliases[policy["label"].lower()] = policy["zone"]
        aliases[policy["zone"].lower()] = policy["zone"]
    names = "|".join(re.escape(name) for name in sorted(aliases, key=len, reverse=True))
    return re.compile(rf"(?<![\w/])(?:[A-Za-z_]+(?:/[A-Za-z0-9_+\-]+){{1,2}}|{names})(?![\w/])(?:\s+time\b)?", re.I), aliases


def minute(token):
    value = token.strip().lower()
    if value in {"noon", "midday", "midnight"}:
        return 0 if value == "midnight" else 720
    if value.isdecimal() and int(value) >= 13:
        value += ":00"
    h, m = clock(value)
    return h * 60 + m


def duration_minutes(hit):
    if hit["phrase"]:
        phrase = hit["phrase"].lower()
        return 30 if phrase == "half an hour" else 90 if "and a half" in phrase else 60
    token = hit["number"].lower()
    number = DURATION_WORDS[token] if token in DURATION_WORDS else Decimal(token)
    amount = number if hit["unit"].lower().startswith("m") else number * 60
    return int(amount) if amount == int(amount) else 0


def times(body, date_hit):
    # Keep ISO-date punctuation out of clock recognition; start-only follow-ups still work.
    prose = DATES.sub(lambda m: " " * len(m[0]), body)
    matches = list(RANGE.finditer(prose))
    if len(matches) > 1:
        raise Review("WINDOW_CONFLICT")
    if matches:
        match = matches[0]
        remainder = prose[:match.start()] + " " + prose[match.end():]
        if OTHER_CLOCK.search(remainder) or ALTERNATE_CLOCK.search(remainder):
            raise Review("WINDOW_CONFLICT")
        first, last = (match[key].strip() for key in ("first", "last"))
        marked = re.search(r"[ap]\.?m\.?$", last, re.I)
        if marked and first.isdigit() and 1 <= int(first) <= 12:
            first += " " + marked[0]
        if re.search(r"[ap]\.?m\.?$", first, re.I) and last.isdigit() and 1 <= int(last) <= 12:
            last += " " + re.search(r"[ap]\.?m\.?$", first, re.I)[0]
        if bool(re.search(r"[ap]\.?m\.?$", first, re.I)) != bool(re.search(r"[ap]\.?m\.?$", last, re.I)) and not re.search(r"noon|midday|midnight", first + last, re.I):
            raise Review("WINDOW_UNCLEAR")
        a, b = minute(first), minute(last)
        if b <= a:
            raise Review("WINDOW_UNCLEAR")
        return {"range": [a, b]}, match.start()
    match = EXACT.search(prose)
    if not match and date_hit:
        # “Wednesday 3pm” and “tomorrow 15:30”. A bare 3 still needs am/pm.
        match = re.compile(rf"\s*,?\s*(?P<time>{CLOCK})(?![\w:-])", re.I).match(prose, date_hit.end())
        if match:
            if OTHER_CLOCK.search(prose[match.end():]) or ALTERNATE_CLOCK.search(prose[match.end():]):
                raise Review("WINDOW_CONFLICT")
            return {"exact": minute(match["time"])}, match.start()
    if match:
        remainder = prose[:match.start()] + " " + prose[match.end():]
        if OTHER_CLOCK.search(remainder) or ALTERNATE_CLOCK.search(remainder):
            raise Review("WINDOW_CONFLICT")
        span = match[0].lower().strip()
        when = minute(match["time"])
        if span.startswith("after "):
            return {"range": [when, min(1440, max(1020, when + 240))]}, match.start()
        if span.startswith("before "):
            return {"range": [min(540, max(0, when - 240)), when]}, match.start()
        return {"exact": when}, match.start()
    part = PERIOD.search(prose)
    if OTHER_CLOCK.search(prose):
        raise Review("WINDOW_UNCLEAR")
    if part:
        return {"range": PERIODS[" ".join(part[0].lower().split())]}, part.start()
    return {}, len(body)


def describe(title, question, draft):
    return {"draft": draft, "message": {"role": "assistant", "title": title, "text": question}}


def target_for(board, text, focus=None):
    wanted = words(text)
    available = meetings(board)
    matches = [event for event in available if words(event["title"]) == wanted]
    if len(matches) == 1:
        return matches[0]
    if wanted in {"it", "this", "this meeting"} and focus:
        return by_uid(board, focus)
    return available[0] if wanted in GENERIC and len(available) == 1 else None


def interpret(text, draft, board, now):
    body = clean(text)
    if not body or OUT_OF_SCOPE.search(body) or MULTIPLE_ACTIONS.search(body) or "@" in body:
        return describe("I didn’t change the calendar", "Ask me to book or move one meeting, or find a shared opening.", draft)

    offered = (draft or {}).get("offered")
    option = OFFER.fullmatch(body) if offered else None
    if option:
        number = int(option[1]) if option[1] else ("first", "second", "third").index(option[2].lower()) + 1
        if not 1 <= number <= len(offered["slots"]):
            return describe("That option isn’t on the list", "Choose one of the times I just offered.", draft)
        slot = offered["slots"][number - 1]
        return selected_option(option[3], slot, offered, board)
    if draft and draft.get("selected") and not ACTION.match(body):
        if DATES.search(body) or OTHER_CLOCK.search(body) or DURATION.search(body):
            return describe("Name the meeting or start a new request", "For this option, reply with just a title, such as “Design review”.", draft)
        return selected_option(body, draft["selected"], draft["offered"], board)

    action = ACTION.match(body)
    if UNSUPPORTED_DETAILS.search(body[action.end():] if action else body):
        return describe("I didn’t change the calendar", "I can schedule the configured participants. Meeting links and extra guests need a separate step.", draft)
    focus = (draft or {}).get("focus")
    details = ({"focus": focus} if focus else {}) if action else dict(draft or {})
    if action:
        details["action"] = MODE.get(action[1].lower(), "availability")
    if "action" not in details:
        return describe("What are we scheduling?", "Try “Book a design review”, “Move the Studio check-in”, or “Find a shared opening”.", None)
    if action and action[1].lower() in {"when", "what's"} and not re.search(r"\b(?:free|available|open|meet)\b", body, re.I):
        return describe("Ask for shared availability", "For example, “When are we both free on Wednesday afternoon?”", None)

    date_hits = list(DATES.finditer(body))
    if len(date_hits) == 2 and {hit["days"].lower() for hit in date_hits} & {"week"}:
        selected_day = next((hit for hit in date_hits if hit["days"].lower() != "week"), None)
        if selected_day and re.fullmatch(rf"{DAY}(?:\s+or\s+{DAY})*", selected_day["days"], re.I):
            date_hits = [selected_day]
    date_problem = len(date_hits) > 1
    date_hit = next(iter(date_hits), None)
    duration = list(DURATION.finditer(body))
    duration_problem = None
    if len(duration) > 1:
        duration_problem = "Give me a single duration, such as 30 minutes."
    elif duration:
        amount = duration_minutes(duration[0])
        if 15 <= amount <= 120:
            details["minutes"] = amount
            details.pop("needs_duration", None)
        else:
            duration_problem = "Meeting length must be between 15 and 120 minutes."
    if duration_problem:
        details.pop("minutes", None)
        details["needs_duration"] = True

    if date_problem:
        for key in ("day", "next_week", "this_week", "date_entered"):
            details.pop(key, None)
    elif date_hit:
        details["day"] = " ".join(date_hit["days"].lower().split())
        details["next_week"] = bool(date_hit["next"] or re.search(r"\bnext week\b", body, re.I))
        details["this_week"] = bool(date_hit["this"] or re.search(r"\bthis week\b", body, re.I))
        details["date_entered"] = stamp(now)
    zones, aliases = zone_patterns(board)
    zone_hits = list(zones.finditer(body))
    selected_zones = set()
    ambiguous_zone = AMBIGUOUS_ZONE.search(body) or (UNKNOWN_ZONE.search(body) if not zone_hits else None)
    bad_zone = bool(ambiguous_zone)
    for hit in zone_hits:
        name = re.sub(r"\s+time$", "", hit[0], flags=re.I)
        candidate = aliases.get(hit[0].lower(), aliases.get(name.lower(), name))
        try:
            ZoneInfo(candidate)
        except (ValueError, KeyError):
            bad_zone = True
            continue
        selected_zones.add(candidate)
    if bad_zone or len(selected_zones) > 1:
        details["needs_zone"] = True
        details.pop("zone", None)
    elif selected_zones:
        details["zone"] = selected_zones.pop()
        details.pop("needs_zone", None)

    # A bare duration reply is not an exact time. Preserve string positions for title extraction.
    clock_body = DURATION.sub(lambda m: " " * len(m[0]), body)
    timing_problem = None
    try:
        timing, cutoff = times(clock_body, date_hit)
    except Review as exc:
        timing_problem = str(exc)
        marker = re.search(r"\b(?:at|to|from|between|after|before)\b", clock_body, re.I)
        timing, cutoff = {}, marker.start() if marker else len(body)
    if timing or timing_problem:
        details.pop("range", None)
        details.pop("exact", None)
        details.update(timing)

    # “with Maya” checks the configured participant; it cannot add a recipient.
    with_guest = re.search(r"\bwith\s+(.+?)(?=\s+(?:on\b|to\b|for\b|at\b|from\b|between\b|before\b|after\b)|$)", body, re.I)
    unknown_guest = False
    if with_guest:
        name = with_guest[1]
        cut = min((h.start() - with_guest.start(1) for h in [date_hit, *zone_hits] if h and h.start() >= with_guest.start(1)), default=len(name))
        name = words(name[:cut])
        guest = words(person(board["event"], "guest")["name"])
        if name not in {guest, guest.partition(" ")[0], "the guest", "the attendee"}:
            details["needs_guest"] = True
            unknown_guest = True
        else:
            details.pop("needs_guest", None)

    title_reply = False
    if action and details["action"] in {"move", "create"}:
        end = min(cutoff, *(h.start() for h in [date_hit, with_guest, ambiguous_zone, *zone_hits] if h), len(body))
        title = DURATION.sub("", body[action.end():end])
        title = re.sub(r"^\s*(?:a|an|our|my|the)\s+", "", title, flags=re.I)
        title = re.sub(r"^(?:meeting|call|event|appointment)\s+(?:called|named)\s+", "", title, flags=re.I)
        title = re.sub(r"\s+(?:to|on|for|at|named|called)\s*$", "", title, flags=re.I).strip(" .,!?:\"“”-'’")
        if title:
            details["title"] = title
    elif details.get("waiting") == "title" and not (date_hit or timing or zone_hits or duration or with_guest):
        details["title"] = body.strip(" .,!?:\"“”")
        title_reply = True

    if not action and not (date_hit or timing or timing_problem or zone_hits or ambiguous_zone or duration or with_guest or title_reply):
        return describe("What should I change?", "Give me a time, day, or other scheduling detail, or start a new request.", details)

    mode = details["action"]
    if date_problem:
        return describe("Which day should I use?", "Give me one date, or two weekdays joined by “or”.", details)
    if details.get("needs_duration"):
        return describe("Which meeting length?", duration_problem or "Tell me how long the meeting should be, such as 30 minutes.", details)
    if unknown_guest:
        return describe("Which participant?", f"This desk checks {participants(board)[0]} and {participants(board)[1]}. Use {participants(board)[1]} or start with their calendar profile.", details)
    if timing_problem == "WINDOW_CONFLICT":
        return describe("Which time range?", "Use one start time or one time range per request.", details)
    if timing_problem:
        return describe("Which time did you mean?", "Include am or pm, or use 24-hour times such as 15:30.", details)
    if details.get("needs_zone"):
        return describe("Which time zone?", "Use one city such as London or an IANA zone such as Europe/Berlin.", details)
    chosen = None
    if mode == "move":
        chosen = target_for(board, details.get("title", ""), details.get("focus"))
        if chosen is None:
            details["waiting"] = "title"
            names = ", ".join(f'“{item["title"]}”' for item in meetings(board)[:5])
            return describe("Which meeting should move?", f"Choose an existing meeting by name: {names}.", details)
        length = int((utc(chosen["end"]) - utc(chosen["start"])).total_seconds() // 60)
        if "minutes" in details and details["minutes"] != length:
            del details["minutes"]
            return describe("Keep the existing length", f"“{chosen['title']}” is {length} minutes. Tell me when to move it without changing its length.", details)
    else:
        length = details.get("minutes", 30)
    if mode == "create" and words(details.get("title", "")) in {"", "meeting", "call", "appointment", "event", *ACKNOWLEDGEMENTS}:
        details["waiting"] = "title"
        return describe("What should I call it?", "Tell me the meeting title. I’ll keep the scheduling details you already gave me.", details)
    if mode == "create" and target_for(board, details["title"]):
        details.pop("title", None)
        details["waiting"] = "title"
        return describe("That meeting already exists", "Tell me a different title, or start a request to move the existing meeting.", details)
    if mode == "create" and len(meetings(board)) >= MAX_MEETINGS:
        return describe("This workspace is full", "Open a new Rebook workspace to book more meetings here.", None)
    if details.get("needs_guest"):
        return describe("Confirm the participant", f"Reply “with {participants(board)[1]}” to use this desk’s attendee.", details)
    details.pop("waiting", None)
    details.pop("offered", None)
    if "day" not in details:
        return describe("Which day works?", "Give me a weekday, tomorrow, or a date, such as “Wednesday”.", details)
    if not ("exact" in details or "range" in details or mode == "availability"):
        return describe("What time works?", "Reply with a start time or a range, such as “at 3:30 pm London time” or “afternoon”.", details)

    zone = details.get("zone", person(board["event"], "guest")["zone"])
    try:
        day = details["day"]
        entered = utc(details.get("date_entered", stamp(now)))
        if day == "today":
            day = entered.astimezone(ZoneInfo(zone)).date().isoformat()
        elif re.fullmatch(NAMED_DATE, day):
            tokens = day.replace(",", "").split()
            month = next(MONTH_NUMBERS[token] for token in tokens if token in MONTH_NUMBERS)
            numbers = [int(re.match(r"\d+", token)[0]) for token in tokens if token[0].isdigit()]
            local = entered.astimezone(ZoneInfo(zone)).date()
            year = numbers[1] if len(numbers) > 1 else local.year + ((month, numbers[0]) < (local.month, local.day))
            day = f"{year:04d}-{month:02d}-{numbers[0]:02d}"
        if day == "week":
            local = entered.astimezone(ZoneInfo(zone)).date()
            monday = local + timedelta(days=(7 if details["next_week"] else 0) - local.weekday())
            floor = now.astimezone(ZoneInfo(zone)).date()
            dates = [day for n in range(5) if floor <= (day := monday + timedelta(days=n)) <= floor + timedelta(days=14)]
            if not dates:
                raise Review("WINDOW_OUTSIDE_HORIZON")
        else:
            dates = day_list(day, SimpleNamespace(dated=entered), now, zone, details["next_week"])
            if details.get("this_week"):
                local = entered.astimezone(ZoneInfo(zone)).date()
                end_of_week = local + timedelta(days=6 - local.weekday())
                dates = [day for day in dates if day <= end_of_week]
                if not dates:
                    raise Review("WINDOW_OUTSIDE_HORIZON")
        start, end = (details["exact"], details["exact"] + length) if "exact" in details else details.get("range", [540, 1020])
        if not 0 <= start < end <= 1440:
            raise Review("WINDOW_UNCLEAR")
        if end - start < length:
            return describe("That range is too short", f"Give me at least {length} minutes for this meeting.", details)
        def instant(day, value):
            return local_instant(day + timedelta(days=value // 1440), (value % 1440 // 60, value % 60), zone)
        windows = [Window(stamp(instant(day, start)), stamp(instant(day, end)), zone) for day in dates]
    except Review as exc:
        message = "Try another time or include a more specific time zone." if str(exc) == "CLOCK_CHANGE" else "Choose a day in the next two weeks and a time that doesn’t cross midnight."
        return describe("I couldn’t use that time", message, details)
    title = chosen["title"] if chosen else details.get("title", "Shared availability")
    if len(title) > 100 or "@" in title or "AGW-CANARY-" in title.upper():
        details.pop("title", None)
        details["waiting"] = "title"
        return describe("Choose a simple meeting title", "Use a title of up to 100 characters, without email addresses.", details)
    plan = {"action": mode, "title": title, "minutes": length, "windows": windows_json(windows),
            "target": chosen["uid"] if chosen else None, "version": chosen["version"] if chosen else None,
            "zone": zone, "exact": "exact" in details}
    return {"draft": details, "plan": plan}


def selected_option(title, slot, offered, board):
    draft = {"action": "create", "selected": slot, "offered": offered}
    title = (title or "").strip(" .,!?:\"“”")
    if not words(title) or words(title) in ACKNOWLEDGEMENTS or len(title) > 100 or "AGW-CANARY-" in title.upper():
        return describe("What should I call it?", "Reply with a meeting title of up to 100 characters.", draft)
    if any(words(item["title"]) == words(title) for item in meetings(board)):
        return describe("That meeting already exists", "Give me a new title, or ask to move the existing meeting.", draft)
    if len(meetings(board)) >= MAX_MEETINGS:
        return describe("This workspace is full", "Open a new Rebook workspace to book more meetings here.", None)
    wall_time = utc(slot["start"]).astimezone(ZoneInfo(offered["zone"]))
    draft = {"action": "create", "title": title, "day": wall_time.date().isoformat(), "next_week": False,
             "zone": offered["zone"], "minutes": offered["minutes"], "exact": wall_time.hour * 60 + wall_time.minute}
    return {"draft": draft, "plan": {"action": "create", "title": title, "minutes": offered["minutes"],
            "windows": [dict(start=slot["start"], end=slot["end"], zone=offered["zone"])],
            "target": None, "version": None, "zone": offered["zone"], "exact": True}}


def context(plan, board):
    target = by_uid(board, plan["target"])
    if plan["action"] == "move" and (not target or target["version"] != plan["version"]):
        raise Review("EVENT_CHANGED")
    base = board["event"]
    return target, blocks_for(board, target), person(base, "host"), person(base, "guest")


def by_uid(board, uid):
    return next((item for item in meetings(board) if item["uid"] == uid), None)


def revised_event(plan, board, slot, run_id):
    target, _, _, _ = context(plan, board)
    if target:
        event = {**target, "version": target["version"] + 1}
    else:
        uid = f"{run_id}@rebook.test"
        event = {**board["event"], "uid": uid, "thread": f"<{uid}>", "title": plan["title"], "version": 0}
    return {**event, "start": slot["start"], "end": slot["end"]}


def state_after(board, changed):
    if changed["uid"] == board["event"]["uid"]:
        return {**board, "event": changed}
    items = [item for item in board.get("meetings", []) if item["uid"] != changed["uid"]]
    return {**board, "meetings": sorted([*items, changed], key=lambda item: (item["start"], item["uid"]))}


def scan(plan, board, now):
    target, busy, host, guest = context(plan, board)
    return evaluate([Window(**item) for item in plan["windows"]], busy, target, now,
                    duration=timedelta(minutes=plan["minutes"]), host_policy=host, guest_policy=guest,
                    candidate_limit=300)


def options(rows):
    choices = []
    for row in rows:
        if row["reason"] == "OPEN" and (not choices or row["start"] >= choices[-1]["end"]):
            choices.append(row)
            if len(choices) == 3:
                break
    return choices


def window_summary(output):
    event = output["event"]
    return {"title": "Meeting booked" if output["chat_action"] == "create" else "Meeting moved",
            "text": f"{event['title']} is saved on the calendar. One invite is in the sandbox outbox.",
            "event": {key: event[key] for key in ("title", "start", "end")}, "zone": output["zone"]}


def reply_for(state, reason, output):
    if state == "complete":
        return window_summary(output)
    if state == "proposed":
        return {"title": "Shared openings", "text": "These times fit both calendars. Nothing has been booked.",
                "options": output["options"], "zone": output["zone"], "minutes": output["minutes"]}
    if state == "stopped":
        return {"title": "Run stopped", "text": "The calendar and outbox didn’t change. Start a new request when ready."}
    if reason == "NO_SHARED_SLOT":
        return {"title": "No shared opening", "text": "The requested time doesn’t fit both calendars. Try another time or ask me to find shared openings."}
    if reason == "WORKSPACE_FULL":
        return {"title": "This workspace is full", "text": "Open a new Rebook workspace to book more meetings here."}
    if reason in {"EVENT_CHANGED", "EVENT_EXPIRED"}:
        return {"title": "The meeting needs another look", "text": "It changed or has already started. I didn’t change the calendar. Start a new request with the latest details."}
    return {"title": "Couldn’t finish the request", "text": "The calendar and outbox didn’t change. Open the run for details or try another request."}
