"use strict";

const byId = (id) => document.getElementById(id);
const all = (query) => Array.from(document.querySelectorAll(query));
const state = { view: null, run: null, zone: "london", selected: null, pending: false, epoch: 0, stopping: false };
const runURL = (id, suffix = "") => `/api/run/${id}${suffix}`;
const statuses = {
  running: "Running", complete: "Calendar updated", duplicate: "Duplicate", review: "Needs review",
  stopped: "Stopped", proposed: "Times proposed", filed: "Filed for reading", failed: "Run failed", idle: "Idle",
};
const reasons = {
  OPEN: "Available", FOCUS_TIME: "Protected focus time", HOST_BUSY: "Alex is busy", GUEST_BUSY: "Maya is busy",
  ORIGINAL_SLOT: "Already booked here", MIN_NOTICE: "Too little notice", WORKING_HOURS: "Outside working hours",
  OUTSIDE_WINDOW: "Outside requested window", THREAD_SCOPE: "Sender, mailbox, or thread does not match this calendar.",
  MAIL_SIZE: "Choose a nonempty email under 48 KB.", MAIL_ENCODING: "A readable plain-text email is required.",
  MAIL_ENVELOPE: "The message is missing valid, unambiguous headers.", WINDOW_UNCLEAR: "The email needs a clear day, time window, and time zone.",
  WINDOW_CONFLICT: "The request includes conflicting or unsupported timing details.", UNSUPPORTED_REQUEST: "The message asks for an action outside scheduling policy.",
  REPLY_IDENTITY_MISMATCH: "From and Reply-To use different identities. Check the sender before replying.",
  INVITE_INVALID_DATE: "Calendar attachment contains an impossible date.", INVITE_REVERSED_TIME: "The invite ends before it starts.",
  INVITE_ZONE_CONFLICT: "The invite and email name different time zones.", INVITE_TIME_UNREADABLE: "The invite has missing or unreadable times.",
  INVITE_OUTSIDE_SCOPE: "Imported calendar invitations need a human to accept.", INVITE_NEEDS_REVIEW: "The attached invite needs a correction.",
  NO_SHARED_SLOT: "No opening meets the stated window and calendar policy.", INTENT_UNCLEAR: "The request is not a clear request to move this meeting.",
  HOSTED_UNAVAILABLE: "The hosted classifier did not return a usable verdict. Retry the sample with offline rules.",
  TOOL_TIMEOUT: "A tool did not answer within its time budget.", TOOL_UNAVAILABLE: "The calendar tool did not return a usable response.", EVENT_CHANGED: "Another writer changed the original invite. Review the new version.",
  MESSAGE_ID_CONFLICT: "A previously handled message ID arrived with different content.", UNSTABLE_CALENDAR: "Availability kept changing. Try again later.",
  DURATION_UNSUPPORTED: "Rebook needs a single meeting duration between 15 and 120 minutes.", WINDOW_TOO_WIDE: "The requested window has too many candidates.",
  DURATION_CHANGE: "This request also changes the meeting duration. Confirm that change manually.",
  CLOCK_CHANGE: "The local time is missing or ambiguous at a clock change.", INTERNAL_FAILURE: "The sandbox could not complete the operation.",
  INTERRUPTED: "The previous process stopped before the run finalized.",
};

function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (className) item.className = className;
  return item;
}

async function request(url, data) {
  const options = data === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": data instanceof File ? "message/rfc822" : "application/json", "X-Rebook-Desk": "1" },
    body: data instanceof File ? data : JSON.stringify(data),
  };
  const response = await fetch(url, options);
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error || "The desk could not complete that action.");
  return answer;
}

function error(message) {
  const target = byId("action-error");
  target.textContent = message;
  target.hidden = !message;
}

function zone() {
  return state.zone === "london" ? state.view?.guest_zone || "Europe/London" : state.view?.host_zone || "America/New_York";
}

function time(value, timeZone = zone()) {
  return new Intl.DateTimeFormat("en-GB", { timeZone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(value));
}

function day(value, timeZone = zone()) {
  return new Intl.DateTimeFormat("en-GB", { timeZone, weekday: "short", day: "2-digit", month: "short" }).format(new Date(value));
}

function interval(start, end, timeZone = zone()) {
  return `${day(start, timeZone)} · ${time(start, timeZone)}–${time(end, timeZone)}`;
}

const lastEvent = (kind) => state.run?.events.findLast((event) => event.kind === kind)?.data;
const active = () => state.run?.state === "running";
const outsideDesk = () => state.run && state.run.lane !== "desk";

function renderActions() {
  const frozen = state.pending || active() || state.view?.history.some((row) => row.state === "running");
  for (const control of all("#run-sample, #run-collision, #import-file, #busy-form button, [data-scenario]")) control.disabled = !!frozen;
  byId("stop").disabled = !active() || state.stopping;
  byId("stop").lastChild.textContent = state.stopping ? " Stopping…" : " Stop run";
}

function renderMail() {
  const scenario = state.run?.scenario;
  const imported = scenario === "import";
  byId("mail-type").textContent = imported ? "Imported .eml" : outsideDesk() ? "Isolated fixture" : "Sample thread";
  byId("mail-initials").textContent = imported ? "EM" : (scenario === "sender" ? "?" : "MP");
  byId("mail-from").textContent = imported ? "Imported message" : (scenario === "sender" ? "Unrecognized sender" : "Maya Patel");
  byId("mail-subject").textContent = imported ? "Private sandbox intake" : "Re: Studio check-in";
  byId("mail-body").textContent = imported ? `Input fingerprint: ${state.run.input_sha.slice(0, 16)}…` :
    scenario === "ambiguous" ? "Could we move our Studio check-in sometime after lunch?" :
      (scenario === "natural" ? state.view?.natural_body : state.view?.body) || "";
}

function renderCalendar() {
  const board = state.run || state.view;
  if (!board) return;
  const evt = board.event;
  byId("meeting-title").textContent = evt.title;
  byId("meeting-hint").textContent = `${(Date.parse(evt.end) - Date.parse(evt.start)) / 60000}-minute meeting · version ${evt.version}`;
  byId("meeting-time").textContent = interval(evt.start, evt.end);
  const committed = state.run?.state === "complete";
  const chosen = active() ? lastEvent("CHOSEN")?.slot : null;
  const stale = lastEvent("COLLISION");
  byId("stale-key").hidden = !stale;
  const proposal = state.run?.state === "proposed";
  const choices = proposal ? state.run.output.options : chosen ? [chosen] : [];
  const dates = new Set(["2026-12-01", "2026-12-02", evt.start.slice(0, 10), ...choices.map((s) => s.start.slice(0, 10))]);
  const pivot = (choices[0]?.start || evt.start);
  const hour = Number(pivot.slice(11, 13));
  const startHour = Math.min(21, hour < 14 || hour >= 17 ? hour : 14);
  const render = document.createDocumentFragment();
  const dayBounds = (ymd) => Date.parse(`${ymd}T${String(startHour).padStart(2, "0")}:00:00Z`);
  const overlaps = (entry, start, end) => entry && Date.parse(entry.start) < end && start < Date.parse(entry.end);
  const axis = element("div", null, "time-axis");
  const hours = element("div", null, "hours");
  for (let h = 0; h <= 3; h++) hours.append(element("span", time(dayBounds("2026-12-01") + h * 3600000)));
  axis.append(element("span", state.zone === "london" ? "London" : "New York"), hours);
  render.append(axis);
  for (const ymd of Array.from(dates).sort()) {
    const anchor = dayBounds(ymd);
    render.append(element("span", day(new Date(anchor)), "cal-day"));
    for (const [who, label] of [["host", "Alex"], ["guest", proposal ? "Maya (demo)" : "Maya"]]) {
      const row = element("div", null, "cal-row");
      const strip = element("div", null, "quarter-grid");
      const labels = [];
      for (let offset = 0; offset < 12; offset++) {
        const first = anchor + offset * 900000;
        const end = first + 900000;
        let fill = board.busy.find((entry) => entry.who === who && overlaps(entry, first, end))?.kind || "open";
        if (overlaps(evt, first, end)) fill = "meeting";
        if (choices.some((entry) => overlaps(entry, first, end)) && fill === "open") fill = "proposed";
        if (stale?.calendar === who && overlaps(stale, first, end)) fill = "stale";
        if (committed && overlaps(evt, first, end)) fill = "meeting";
        const labelText = `${time(first)}: ${fill === "meeting" ? "current meeting" : fill === "stale" ? "slot taken" : fill}`;
        const cell = element("span", null, `quarter ${fill}`);
        cell.title = labelText;
        labels.push(labelText);
        strip.append(cell);
      }
      strip.setAttribute("role", "img");
      strip.setAttribute("aria-label", `${label} — ${labels.join("; ")}`);
      row.append(element("span", label, "who"), strip);
      render.append(row);
    }
  }
  byId("calendar-board").replaceChildren(render);
  const scan = lastEvent("SCAN");
  byId("decisions").hidden = !scan;
  if (scan) {
    const open = scan.candidates.filter((slot) => slot.reason === "OPEN").length;
    byId("decision-label").textContent = `Inspect ${scan.candidates.length} checked slots · ${open} open`;
    byId("candidate-list").replaceChildren(...scan.candidates.map((slot) => {
      const row = element("div", null, "candidate");
      row.dataset.reason = slot.reason;
      row.append(element("span", `${day(slot.start).split(" ")[0]} ${time(slot.start)}`, "mono"),
        element("strong", reasons[slot.reason] || slot.reason));
      return row;
    }));
  }
}

function eventWords({ kind, data }) {
  const slotTime = (slot) => `${day(slot.start).split(" ")[0]} ${time(slot.start)}`;
  switch (kind) {
    case "RECEIVED": return ["Request received", `${data.bytes} bytes · ${data.engine === "rules" ? "offline rules" : "hosted intent"}`];
    case "MAIL_PARSED": return ["Read plain text", data.hidden_html_indicator ? "Hidden HTML ignored" : "Untrusted attachments kept out of the planner"];
    case "AUTHORITY": return ["Thread verified", "Existing organizer, attendee, and thread"];
    case "INTENT": return ["Hosted intent checked", `${data.accepted ? "Move request" : "Needs review"} · ${data.tokens} tokens`];
    case "REQUEST": return ["Window understood", `${data.windows.length} day${data.windows.length === 1 ? "" : "s"} · ${data.windows[0].zone.replaceAll("_", " ")}`];
    case "CALENDARS": return ["Read calendar availability", `${data.busy.length} busy or focus blocks`];
    case "SCAN": return ["Checked candidate slots", `${data.candidates.length} checked · ${data.candidates.filter((slot) => slot.reason === "OPEN").length} open`];
    case "CHOSEN": return ["Selected an opening", `${slotTime(data.slot)} · attempt ${data.attempt}`];
    case "COLLISION": return ["Slot taken mid-run", `${slotTime(data)} just became busy`];
    case "WRITE_REJECTED": return ["Stale write blocked", reasons[data.reason] || data.reason];
    case "COMMIT_CHECK": return ["Write gate passed", "Slot was still open inside the transaction"];
    case "REPLAN": return ["Rechecking both calendars", "The stale slot will not be used"];
    case "COMMITTED": return ["Calendar and reply verified", `Invite v${data.after.version} · one sandbox delivery`];
    case "TOOL_WAIT": return ["Tool pending", data.tool === "hosted_intent" ? "Hosted intent request" : "Delayed calendar read · stop drill"];
    case "TOOL_DONE": return ["Tool finished", "Read-only calendar response received"];
    case "TOOL_ERROR": return ["Tool unavailable", data.status ? `Provider returned HTTP ${data.status}` : "No usable response"];
    case "STOPPED": return ["Run stopped", `${data.stop_ms} ms · ${data.pending_tool_canceled ? "pending tool canceled" : "no write"}`];
    case "FILED": return ["Filed in Reading", "No reply or calendar write"];
    case "PROPOSED": return ["Times proposed", `${data.options.length} options · no booking made`];
    case "DUPLICATE": return ["Duplicate delivery", "No second calendar change or reply"];
    case "INVITE_CHECK": return ["Checked invite attachment", `${data.issues.length} issue${data.issues.length === 1 ? "" : "s"} found`];
    case "LAB_INPUT": return ["Applied lab input", `Maya is busy until ${data.guest_busy_until_utc} UTC`];
    default: return [kind === "REVIEW" ? "Needs human review" : "Run ended", reasons[data.reason] || "No change applied"];
  }
}

function renderMonitor(follow) {
  const run = state.run;
  const badge = byId("run-state");
  const status = run?.state || "idle";
  badge.dataset.state = status;
  if (badge.textContent !== statuses[status]) badge.textContent = statuses[status];
  byId("run-tag").textContent = run ? `Run ${run.id.slice(0, 10)}` : "Awaiting input";
  const intent = lastEvent("INTENT");
  byId("run-cost").textContent = intent ? `${intent.tokens} tokens · $0` : "$0 external spend";
  const timeline = byId("timeline");
  byId("rail-empty").hidden = !!run;
  const tail = follow || timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight < 25;
  const priorScroll = timeline.scrollTop;
  timeline.replaceChildren(...(run?.events || []).map((event) => {
    const [name, detail] = eventWords(event);
    const row = element("li");
    row.dataset.kind = event.kind;
    const copy = element("div");
    copy.append(element("strong", name), element("small", detail));
    row.append(element("span", String(event.seq).padStart(2, "0"), "seq"), copy);
    return row;
  }));
  timeline.scrollTop = tail && follow ? timeline.scrollHeight : priorScroll;
}

function comparison(before, after) {
  const columns = element("div", null, "comparison");
  function box(label, value) {
    const part = element("div");
    part.append(element("span", label), element("b", interval(value.start, value.end)));
    return part;
  }
  columns.append(box("Before", before), element("span", "→"), box("After", after));
  return columns;
}

function renderResult() {
  const run = state.run;
  const out = run?.output;
  const result = byId("result-content");
  const wasOpen = result.querySelector("details")?.open;
  result.replaceChildren();
  byId("result-state").textContent = run ? statuses[run.state] : "No run yet";
  byId("artifacts").hidden = !out;
  if (!out) {
    const current = run?.events.at(-1);
    result.append(element("p", current ? eventWords(current)[0] + ". Waiting on final verification." : "Process a request to see what changed and why."));
    return;
  }
  for (const name of ["trace", "receipt", "reply", "invite"]) {
    const link = byId(`${name}-link`);
    link.hidden = (name === "reply" || name === "invite") && run.state !== "complete";
    link.href = runURL(run.id, `/${name}`);
  }
  if (run.state === "complete") {
    result.append(comparison(out.before, out.after));
    const status = element("p");
    status.append(element("strong", "Invite and sandbox reply verified. "), `Version ${out.before.version} → ${out.after.version}; ` +
      (lastEvent("COLLISION") ? "recovered from a stale slot." : "same participants and duration."));
    const reply = element("details", null, "reply-view");
    reply.open = !!wasOpen;
    reply.append(element("summary", "Read the sandbox reply"), element("p", out.reply_preview, "reply-body"));
    result.append(status, reply);
  } else if (run.state === "stopped") {
    result.append(element("strong", `Stopped in ${out.stop_ms} ms.`),
      element("p", `${out.pending_tool_canceled ? "Pending tool canceled. " : ""}Calendar version ${out.after.version}; outbox ${out.after.outbox_count}. No changes committed.`));
  } else if (run.state === "proposed") {
    result.append(element("p", "Suggested openings based on Alex’s calendar and the sender’s stated window. No invite or reply was sent."));
    const options = element("ol", null, "options");
    for (const slot of out.options) options.append(element("li", interval(slot.start, slot.end)));
    result.append(options);
  } else if (run.state === "filed") {
    const link = element("a", "Open Reading folder", "text-link");
    link.href = "#history";
    link.addEventListener("click", () => { byId("reading-folder").closest("details").open = true; });
    result.append(element("p", "Filed as list mail. Calendar and outbox unchanged."), link);
  } else if (run.state === "duplicate") {
    const link = element("button", `Open original run ${out.prior_run.slice(0, 10)}`, "link-button");
    link.type = "button";
    link.addEventListener("click", () => inspect(out.prior_run));
    result.append(element("p", "Already handled. No second reply, invite, or calendar update."), link);
  } else {
    result.append(element("p", reasons[run.reason] || "No calendar changes."));
    const issues = lastEvent("INVITE_CHECK")?.issues || [];
    if (issues.length) {
      const list = element("ul");
      for (const issue of issues) list.append(element("li", reasons[issue] || issue));
      result.append(list, element("p", "Ask the sender to confirm both times and the time zone before accepting."));
    }
  }
}

function renderHistory() {
  if (!state.view) return;
  const history = byId("run-history");
  const current = state.selected;
  history.replaceChildren(...(state.view.history.length ? state.view.history.map((row) => {
    const li = element("li");
    const button = element("button");
    button.type = "button";
    button.disabled = active() && row.id !== current;
    if (row.id === current) button.setAttribute("aria-current", "true");
    button.append(element("strong", state.view.scenarios[row.scenario]), element("span", statuses[row.state]),
      element("span", row.id.slice(0, 10)));
    button.addEventListener("click", () => inspect(row.id));
    li.append(button);
    return li;
  }) : [element("li", "No runs in this workspace yet.")]));
  byId("reading-count").textContent = state.view.reading.length;
  const reader = byId("reading-folder");
  reader.replaceChildren(...(state.view.reading.length ? state.view.reading.map((entry) => {
    const article = element("article");
    article.append(element("strong", entry.subject), element("p", entry.body));
    return article;
  }) : [element("p", "List mail filed here never books or reschedules anything.")]));
}

async function refreshView() {
  state.view = await request("/api/view");
  byId("engine").querySelector('[value="hosted"]').disabled = !state.view.hosted_available;
  renderHistory();
  renderActions();
}

function jump(id) {
  const node = byId(id);
  const visible = node.getBoundingClientRect();
  if (visible.top < 0 || visible.top > innerHeight * 0.75) node.scrollIntoView({ block: "start" });
}

async function selectRun(id, follow) {
  const epoch = ++state.epoch;
  state.selected = id;
  byId("verification").hidden = true;
  let seq = -1;
  while (epoch === state.epoch) {
    const run = await request(runURL(id));
    if (epoch !== state.epoch) return;
    if (run.events.length !== seq) {
      state.run = run;
      seq = run.events.length;
      if (!active()) state.stopping = false;
      renderMail();
      renderCalendar();
      renderMonitor(follow);
      renderResult();
      renderActions();
    }
    if (!active()) {
      await refreshView();
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 190));
  }
}

async function inspect(id) {
  if (active()) return;
  error("");
  jump("desk");
  try { await selectRun(id, false); }
  catch (failure) { error(failure.message); }
}

async function launch(scenario, { busy, file } = {}) {
  if (active() || state.pending) return;
  error("");
  state.pending = true;
  renderActions();
  try {
    const data = file ? await request("/api/inbox", file) : await request("/api/run", {
      scenario, engine: byId("engine").value, ...(busy ? { busy_until: busy } : {}),
    });
    if (scenario === "stop") jump("activity-title");
    else jump("desk");
    await selectRun(data.id, true);
  } catch (failure) {
    error(failure.message || "Could not reach the local desk. Reload to resume the monitor.");
  } finally {
    state.pending = false;
    renderActions();
  }
}

byId("run-sample").addEventListener("click", () => launch("desk"));
byId("run-collision").addEventListener("click", () => launch("collision"));
for (const button of all("[data-scenario]")) button.addEventListener("click", () => launch(button.dataset.scenario));
byId("busy-form").addEventListener("submit", (event) => { event.preventDefault(); launch("desk", { busy: byId("busy-until").value }); });
byId("import-file").addEventListener("change", (event) => {
  const [file] = event.target.files;
  if (file) launch("import", { file });
  event.target.value = "";
});
byId("engine").addEventListener("change", (event) => { byId("engine-caption").textContent = event.target.value === "hosted" ? "hosted AI" : "offline rules"; });
byId("stop").addEventListener("click", async () => {
  if (!active()) return;
  const id = state.run.id;
  state.stopping = true;
  renderActions();
  try { await request(runURL(id, "/stop"), {}); }
  catch (failure) { state.stopping = false; renderActions(); error(failure.message); }
});
byId("verify").addEventListener("click", async () => {
  const id = state.run?.id;
  const target = byId("verification");
  target.hidden = false;
  target.textContent = "Replaying the receipt…";
  target.dataset.error = "false";
  try {
    const result = await request(runURL(id, "/verify"));
    if (id !== state.run?.id) return;
    target.dataset.error = String(!result.valid);
    target.textContent = result.valid ? `Verified: ${result.checks.join(" · ")}. Tail ${result.tail.slice(0, 12)}…` : "Receipt verification failed.";
  } catch (failure) { target.dataset.error = "true"; target.textContent = failure.message; }
});
for (const button of all("[data-zone]")) button.addEventListener("click", () => {
  state.zone = button.dataset.zone;
  for (const item of all("[data-zone]")) item.setAttribute("aria-pressed", String(item === button));
  renderCalendar();
  renderMonitor(false);
  renderResult();
});
function navState() {
  const anchor = location.hash || "#desk";
  for (const link of all(".topbar nav a")) {
    if (link.getAttribute("href") === anchor) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  }
}
window.addEventListener("hashchange", navState);
navState();
refreshView().then(async () => {
  renderMail();
  renderCalendar();
  const latest = state.view.history[0];
  if (latest && !state.selected) await selectRun(latest.id, latest.state === "running");
}).catch(() => error("Could not connect to the local Rebook desk. Start the server and reload."));
