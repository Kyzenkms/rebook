# Agent: Rebook

**Track:** Inbox & Calendar. **Job:** handle a meeting-move request from arrival to verified update without a human in the happy path.

| Layer | Owns |
| --- | --- |
| `domain.py` | MIME decoding, exact scheduling windows, local-time conversion with DST checks, candidate policy. |
| `agent.py` | State machine and tool orchestration, bounded replanning, stop/commit arbitration. |
| `store.py` | Persistent calendars, journal, idempotency keys, local Reading folder, and outbox. |
| `receipts.py` | Portable `.ics` and `.eml`, SHA-256 journal, independent decision replay and artifact verification. |
| `web.py` / `static/` | Local operator desk, scenario controls, live status, and receipt export. |
| `hosted.py` / `worker.py` | Optional bounded hosted intent classification and the stoppable read-only calendar tool. |

## Decision loop

1. **Receive.** CLI, browser import, or watched directory supplies the file. Parse bounded plain text. Do not render HTML, open links, or pass attachments to a model. Retain the input digest and structured decisions instead of copying the original email into the trace.
2. **Establish scope.** Each auto-move is for the one existing synthetic thread, organizer, and attendee in the workspace. Reject a conflicting Reply-To. A repeated message ID and digest returns the prior receipt without writing again. A changed message with the same ID goes to review.
3. **Extract a window.** Accept an explicit named day or alternatives, time range, and time zone. The deterministic default also requires clear reschedule phrasing. New requests with a quantified duration and explicit availability receive local proposals; a subscriber digest gets filed as reading. A broken invite produces exact review findings.
4. **Plan.** Offer the earliest candidate on a 15-minute grid within both participants’ weekday hours, at least 30 minutes after the replay clock. The original duration and participants stay fixed. Protected focus time is a hard exclusion. In proposals for new senders, use only their stated window plus the organizer's availability; do not claim access to the sender's calendar.
5. **Compare and write.** Within a SQLite transaction, check the original event version and the chosen slot against the latest availability. On a changed slot, recompute, with at most three attempts. Otherwise advance the event sequence, store the new invite and threaded reply in the local outbox, verify both, and commit together with the terminal receipt. Read-back failure rolls back all of them.
6. **Prove.** Replay the recorded policy on the observed calendars, including the transactional availability check, and verify the MIME attachment and digests independently of the agent run. The proof does not rerun model inference.

**Model:** no model for the default offline workflow. Opt-in `baidu/ernie-5.5-flash-preview:free` through OpenRouter checks intent in synthetic scenarios. It may return only `RESCHEDULE` or `REVIEW`; it cannot propose tool calls, destinations, or dates. One call per run, bounded response and elapsed time. Unavailable or invalid output becomes a review. No local model.

**Watch mode:** a file drop is the trigger. Use an atomic rename from the same filesystem so the agent never reads a partially transferred file. The source file stays in the inbox. Journals distinguish completed, duplicate, proposed, filed, review, stopped, and failed outcomes.
