# Agent: Rebook

**Track:** Inbox & Calendar. **Job:** handle a meeting-move request from arrival to verified update without a human in the happy path.

| Layer | Owns |
| --- | --- |
| `domain.py` | MIME decoding, exact scheduling windows, local-time conversion with DST checks, candidate policy. |
| `chat.py` | Offline scheduling language, clarifications, conversational references, and selecting offered slots. |
| `profile.py` | Operator-supplied calendar, participants, working hours, and focus blocks; stored separately from email. |
| `agent.py` | State machine and tool orchestration, bounded replanning, stop/commit arbitration. |
| `store.py` | Persistent calendars, journal, idempotency keys, local Reading folder, and outbox. |
| `receipts.py` | Portable `.ics` and `.eml`, SHA-256 journal, independent decision replay and artifact verification. |
| `web.py` / `static/` | Local operator desk, scenario controls, live status, and receipt export. |
| `hosted.py` / `worker.py` | Optional hosted intent classification; independent sandbox calendar writer and delayed read for the challenge and stop drill. |

## Decision loop

1. **Receive.** CLI, browser import, or watched directory supplies an email; the local desk can also submit a chat turn. Email intake uses bounded plain text. Do not render HTML, open links, or pass attachments to a model. Record the input digest and structured decisions in the trace.
2. **Establish scope.** Email moves require a known invite thread or a reply to a message from this outbox, with the right organizer and attendee. A conflicting Reply-To goes to review. Chat uses the workspace’s configured participants. A repeated input ID and digest returns the prior result without another write; reusing an ID for changed content is rejected.
3. **Extract a window.** Email moves require an unambiguous range and a matching meeting. Chat understands common dates, times, lengths, and zones, and keeps a draft if it needs a follow-up. Chat can find shared options, create a meeting, or move a meeting. Incomplete chat requests make no calendar writes. Newsletter and broken-invite handling still go through email intake.
4. **Plan.** Try the earliest candidate in 15-minute steps within the requested window, both participants’ weekday hours, and at least 30 minutes after the clock. The original duration and participants stay fixed. Protected focus time is a hard exclusion. For a new sender, use their stated window and the organizer's calendar; do not claim access to the sender's calendar.
5. **Compare and write.** Within a SQLite transaction, check the event version and chosen slot against current availability, including earlier chat bookings. On a changed slot, recompute, with at most three attempts. Create or move the meeting and verify its invite and outbox message before committing together with the terminal receipt. Read-back failure rolls back all of them. Availability lookups return options without writing either artifact.
6. **Prove.** Replay recorded policy on observed calendars, including the transactional availability check, and verify the MIME attachment and digests from a directory or ZIP. The verifier does not read the desk database or repeat model inference. The challenge confirms a distinct writer PID, edits a copy of the invite to check rejection, and replays the same message to check that no second reply appears.

**Model:** the default is keyless rules. Opt-in `baidu/ernie-5.5-flash-preview:free` through OpenRouter checks intent in built-in synthetic scenarios. It can return `RESCHEDULE` or `REVIEW`; it cannot set a tool, recipient, or calendar window. One bounded call. On an outage, only messages independently accepted by the offline parser continue. A valid model refusal remains a review. No local model.

**Watch mode:** a file drop is the trigger. Use an atomic rename from the same filesystem so the agent never reads a partially transferred file. The source file stays in the inbox. Watched deliveries are remembered, including stops; use explicit import to retry a previously stopped file. Stop pauses automatic intake until resumed, with the pause stored in SQLite.
