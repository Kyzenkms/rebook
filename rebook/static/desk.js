"use strict";

const byId = (id) => document.getElementById(id);
const all = (selector, root = document) => Array.from(root.querySelectorAll(selector));
const hour = 3_600_000;
const dayLength = 24 * hour;
const state = {
  view: null, run: null, zone: "guest", page: "desk", filter: "all", pending: false,
  ticket: 0, viewTicket: 0, monitoring: null, liveId: null, stopping: false, followLatest: true,
  slot: null, calendarKey: null, candidateKey: null, proofTicket: 0, retry: null,
};
const samplePeople = {
  host: { name: "Alex", zone: "America/New_York", label: "New York" },
  guest: { name: "Maya", zone: "Europe/London", label: "London" },
};
const pageNames = { desk: "Meeting desk", lab: "Test lab", history: "Run history" };
const statuses = {
  running: "Running", complete: "Calendar updated", duplicate: "Duplicate", review: "Needs review",
  stopped: "Stopped", proposed: "Times proposed", filed: "Filed for reading", failed: "Run failed", idle: "Idle",
};
const reasons = {
  OPEN: "Available", FOCUS_TIME: "Protected focus time", ORIGINAL_SLOT: "Already booked here", MIN_NOTICE: "Too little notice",
  WORKING_HOURS: "Outside working hours", OUTSIDE_WINDOW: "Outside requested window",
  THREAD_SCOPE: "The sender, mailbox, or thread doesn’t match this calendar.",
  MAIL_SIZE: "Choose a nonempty email under 48 KB.", MAIL_ENCODING: "Import an .eml with a readable plain-text message.",
  MAIL_ENVELOPE: "The email is missing valid sender, recipient, or message headers.",
  WINDOW_UNCLEAR: "Ask for a specific day, time or time range, and time zone.",
  WINDOW_CONFLICT: "The message gives conflicting timing details. Ask which times work.",
  UNSUPPORTED_REQUEST: "The request asks for an action outside this calendar’s scope.",
  REPLY_IDENTITY_MISMATCH: "From and Reply-To don’t match. Check the sender before replying.",
  AUTOMATED_MAIL: "Rebook won’t send a scheduling reply to an automated message.",
  INVITE_INVALID_DATE: "The invite contains an impossible date.", INVITE_REVERSED_TIME: "The invite ends before it starts.",
  INVITE_ZONE_CONFLICT: "The invite and email give different time zones.", INVITE_TIME_UNREADABLE: "The invite has missing or unreadable times.",
  INVITE_OUTSIDE_SCOPE: "Review the attached calendar invitation before accepting it.", INVITE_NEEDS_REVIEW: "The attached invite needs a correction.",
  NO_SHARED_SLOT: "No opening fits both calendars. Ask for another time range.", INTENT_UNCLEAR: "Ask the sender to confirm they want to move this meeting.",
  HOSTED_UNAVAILABLE: "The hosted check returned no usable answer. Try offline rules with a direct request.",
  TOOL_TIMEOUT: "A tool didn’t answer in time. Try another run.", TOOL_UNAVAILABLE: "The calendar tool didn’t return a usable response.",
  EVENT_CHANGED: "The original invite changed during the run. Review the new version before trying again.",
  MESSAGE_ID_CONFLICT: "A previously handled message ID arrived with different content.",
  OFFER_NOT_FOUND: "This reply doesn’t reference a saved offer in this workspace.",
  OFFER_CHOICE_UNCLEAR: "Reply to the offer with one option number, such as Option 2.",
  OFFER_STALE: "The meeting changed since the offer. Ask for new times.",
  UNSTABLE_CALENDAR: "Availability kept changing. Try again when the calendars settle.",
  DURATION_UNSUPPORTED: "Rebook needs a single meeting duration between 15 and 120 minutes.",
  WINDOW_TOO_WIDE: "Narrow the requested time range to reduce the number of candidate slots.",
  DURATION_CHANGE: "This request also changes the meeting duration. Confirm that change manually.",
  EVENT_EXPIRED: "The original meeting has already started. Review it before moving it.",
  EVENT_TARGET_UNCLEAR: "The message appears to name a different meeting. Check what should move.",
  WINDOW_OUTSIDE_HORIZON: "Ask for a date within the next two weeks.",
  CLOCK_CHANGE: "The requested local time is ambiguous or missing at a clock change.",
  INTERNAL_FAILURE: "The sandbox couldn’t complete the run.", INTERRUPTED: "The previous process stopped before the run finalized.",
  WORKSPACE_FULL: "This workspace is full. Open a new Rebook workspace to book more meetings.",
};

function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  svg.classList.add("icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function setText(id, text) {
  const node = byId(id);
  if (node.textContent !== text) node.textContent = text;
}

function button(text, className, handler) {
  const node = element("button", text, className);
  node.type = "button";
  node.addEventListener("click", handler);
  return node;
}

function statusBadge(status, text = statuses[status]) {
  const badge = element("span", text, "badge");
  badge.dataset.state = status;
  return badge;
}

function runURL(id, suffix = "") { return `/api/run/${id}${suffix}`; }

async function request(url, data, fileType = "message/rfc822") {
  const options = { signal: AbortSignal.timeout(10_000) };
  if (data !== undefined) {
    const file = data instanceof File;
    Object.assign(options, { method: "POST", headers: { "Content-Type": file ? fileType : "application/json", "X-Rebook-Desk": "1" },
      body: file ? data : JSON.stringify(data) });
  }
  let response;
  try { response = await fetch(url, options); }
  catch (_) { throw new Error("Couldn’t reach the local desk. Check that Rebook is running, then reconnect."); }
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(answer.error || "The desk couldn’t complete that action.");
  return answer;
}

function notice(message, retry = null) {
  setText("action-error", message);
  byId("notices").hidden = byId("action-error").hidden = byId("dismiss-error").hidden = !message;
  byId("retry-connection").hidden = !retry;
  state.retry = retry;
}

const formatterCache = new Map();
function format(value, zone, kind) {
  const id = `${kind}/${zone}`;
  if (!formatterCache.has(id)) {
    const options = {
      time: { hour: "2-digit", minute: "2-digit", hourCycle: "h23" },
      day: { weekday: "short", day: "numeric", month: "short" },
      weekday: { weekday: "short" },
      date: { day: "numeric", month: "short" },
    }[kind];
    formatterCache.set(id, new Intl.DateTimeFormat("en-GB", { timeZone: zone, ...options }));
  }
  return formatterCache.get(id).format(new Date(value));
}

function person(role) { return (state.run || state.view)?.event?.[role] || samplePeople[role]; }
function zone() { return person(state.zone).zone; }
function time(value, inZone = zone()) { return format(value, inZone, "time"); }
function day(value, inZone = zone()) { return format(value, inZone, "day"); }
function clockRange(start, end, inZone = zone()) { return `${time(start, inZone)}–${time(end, inZone)}`; }
function interval(start, end, inZone = zone()) {
  const first = day(start, inZone);
  const last = day(end, inZone);
  return first === last ? `${first} · ${clockRange(start, end, inZone)}` : `${first}, ${time(start, inZone)} – ${last}, ${time(end, inZone)}`;
}

function reasonLabel(reason) {
  if (reason === "HOST_BUSY" || reason === "GUEST_BUSY") return `${person(reason === "HOST_BUSY" ? "host" : "guest").name} is busy`;
  return reasons[reason] || "Check the recorded decision for details.";
}

function lastEvent(kind) { return state.run?.events.findLast((event) => event.kind === kind); }
function active() { return state.run?.state === "running"; }
function runningId() { return state.liveId; }

function renderActions() {
  const frozen = !state.view || state.pending || Boolean(runningId());
  for (const control of all("#run-sample, #run-collision, #import-button, #busy-form button, [data-scenario]")) control.disabled = frozen;
  byId("upload-proof").disabled = !state.view;
  byId("stop").disabled = !runningId() || state.stopping;
  setText("stop-label", state.stopping ? "Stopping…" : "Stop run");
  window.rebookChat?.controls(frozen);
}

function renderMail() {
  const scenario = state.run?.scenario;
  // A local chat request is shown in its own composer and transcript.
  const imported = scenario === "import";
  const customEmpty = state.view?.custom && !imported;
  const unknown = scenario === "sender";
  setText("mail-type", imported ? "Imported email" : customEmpty ? "Custom calendar" : state.run && state.run.lane !== "desk" ? "Test run" : "Sample thread");
  setText("mail-initials", imported || customEmpty ? "EM" : unknown ? "?" : "MP");
  setText("mail-from", imported ? "Imported message" : customEmpty ? "Waiting for a message" : unknown ? "Unrecognized sender" : "Maya Patel");
  setText("mail-subject", imported ? "Private sandbox intake" : customEmpty ? state.view.event.title : "Re: Studio check-in");
  setText("mail-body", imported ? "Rebook keeps the original email private. See its interpreted window and decisions below." :
    customEmpty ? "Import a reply addressed to this workspace’s calendar thread." : scenario === "ambiguous" ?
      "Could we move our Studio check-in sometime after lunch?" : (scenario === "natural" ? state.view?.natural_body : state.view?.body) || byId("mail-body").textContent);
  byId("mail-reference").hidden = !imported;
  if (imported) setText("mail-reference", `Input fingerprint ${state.run.input_sha.slice(0, 12)}…`);
}

const slotTitles = { busy: "Busy", focus: "Focus time", meeting: "Meeting", proposed: "Candidate", previous: "Previous slot", stale: "Slot taken" };
const slotDescriptions = {
  busy: "This existing booking blocks overlapping candidates.", focus: "Rebook keeps this focus time free of meetings.",
  meeting: "This is the time currently saved in the calendar.", proposed: "This opening passed the available calendar checks. It is not booked yet.",
  previous: "The meeting held this time before the update.", stale: "Another booking claimed this time before Rebook could write the update.",
};

function slotInfo(role, type, entry) {
  return { key: `${role}/${type}/${entry.uid || ""}/${entry.start}/${entry.end}`, role, type, start: entry.start, end: entry.end, title: entry.title };
}

function showSlot(slot) {
  state.slot = slot;
  byId("slot-inspection").hidden = !slot;
  for (const target of all("[data-slot-key]", byId("calendar-board"))) target.setAttribute("aria-pressed", String(target.dataset.slotKey === slot?.key));
  if (!slot) return;
  setText("slot-title", `${person(slot.role).name} · ${slot.title || slotTitles[slot.type]}`);
  setText("slot-detail", `${interval(slot.start, slot.end)} (${person(state.zone).label}). ${slotDescriptions[slot.type]}`);
}

function slotButton(slot, className) {
  const target = button(null, className, () => {
    const selected = state.slot?.key === slot.key ? null : slot;
    showSlot(selected);
    if (selected && matchMedia("(pointer: coarse)").matches) byId("slot-inspection").scrollIntoView({ block: "nearest" });
  });
  target.dataset.slotKey = slot.key;
  target.setAttribute("aria-pressed", String(state.slot?.key === slot.key));
  const label = `${person(slot.role).name}: ${slot.title || slotTitles[slot.type]}, ${interval(slot.start, slot.end)}`;
  target.setAttribute("aria-label", label);
  if (className.startsWith("slot ")) target.title = label;
  return target;
}

function laneEntries(role, board, previous, chosen, stale) {
  return [
    ...(stale?.calendar === role ? [slotInfo(role, "stale", stale)] : []),
    ...[board.event, ...(board.meetings || [])].map((meeting) => slotInfo(role, "meeting", meeting)),
    ...board.busy.filter((block) => block.who === role && block.kind === "focus").map((block) => slotInfo(role, "focus", block)),
    ...board.busy.filter((block) => block.who === role && block.kind !== "focus").map((block) => slotInfo(role, "busy", block)),
    ...chosen.map((slot) => slotInfo(role, "proposed", slot)),
    ...(previous ? [slotInfo(role, "previous", previous)] : []),
  ];
}

function clip(entry, start, end) {
  const first = Math.max(start, Date.parse(entry.start));
  const last = Math.min(end, Date.parse(entry.end));
  return last > first ? { entry, first, last } : null;
}

function visibleSegments(entries, start, end) {
  const clipped = entries.map((entry) => clip(entry, start, end)).filter(Boolean);
  const boundaries = [...new Set(clipped.flatMap(({first, last}) => [first, last]))].sort((a, b) => a - b);
  const segments = [];
  for (let i = 0; i < boundaries.length - 1; i++) {
    const first = boundaries[i], last = boundaries[i + 1];
    const visible = clipped.find((piece) => piece.first <= first && piece.last >= last);
    if (!visible) continue;
    const prior = segments.at(-1);
    if (prior?.entry === visible.entry && prior.last === first) prior.last = last;
    else segments.push({ entry: visible.entry, first, last });
  }
  return segments;
}

function axisFor(date, periods) {
  const midnight = Date.parse(`${date}T00:00:00Z`);
  const within = periods.map((entry) => clip(entry, midnight, midnight + dayLength)).filter(Boolean);
  if (!within.length) return [midnight + 14 * hour, midnight + 17 * hour];
  const first = Math.floor(Math.min(...within.map((entry) => entry.first)) / hour) * hour;
  let last = Math.ceil(Math.max(...within.map((entry) => entry.last)) / hour) * hour;
  if (!state.view.custom && first >= midnight + 14 * hour && last <= midnight + 17 * hour) return [midnight + 14 * hour, midnight + 17 * hour];
  last = Math.min(midnight + dayLength, Math.max(last, first + 3 * hour));
  return [Math.min(first, last - 3 * hour), last];
}

function atPosition(node, start, length, point) {
  node.style.setProperty("--left", `${(point - start) / length * 100}%`);
  return node;
}

function renderCalendar({ animate = false } = {}) {
  const board = state.run || state.view;
  if (!board || !state.view) return;
  const saved = [board.event, ...(board.meetings || [])];
  const current = state.run?.output?.event || board.event;
  const proposal = state.run?.state === "proposed";
  const replacement = state.run?.state === "complete";
  const created = state.run?.output?.chat_action === "create";
  const previous = replacement && !created ? state.run.output.old_event || state.run.output.before : null;
  const chosen = lastEvent("CHOSEN");
  const rejected = lastEvent("WRITE_REJECTED");
  const stale = lastEvent("COLLISION")?.data || (rejected?.data.reason === "GUEST_BUSY" ? { ...rejected.data, calendar: "guest" } : null);
  const selections = proposal ? state.run.output.options : active() && chosen && chosen.seq > (rejected?.seq || 0) ? [chosen.data.slot] : [];
  const windows = lastEvent("REQUEST")?.data.windows || [];
  const key = JSON.stringify([current, saved, board.busy, state.zone, replacement, previous, stale, selections, windows, Boolean(proposal)]);
  if (key === state.calendarKey) return;
  state.calendarKey = key;
  for (const control of all("[data-zone]")) {
    control.textContent = person(control.dataset.zone).label;
    control.setAttribute("aria-pressed", String(control.dataset.zone === state.zone));
  }
  byId("calendar-description").dataset.mode = proposal ? "proposal" : "move";
  setText("calendar-description", proposal && !state.run.output.shared_calendars ? "Organizer’s calendar and the sender’s stated availability." : "Both calendars in the same time zone.");
  setText("meeting-title", current.title);
  const minutes = (Date.parse(current.end) - Date.parse(current.start)) / 60_000;
  setText("meeting-hint", `${created ? "New meeting" : replacement ? "Updated meeting" : "Current meeting"} · ${minutes} min · version ${current.version}`);
  setText("meeting-time", interval(current.start, current.end));
  byId("stale-key").hidden = !stale;
  byId("previous-key").hidden = !previous;
  byId("candidate-key").hidden = !selections.length;

  const periods = [current, previous, stale, ...selections, ...windows].filter(Boolean);
  const dates = new Set(state.view.custom ? [] : ["2026-12-01", "2026-12-02"]);
  for (const period of periods) {
    dates.add(period.start.slice(0, 10));
    dates.add(new Date(Date.parse(period.end) - 1).toISOString().slice(0, 10));
  }
  for (const meeting of saved) {
    if (dates.size >= 5) break;
    dates.add(meeting.start.slice(0, 10));
  }
  const roles = proposal && !state.run.output.shared_calendars ? ["host"] : ["host", "guest"];
  const canvas = byId("calendar-board");
  const priorFocus = canvas.contains(document.activeElement) ? document.activeElement.dataset.slotKey : null;
  const ledgerFocused = document.activeElement.matches(".slot-ledger summary");
  const ledgerOpen = canvas.querySelector(".slot-ledger")?.open;
  const rendered = document.createDocumentFragment();
  const slotIndex = new Map();
  let dense = false;
  for (const date of [...dates].sort()) {
    const [start, end] = axisFor(date, [...periods, ...saved]);
    const length = end - start;
    const count = Math.min(4, length / hour);
    const ticks = Array.from({ length: count + 1 }, (_, index) => start + length * index / count);
    const group = element("section", null, "calendar-day");
    const axis = element("div", null, "day-axis");
    const label = element("h3", format(start, zone(), "weekday"), "day-name");
    const lastDate = format(end - 1, zone(), "date");
    const firstDate = format(start, zone(), "date");
    label.append(element("small", firstDate === lastDate ? firstDate : `${firstDate}–${lastDate}`));
    const tickLabels = element("div", null, "hours");
    for (const tick of ticks) tickLabels.append(atPosition(element("span", time(tick), "tick-label"), start, length, tick));
    axis.append(label, tickLabels);
    group.append(axis);
    for (const role of roles) {
      const name = person(role).name;
      const row = element("div", null, "cal-row");
      const identity = element("div", null, "who");
      const initials = name.trim().split(/\s+/).slice(0, 2).map((part) => Array.from(part)[0]).join("").toUpperCase();
      const avatar = element("span", initials, "avatar");
      avatar.dataset.person = role;
      avatar.setAttribute("aria-hidden", "true");
      identity.append(avatar, element("span", name));
      const track = element("div", null, "cal-track");
      track.setAttribute("role", "group");
      track.setAttribute("aria-label", `${name} on ${day(start)}, ${clockRange(start, end)}`);
      for (const tick of ticks.slice(1, -1)) {
        const line = atPosition(element("span", null, "grid-line"), start, length, tick);
        line.setAttribute("aria-hidden", "true");
        track.append(line);
      }
      for (const piece of visibleSegments(laneEntries(role, board, previous, selections, stale), start, end)) {
        const slot = piece.entry;
        slotIndex.set(slot.key, slot);
        const width = (piece.last - piece.first) / length * 100;
        dense ||= width < 10;
        const control = atPosition(slotButton(slot, `slot ${slot.type}${animate && slot.type === "meeting" && slot.title === current.title ? " suggestion" : ""}`), start, length, piece.first);
        control.style.setProperty("--width", `${width}%`);
        control.dataset.labelled = String(width >= 8);
        control.dataset.narrow = String(width < 17);
        if (width >= 8) control.append(element("span", slot.title && slot.type === "meeting" ? slot.title : slotTitles[slot.type], "slot-text"));
        track.append(control);
      }
      row.append(identity, track);
      group.append(row);
    }
    rendered.append(group);
  }
  const ledger = element("details", null, "slot-ledger");
  ledger.dataset.dense = String(dense);
  ledger.open = Boolean(ledgerOpen);
  const ledgerTitle = element("summary", "Calendar entries");
  ledgerTitle.append(icon("chevron"));
  const ledgerList = element("ul");
  for (const slot of slotIndex.values()) {
    const row = element("li");
    const entry = slotButton(slot, "entry-button");
    entry.append(element("strong", `${person(slot.role).name} · ${slot.title || slotTitles[slot.type]}`), element("span", interval(slot.start, slot.end)));
    row.append(entry);
    ledgerList.append(row);
  }
  ledger.append(ledgerTitle, ledgerList);
  if (slotIndex.size) rendered.append(ledger);
  canvas.replaceChildren(rendered);
  canvas.setAttribute("aria-busy", "false");
  if (priorFocus) {
    const previousControl = all("[data-slot-key]", canvas).find((node) => node.dataset.slotKey === priorFocus && node.getClientRects().length);
    (previousControl || canvas).focus({ preventScroll: true });
  }
  if (ledgerFocused && ledgerTitle.getClientRects().length) ledgerTitle.focus({ preventScroll: true });
  showSlot(slotIndex.get(state.slot?.key) || null);
  const schedule = byId("workspace-meetings");
  schedule.hidden = saved.length < 2;
  setText("meeting-count", `${saved.length} saved meetings`);
  byId("meeting-list").replaceChildren(...saved.sort((a, b) => a.start.localeCompare(b.start)).map((meeting) => {
    const line = element("li", null, "saved-meeting");
    line.append(element("strong", meeting.title), element("span", interval(meeting.start, meeting.end)));
    return line;
  }));
}

function renderCandidates() {
  const scan = lastEvent("SCAN");
  const key = `${state.run?.id}/${scan?.seq}/${state.zone}`;
  if (key === state.candidateKey) return;
  state.candidateKey = key;
  const details = byId("decisions");
  details.hidden = !scan;
  if (!scan) { details.open = false; return; }
  const candidates = scan.data.candidates;
  const open = candidates.filter((slot) => slot.reason === "OPEN").length;
  setText("decision-label", `Checked slots · ${candidates.length} checked, ${open} open`);
  const table = element("table", null, "candidate-table");
  const head = table.createTHead().insertRow();
  for (const label of ["Candidate", "Calendar check"]) {
    const cell = element("th", label); cell.scope = "col"; head.append(cell);
  }
  const body = table.createTBody();
  for (const slot of candidates) {
    const row = body.insertRow();
    row.dataset.reason = slot.reason;
    row.insertCell().textContent = interval(slot.start, slot.end);
    row.insertCell().textContent = reasonLabel(slot.reason);
  }
  byId("candidate-list").replaceChildren(table);
}

function eventWords({kind, data}) {
  const slotTime = (slot) => `${day(slot.start)} · ${time(slot.start)}`;
  switch (kind) {
    case "RECEIVED": return ["Request received", data.watched ? "Watched inbox · offline" : data.scenario === "chat" ? "Scheduling chat · offline" : data.scenario === "import" ? "Imported email · offline" : data.engine === "rules" ? "Offline rules" : "Hosted intent check"];
    case "MAIL_PARSED": return ["Read plain text", data.hidden_html_indicator ? "Hidden HTML ignored" : "Attachments kept out of the planner"];
    case "CHAT_PARSED": return ["Read chat request", `${{create: "Book a meeting", move: "Move a meeting", availability: "Find shared availability"}[data.action]} · ${data.minutes} min`];
    case "AUTHORITY": return ["Thread verified", "Organizer and attendee match"];
    case "INTENT": return ["Hosted intent checked", `${data.accepted ? "Move request" : "Needs review"} · ${data.tokens} tokens`];
    case "INTENT_FALLBACK": return ["Continued offline", "The request passed offline rules"];
    case "REQUEST": return ["Time window understood", `${data.windows.length} day${data.windows.length === 1 ? "" : "s"} · ${data.windows[0].zone.replaceAll("_", " ")}`];
    case "CALENDARS": return ["Read calendar availability", `${data.busy.length} busy or focus blocks`];
    case "SCAN": return ["Checked candidate slots", `${data.candidates.length} checked · ${data.candidates.filter((slot) => slot.reason === "OPEN").length} open`];
    case "OFFER_CHECK": return ["Rechecked alternatives", reasonLabel(data.reason)];
    case "CHOSEN": return ["Selected an opening", `${slotTime(data.slot)} · attempt ${data.attempt}`];
    case "COLLISION": return ["Slot taken mid-run", `${slotTime(data)} · ${data.writer_pid ? `Calendar writer ${data.writer_pid}` : "Competing booking"}`];
    case "WRITE_REJECTED": return ["Stale write blocked", reasonLabel(data.reason)];
    case "COMMIT_CHECK": return ["Slot rechecked at write", "Still open inside the transaction"];
    case "REPLAN": return ["Rechecking both calendars", "The stale slot won’t be used"];
    case "COMMITTED": return [data.chat_action ? "Calendar and invite verified" : "Calendar and reply verified", `Invite v${data.event?.version ?? data.after.version} · one sandbox delivery`];
    case "TOOL_WAIT": return ["Tool pending", { hosted_intent: "Hosted intent request", competing_booking: "Independent calendar writer", delayed_calendar_read: "Delayed calendar read" }[data.tool] || "Waiting for a tool response"];
    case "TOOL_DONE": return ["Tool finished", "Calendar read returned"];
    case "TOOL_ERROR": return ["Tool unavailable", data.status ? `Provider returned HTTP ${data.status}` : "No usable response"];
    case "STOPPED": return ["Run stopped", `${data.stop_ms} ms · ${data.pending_tool_canceled ? "pending tool canceled" : "no write"}`];
    case "FILED": return ["Filed in Reading", "No reply or calendar write"];
    case "PROPOSED": return ["Times proposed", `${data.options.length} options · no booking made`];
    case "OFFERED": return ["Email offer saved", `${data.options.length} options · meeting unchanged`];
    case "DUPLICATE": return ["Duplicate delivery", "No second calendar change or reply"];
    case "INVITE_CHECK": return ["Checked attached invite", `${data.issues.length} issue${data.issues.length === 1 ? "" : "s"} found`];
    case "LAB_INPUT": return ["Applied test input", `Maya is busy until ${data.guest_busy_until_utc} UTC`];
    default: return [kind === "REVIEW" ? "Needs human review" : "Run ended", reasonLabel(data.reason)];
  }
}

function renderMonitor(follow = false) {
  const run = state.run;
  const status = run?.state || "idle";
  const events = run?.events || [];
  byId("run-state").dataset.state = status;
  setText("run-state", statuses[status]);
  setText("run-tag", run ? `Run ${run.id.slice(0, 10)}` : "Awaiting input");
  const intent = lastEvent("INTENT");
  setText("run-cost", intent ? `${intent.data.tokens} tokens · $0` : "$0 external spend");
  byId("rail-empty").hidden = Boolean(run);
  byId("event-count").hidden = !events.length;
  setText("event-count", `${events.length} event${events.length === 1 ? "" : "s"}`);

  const tail = events.at(-1);
  const progressed = lastEvent("COMMIT_CHECK") ? 2 : lastEvent("REQUEST") ? 1 : 0;
  const done = status === "complete" || status === "proposed" ? 3 : status === "filed" || status === "duplicate" ? 1 : run ? progressed : 0;
  const stageTitles = ["Reading the request", "Checking both calendars", "Verifying the outcome"];
  setText("live-step", status === "running" ? stageTitles[progressed] : "");
  all("#run-stages li").forEach((step, index) => {
    const marker = step.querySelector(".stage-marker");
    const stage = index < done ? "done" : !run || index > done || status === "duplicate" || status === "filed" ? "waiting" : active() ? "active" : "held";
    if (step.dataset.state === stage) return;
    step.dataset.state = stage;
    const old = step.querySelector(".sr-only");
    if (old) old.remove();
    step.append(element("span", { done: " Complete", waiting: " Waiting", active: " In progress", held: " Ended here" }[stage], "sr-only"));
    if (stage === "active") step.setAttribute("aria-current", "step"); else step.removeAttribute("aria-current");
    if (stage === "done") marker.replaceChildren(icon("check"));
    else if (stage === "held") marker.replaceChildren(icon("stop"));
    else marker.textContent = String(index + 1);
  });

  const timeline = byId("timeline");
  const key = `${run?.id}/${state.zone}`;
  const reset = key !== timeline.dataset.log;
  const prior = reset ? 0 : timeline.childElementCount;
  const atEnd = reset || timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight < 24;
  timeline.hidden = !tail;
  timeline.dataset.log = key;
  if (reset) timeline.replaceChildren();
  const fragment = document.createDocumentFragment();
  for (const event of events.slice(prior)) {
    const row = element("li");
    row.dataset.kind = event.kind;
    const [name, detail] = eventWords(event);
    const copy = element("div");
    copy.append(element("strong", name), element("small", detail));
    row.append(element("span", String(event.seq).padStart(2, "0"), "seq"), copy);
    fragment.append(row);
  }
  timeline.append(fragment);
  if (follow && atEnd && tail && state.page === "desk") timeline.scrollTop = timeline.scrollHeight;
}

function note(title, detail, glyph = "check", tone = "neutral") {
  const node = element("div", null, "outcome-note");
  node.dataset.tone = tone;
  const words = element("div");
  words.append(element("strong", title), element("p", detail));
  node.append(icon(glyph), words);
  return node;
}

function compareTimes(before, after) {
  const comparison = element("div", null, "comparison");
  const item = (label, slot) => {
    const node = element("div", null, "compare-slot");
    node.append(element("span", label), element("strong", interval(slot.start, slot.end)));
    return node;
  };
  comparison.append(item("Previous time", before), icon("arrow"), item("Updated time", after));
  return comparison;
}

function renderResult() {
  const run = state.run;
  const out = run?.output;
  const target = byId("result-content");
  const wasOpen = target.querySelector(".reply-view")?.open;
  target.replaceChildren();
  byId("result-state").dataset.state = run?.state || "idle";
  setText("result-state", run ? statuses[run.state] : "No run yet");
  byId("artifacts").hidden = !out;
  if (!out) {
    const current = run?.events.at(-1);
    target.append(note(current ? eventWords(current)[0] : "The result appears here", current ?
      "Rebook will record any calendar change and its matching reply when the run ends." :
      "Process a request to see what changed, or check a proof ZIP from an earlier run.", current ? "activity" : "receipt"));
    return;
  }
  for (const name of ["bundle", "trace", "receipt", "reply", "invite"]) {
    const link = byId(`${name}-link`);
    link.hidden = (name === "reply" && !out.reply_sha256) || (name === "invite" && !out.invite_sha256);
    link.href = runURL(run.id, `/${name}`);
  }
  setText("reply-link", run.state === "proposed" ? "Offer .eml" : out.chat_action ? "Invitation .eml" : "Reply .eml");
  if (run.state === "complete") {
    if (out.chat_action === "create") {
      target.append(note(`${out.event.title} booked`, `${interval(out.event.start, out.event.end)} (${person(state.zone).label}). The invite was verified and saved to the sandbox outbox.`, "calendar"));
    } else {
      target.append(compareTimes(out.old_event || out.before, out.event || out.after));
      target.append(note(out.chat_action ? `${out.event.title} moved` : "Invite and sandbox reply verified", lastEvent("WRITE_REJECTED") ?
        "Rebook found another opening after the first slot was taken." : "The participants and meeting length stayed the same."));
    }
    const reply = element("details", null, "reply-view");
    reply.open = Boolean(wasOpen);
    const summary = element("summary");
    summary.append(icon("mail"), element("span", out.chat_action ? "Read the sandbox invitation" : "Read the sandbox reply"), icon("chevron"));
    const content = element("div", null, "reply-content");
    content.append(element("small", `To ${out.recipient || run.event.attendee}`), element("p", out.reply_preview, "reply-body"));
    reply.append(summary, content);
    target.append(reply);
  } else if (run.state === "stopped") {
    target.append(note(`Stopped in ${out.stop_ms} ms`, `${out.pending_tool_canceled ? "Pending tool canceled. " : ""}Calendar and outbox unchanged.${out.inbox_paused ? " Watched inbox paused." : ""}`, "stop", "review"));
  } else if (run.state === "proposed") {
    target.append(note(out.reply_sha256 ? "Offer saved to the sandbox outbox" : "Suggested openings", out.reply_sha256 ?
      "The original meeting is unchanged. The attendee can reply to the offer with one option number." : out.shared_calendars ?
        "Both calendars have room at these times. Nothing has been booked." :
        `Based on ${person("host").name}’s calendar and the sender’s stated window. No invite or reply was saved.`, "clock"));
    const options = element("ol", null, "options");
    for (const option of out.options) options.append(element("li", interval(option.start, option.end)));
    target.append(options);
  } else if (run.state === "filed") {
    const link = element("a", "Open Reading folder", "text-link"); link.href = "#history?reading=1";
    target.append(note("Filed in Reading", "Calendar and outbox unchanged.", "mail"), link);
  } else if (run.state === "duplicate") {
    const link = element("a", `Open original run ${out.prior_run.slice(0, 10)}`, "text-link");
    link.href = `#run/${out.prior_run}`;
    target.append(note("Already handled", "No second reply, invite, or calendar update was written.", "history"), link);
  } else {
    target.append(note(statuses[run.state], reasonLabel(run.reason), "alert", run.state === "failed" ? "error" : "review"));
    const issues = lastEvent("INVITE_CHECK")?.data.issues || [];
    if (issues.length) {
      const list = element("ul", null, "outcome-issues");
      for (const issue of issues) list.append(element("li", reasonLabel(issue)));
      target.append(list, element("p", "Ask the sender to confirm both times and the time zone before accepting."));
    }
  }
}

function renderHistory() {
  const rows = state.view?.history || [];
  const visible = rows.filter((run) => state.filter === "all" || (state.filter === "other" ?
    !["complete", "review", "stopped"].includes(run.state) : run.state === state.filter));
  setText("history-count", !state.view ? "Loading runs…" : `${visible.length} ${visible.length === 1 ? "run" : "runs"}${state.filter === "all" ? "" : ` shown of ${rows.length}`}`);
  const list = byId("run-history");
  const prior = list.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
  list.replaceChildren(...(visible.length ? visible.map((run) => {
    const row = element("li");
    const link = element("a"); link.href = `#run/${run.id}`;
    if (run.id === state.run?.id) link.setAttribute("aria-current", "true");
    const description = element("span", null, "history-label");
    description.append(element("strong", state.view.scenarios[run.scenario] || "Calendar run"),
      element("small", `${day(run.started, "UTC")} at ${time(run.started, "UTC")} UTC · ${run.id.slice(0, 10)}`));
    link.append(description, statusBadge(run.state), icon("arrow"));
    row.append(link);
    return row;
  }) : [element("li", rows.length ? "No runs match this filter. Choose All outcomes." : "No runs yet. Start a request from the meeting desk.", "history-empty")]));
  if (prior) all("a", list).find((link) => link.getAttribute("href") === prior)?.focus({ preventScroll: true });

  const reading = state.view?.reading || [];
  setText("reading-count", String(reading.length));
  byId("reading-folder").replaceChildren(...(reading.length ? reading.map((entry) => {
    const article = element("article");
    article.append(element("strong", entry.subject), element("p", entry.body));
    return article;
  }) : [element("p", "List mail filed here never books or moves a meeting.")]));
}

async function refreshView() {
  const ticket = ++state.viewTicket;
  const next = await request("/api/view");
  if (ticket !== state.viewTicket) return state.view;
  const historyChanged = JSON.stringify([next.history, next.reading]) !== JSON.stringify([state.view?.history, state.view?.reading]);
  state.view = next;
  state.liveId = next.history.find((run) => run.state === "running")?.id || null;
  setText("clock-label", next.live_clock ? "Current clock" : "Replay clock");
  setText("clock-value", `${day(next.as_of, "UTC")} · ${time(next.as_of, "UTC")} UTC`);
  byId("clock-value").dateTime = next.as_of;
  setText("workspace-title", next.event.title);
  byId("watch-status").hidden = !next.watching;
  byId("watch-status").dataset.paused = String(next.watch_paused);
  byId("resume-watch").hidden = !next.watch_paused;
  setText("watch-copy", next.watch_paused ? "Inbox paused. Pending files will wait." : "Watching the inbox for new .eml files.");
  byId("lab-nav").hidden = byId("inbox-toolbar").hidden = byId("engine-options").hidden = next.custom;
  byId("engine").querySelector('[value="hosted"]').disabled = !next.hosted_available;
  setText("engine-note", next.hosted_available ? "Hosted mode only reads the synthetic sample." : "The hosted option needs a key and only reads the synthetic sample.");
  if (historyChanged) renderHistory();
  renderActions();
  return next;
}

function routeFromHash() {
  const [path, query] = location.hash.slice(1).split("?");
  const run = /^run\/([a-f0-9]{16})$/.exec(path);
  const params = new URLSearchParams(query);
  const filter = params.get("outcome");
  return { screen: path === "history" ? "history" : path === "lab" && state.view && !state.view.custom ? "lab" : "desk", run: run?.[1],
    filter: ["complete", "review", "stopped", "other"].includes(filter) ? filter : "all", reading: params.get("reading") === "1",
    receipt: params.get("receipt") === "1" };
}

function showPage({screen, filter = state.filter, reading = false}, focus = true) {
  state.page = screen;
  for (const view of all("[data-screen]")) view.hidden = view.id !== screen;
  for (const link of all(".primary-nav a")) {
    if (link.getAttribute("href") === `#${screen}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (screen === "history") {
    state.filter = filter;
    byId("history-filter").value = filter;
    if (reading) byId("reading-folder").closest("details").open = true;
    renderHistory();
  }
  setText("location-title", pageNames[screen]);
  document.title = `${pageNames[screen]} · Rebook`;
  if (focus) {
    byId(screen).querySelector("[data-screen-title]").focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }
}

function clearVerification() {
  state.proofTicket++;
  byId("verification").hidden = true;
}

async function selectRun(id, { follow = true } = {}) {
  if (state.monitoring === id) return;
  const ticket = ++state.ticket;
  state.monitoring = id;
  state.slot = null;
  clearVerification();
  byId("decisions").open = false;
  const reply = byId("result-content").querySelector(".reply-view");
  if (reply) reply.open = false;
  let lastSequence = 0;
  try {
    while (ticket === state.ticket) {
      const run = await request(runURL(id));
      if (ticket !== state.ticket) return;
      if (run.events.length !== lastSequence || state.run?.state !== run.state) {
        const animate = run.state === "complete" && state.run?.id === run.id && state.run.state === "running";
        state.run = run;
        if (active()) state.liveId = run.id;
        else if (state.liveId === run.id) state.liveId = null;
        lastSequence = run.events.length;
        if (!active()) state.stopping = false;
        renderMail();
        renderCalendar({ animate });
        renderCandidates();
        renderMonitor(follow);
        renderResult();
        renderActions();
      }
      if (!active()) {
        await refreshView();
        if (run.scenario === "chat") await window.rebookChat?.refresh();
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, 165));
    }
  } finally {
    if (ticket === state.ticket) state.monitoring = null;
  }
}

async function route({ focus = true } = {}) {
  if (state.view?.custom && /^#lab(?:\?|$)/.test(location.hash)) history.replaceState(null, "", "#desk");
  const destination = routeFromHash();
  showPage(destination, focus);
  state.followLatest = !destination.run;
  if (!state.view) return;
  const id = destination.run || (destination.screen === "desk" ? runningId() || state.view.history[0]?.id : null);
  if (id && state.run?.id !== id) {
    try { await selectRun(id, { follow: !destination.run }); }
    catch (failure) { notice(failure.message, reconnect); }
  }
  if (destination.receipt && id === state.run?.id) {
    const heading = byId("result-title");
    heading.focus({ preventScroll: true });
    heading.scrollIntoView({ block: "start" });
  }
}

async function launch(scenario, { busy, file } = {}) {
  if (state.pending || runningId() || !state.view) return;
  if (file && (!file.size || file.size > 48 * 1024)) { notice(reasons.MAIL_SIZE); return; }
  notice("");
  state.pending = true;
  renderActions();
  try {
    if (file == null) {
      const engineOptions = document.querySelector(".engine-options");
      if (engineOptions) engineOptions.open = false;
    }
    const answer = file ? await request("/api/inbox", file) : await request("/api/run", {
      scenario, engine: byId("engine").value, ...(busy ? { busy_until: busy } : {}),
    });
    state.liveId = answer.id;
    if (state.page !== "desk") {
      history.pushState(null, "", "#desk");
      showPage({ screen: "desk" });
    } else {
      history.replaceState(null, "", "#desk");
    }
    state.followLatest = true;
    const activity = byId("activity-title");
    if (scenario === "stop" || matchMedia("(max-width: 690px)").matches) activity.scrollIntoView({ block: "start" });
    await selectRun(answer.id);
  } catch (failure) {
    notice(failure.message, reconnect);
  } finally {
    state.pending = false;
    renderActions();
  }
}

async function useVerification(work, checked) {
  const ticket = ++state.proofTicket;
  const target = byId("verification");
  target.hidden = false;
  target.dataset.pending = "true";
  target.dataset.error = "false";
  target.textContent = "Checking proof…";
  try {
    const result = await work();
    if (ticket !== state.proofTicket) return;
    target.dataset.error = String(!result.valid);
    target.textContent = checked(result);
  } catch (failure) {
    if (ticket !== state.proofTicket) return;
    target.dataset.error = "true";
    target.textContent = failure.message;
  } finally {
    if (ticket === state.proofTicket) target.dataset.pending = "false";
  }
}

async function reconnect() {
  notice("");
  try {
    await refreshView();
    const { run } = routeFromHash();
    if (run || state.view.history.length) await selectRun(run || state.view.history[0].id);
    else { renderMail(); renderCalendar(); renderMonitor(); renderResult(); }
  } catch (failure) { notice(failure.message, reconnect); }
}

byId("run-sample").addEventListener("click", () => launch("desk"));
byId("run-collision").addEventListener("click", () => launch("collision"));
for (const control of all("[data-scenario]")) control.addEventListener("click", () => launch(control.dataset.scenario));
byId("busy-form").addEventListener("submit", (event) => { event.preventDefault(); launch("desk", { busy: byId("busy-until").value }); });
byId("import-button").addEventListener("click", () => byId("import-file").click());
byId("import-file").addEventListener("change", (event) => {
  const [file] = event.target.files;
  event.target.value = "";
  if (file) launch("import", { file });
});
byId("engine").addEventListener("change", (event) => setText("engine-caption", event.target.value === "hosted" ? "Hosted AI" : "Offline rules"));
byId("resume-watch").addEventListener("click", async () => {
  try { await request("/api/watch/resume", {}); await refreshView(); }
  catch (failure) { notice(failure.message, reconnect); }
});
byId("stop").addEventListener("click", async () => {
  const id = runningId();
  if (!id || state.stopping) return;
  state.stopping = true;
  renderActions();
  try {
    await request(runURL(id, "/stop"), {});
    if (state.monitoring !== id) await selectRun(id);
  } catch (failure) {
    state.stopping = false;
    renderActions();
    notice(failure.message, reconnect);
  }
});
byId("verify").addEventListener("click", () => useVerification(
  () => request(runURL(state.run.id, "/verify")),
  (result) => result.valid ? `Verified: ${result.checks.join(" · ")}. Receipt ${result.tail.slice(0, 12)}…` : "Receipt verification failed. Download the proof again or inspect the trace.",
));
byId("upload-proof").addEventListener("click", () => byId("proof-file").click());
byId("proof-file").addEventListener("change", (event) => {
  const [file] = event.target.files;
  event.target.value = "";
  if (file) useVerification(() => request("/api/proof", file, "application/zip"),
    (result) => result.valid ? "Proof ZIP verified independently of this desk." : "Proof ZIP failed verification. The files do not match the receipt.");
});
for (const control of all("[data-zone]")) control.addEventListener("click", () => {
  if (state.zone === control.dataset.zone) return;
  state.zone = control.dataset.zone;
  renderCalendar(); renderCandidates(); renderMonitor(); renderResult();
});
byId("clear-slot").addEventListener("click", () => {
  const key = state.slot?.key;
  const previous = all("[data-slot-key]").find((control) => control.dataset.slotKey === key && control.getClientRects().length);
  showSlot(null);
  (previous || byId("calendar-board")).focus({ preventScroll: true });
});
byId("history-filter").addEventListener("change", (event) => {
  state.filter = event.target.value;
  history.replaceState(null, "", state.filter === "all" ? "#history" : `#history?outcome=${state.filter}`);
  renderHistory();
});
byId("retry-connection").addEventListener("click", () => state.retry?.());
byId("dismiss-error").addEventListener("click", () => notice(""));
document.querySelector(".skip").addEventListener("click", (event) => { event.preventDefault(); byId("main-content").focus(); });
document.addEventListener("pointerdown", (event) => {
  for (const disclosure of all(".engine-options[open], .individual-files[open]")) if (!disclosure.contains(event.target)) disclosure.open = false;
}, { passive: true });
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  const disclosure = event.target.closest?.(".engine-options[open], .individual-files[open]");
  if (disclosure) { disclosure.open = false; disclosure.querySelector("summary").focus(); }
});
window.addEventListener("hashchange", () => route());

async function boot() {
  notice("");
  showPage(routeFromHash(), false);
  renderResult();
  try {
    await refreshView();
    renderMail(); renderCalendar(); renderMonitor();
    await route({ focus: false });
  } catch (failure) { notice(failure.message, boot); }
}

async function syncInbox() {
  try {
    if (!document.hidden && (state.view?.watching || runningId()) && !state.pending && !state.monitoring) {
      const view = await refreshView();
      const recent = view?.history[0];
      if (state.followLatest && !state.pending && !state.monitoring && recent?.scenario === "import" && recent.id !== state.run?.id) {
        await selectRun(recent.id);
      }
    }
  } catch (failure) { notice(failure.message, reconnect); }
  setTimeout(syncInbox, 800);
}

boot();
setTimeout(syncInbox, 800);
