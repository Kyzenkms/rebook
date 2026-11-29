# Agent: Rebook

**Track:** Inbox & Calendar. **Job:** handle a meeting-change thread from inbox arrival to verified calendar update. A test sender may pick an offered time; the operator does not approve each run.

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
3. **Extract a window.** Email moves require a specific time or range, a named zone, and a matching meeting. Chat can find shared options, create a meeting, or move a meeting; it keeps a draft if a detail is missing. Newsletter and broken-invite handling go through ordinary intake. Automated replies do not start another scheduling exchange.
4. **Plan.** Try the earliest candidate in 15-minute steps within the requested window, both participants’ weekday hours, and at least 30 minutes after the clock. The original duration and participants stay fixed. Protected focus time is a hard exclusion. For a new sender, use their stated window and the organizer's calendar; do not claim access to the sender's calendar.
5. **Offer or write.** A busy exact-time request can get up to three same-day alternatives in one threaded sandbox reply. This records the target event, version, recipient and options without moving the meeting. A numbered reply to that offer must match the attendee and version, and only its chosen slot is eligible. Within a SQLite transaction, recheck that slot against both calendars, including chat bookings. For a range, replan up to three times if the chosen slot changes. A successful move writes the calendar, reply, invite, dedupe record and terminal receipt together. Read-back failure rolls back the write.
6. **Prove.** Replay structured policy decisions and check the artifact digests from a directory or ZIP. No live database or model call is needed. The mixed-inbox verifier connects a choice’s recorded offer hash to the actual exported offer, and checks that the interrupted and recovered runs share an input digest. The challenge confirms a distinct writer PID and detects an edited invite.

**Model:** the default is keyless rules. Opt-in `baidu/ernie-5.5-flash-preview:free` through OpenRouter checks intent in built-in synthetic scenarios. It can return `RESCHEDULE` or `REVIEW`; it cannot set a tool, recipient, or calendar window. One bounded call. On an outage, only messages independently accepted by the offline parser continue. A valid model refusal remains a review. No local model.

**Watch mode:** an atomic `.eml` arrival is the trigger. Keep source files in the inbox. At exclusive startup, interrupted attempts receive terminal audit records; the watcher retries their files. Finished deliveries are remembered, including intentional stops. Use explicit import to retry a stopped file. Stop pauses automatic intake until resumed, with the pause stored in SQLite. [Recorded behavior](docs/unattended-inbox.md).
