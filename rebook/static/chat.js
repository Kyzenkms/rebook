"use strict";

(() => {
  const form = byId("chat-form");
  const input = byId("chat-input");
  const send = byId("chat-send");
  const reset = byId("chat-new");
  const transcript = byId("chat-scroll");
  let session = null;
  let renderingKey = "";
  let sending = false;
  let retry = null;
  let requestVersion = 0;

  function controls(frozen = !state.view || state.pending || Boolean(runningId())) {
    const disabled = frozen || sending || !session;
    input.disabled = !state.view || !session;
    send.disabled = disabled || !input.value.trim();
    send.querySelector("span").textContent = sending ? "Sending…" : "Send";
    reset.disabled = disabled;
    for (const item of all("#chat-examples button, .chat-option")) item.disabled = disabled;
    const context = state.view?.event;
    if (context) {
      const display = context.guest || samplePeople.guest;
      setText("chat-context", `Scheduling with ${display.name} · ${display.label} time by default`);
      setText("chat-hint", state.view.live_clock ? "Messages and calendar changes stay in this sandbox." :
        `Replay date: ${day(state.view.as_of, display.zone)}. Changes stay in this sandbox.`);
    }
  }

  function fill(value) {
    input.value = value;
    controls();
    input.focus();
  }

  function render(value) {
    session = value;
    const rows = value.turns || [];
    const key = JSON.stringify([rows, value.draft]);
    controls();
    if (key === renderingKey) return;
    renderingKey = key;
    byId("chat-empty").hidden = rows.length > 0;
    transcript.hidden = !rows.length;
    reset.hidden = !value.draft;
    const container = byId("chat-log");
    const activeChoice = container.contains(document.activeElement) ? document.activeElement.dataset.chatOption : null;
    const stick = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 45;
    const entries = document.createDocumentFragment();
    for (const [index, turn] of rows.entries()) {
      const human = element("li", null, "chat-turn chat-human");
      human.append(element("span", "You", "sr-only"), element("p", turn.text));
      const assistant = element("li", null, "chat-turn chat-assistant");
      const mark = element("span", null, "chat-avatar");
      mark.setAttribute("aria-hidden", "true");
      mark.append(icon("calendar"));
      const reply = element("div", null, "chat-reply");
      const response = turn.response;
      reply.append(element("span", "Rebook", "sr-only"), element("strong", response?.title || "Checking the calendars…"));
      if (response) {
        reply.append(element("p", response.text));
        if (response.event) {
          const outcome = element("div", null, "chat-booked-time");
          outcome.append(icon("check"), element("time", interval(response.event.start, response.event.end, response.zone)));
          outcome.lastElementChild.dateTime = response.event.start;
          reply.append(outcome);
        }
        if (response.options?.length) {
          const choices = element("ol", null, "chat-options");
          for (const [position, option] of response.options.entries()) {
            const row = element("li");
            const label = interval(option.start, option.end, response.zone);
            if (value.draft && index === rows.length - 1) {
              const pick = button(label, "chat-option", () => sendMessage(`Book option ${position + 1}`));
              pick.dataset.chatOption = String(position + 1);
              pick.setAttribute("aria-label", `Choose option ${position + 1}: ${label}`);
              pick.append(icon("arrow"));
              row.append(pick);
            } else row.append(element("span", label));
            choices.append(row);
          }
          reply.append(choices);
        }
      }
      if (turn.run && response) {
        const link = element("a", "Open run receipt", "text-link chat-receipt");
        link.href = `#run/${turn.run}?receipt=1`;
        reply.append(link);
      }
      assistant.append(mark, reply);
      entries.append(human, assistant);
    }
    container.replaceChildren(entries);
    if (activeChoice) container.querySelector(`[data-chat-option="${activeChoice}"]`)?.focus({ preventScroll: true });
    if (stick || sending) transcript.scrollTop = transcript.scrollHeight;
    const last = rows.at(-1);
    setText("chat-announcement", last?.response ? `${last.response.title}. ${last.response.text}` : last ? "Checking calendars." : "");
    controls();
  }

  async function refresh() {
    const version = ++requestVersion;
    try {
      const value = await request("/api/chat");
      if (version === requestVersion) render(value);
    } catch (failure) {
      if (version === requestVersion) notice(failure.message, refresh);
    }
  }

  async function sendMessage(message) {
    if (sending || state.pending || runningId() || !message.trim()) return;
    notice("");
    const payload = retry?.text === message ? retry : { id: crypto.randomUUID().replaceAll("-", ""), text: message };
    retry = payload;
    sending = state.pending = true;
    const version = ++requestVersion;
    renderActions();
    try {
      const answer = await request("/api/chat", payload);
      retry = null;
      if (input.value === message) input.value = "";
      if (version === requestVersion) render(answer);
      if (answer.run) {
        if (state.page === "desk") history.replaceState(null, "", "#desk");
        state.followLatest = true;
        state.liveId = answer.run;
        renderActions();
        await selectRun(answer.run);
      }
    } catch (failure) {
      if (retry) notice(failure.message, () => sendMessage(message));
      else notice(failure.message, reconnect);
    } finally {
      sending = state.pending = false;
      renderActions();
    }
  }

  form.addEventListener("submit", (event) => { event.preventDefault(); sendMessage(input.value); });
  input.addEventListener("input", () => controls());
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && matchMedia("(pointer: fine)").matches) {
      event.preventDefault();
      if (!send.disabled) form.requestSubmit();
    }
  });
  reset.addEventListener("click", async () => {
    try {
      const version = ++requestVersion;
      const answer = await request("/api/chat/new", {});
      if (version === requestVersion) render(answer);
      fill("");
    } catch (failure) { notice(failure.message, refresh); }
  });
  const examples = [
    ["Find a shared opening", () => "Find a shared opening Wednesday afternoon"],
    ["Book a new meeting", () => "Book a 30-minute design review Wednesday afternoon"],
    ["Move a meeting", () => `Move the ${state.view?.event.title || "Studio check-in"} to Thursday at 3 pm`],
  ];
  byId("chat-examples").append(...examples.map(([label, example]) => button(label, "chat-example", () => fill(example()))));
  window.rebookChat = { controls, refresh };
  refresh();
})();
