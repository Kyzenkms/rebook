# Rebook

**Schedule from chat or email on one calendar.** Rebook checks both participants’ availability, blocks stale writes, and produces an invite and receipt you can verify independently. Built for [Agentware 2026](https://agentwarehack.com/brief/) · **Inbox & Calendar**.

[Watch the 109-second demo](demo/rebook-chat-demo.mp4) · [Email run](traces/chat-demo-collision/trace.jsonl) · [Chat booking](traces/chat-demo-booking/receipt.json) · [Official Trap Pack](tests/trap-pack/RESULTS.md) · [Workload results](tests/workload-results.json)

**Instructions:** the complete setup and run guide is [INSTRUCTIONS.md](INSTRUCTIONS.md).

## Judge Challenge

Python 3.11+. Windows uses one pinned IANA time-zone package. Linux and macOS use system data. The default run costs **$0** and needs no API key.

```sh
python -m pip install -r requirements.txt
python -m rebook challenge --proof-dir .rebook/judge-proof
python -m rebook verify .rebook/judge-proof/run
```

The command starts with a fresh database. A separate process reads the actual first candidate and reserves it. Rebook must replan, write one reply, and ignore a second delivery of the same email. The command also edits a copy of the exported invite and checks that verification fails. See the two PIDs and both receipts in the proof directory.

**Bring a different meeting.** The [Toronto–Berlin example](examples/design-review.json) is a 45-minute review with different hours, focus time, and participants. Try the example, or change its calendar and email. In the recorded [custom challenge](traces/independent-challenge/challenge.json), the second process took 15:15 UTC and Rebook committed 16:00 UTC. If no valid slot remains, the challenge expects no reply and no calendar write.

```sh
python -m rebook --profile examples/design-review.json challenge examples/design-review.eml
```

## Watch an unattended run

Run `python -m rebook serve` and open **http://127.0.0.1:8765**. Choose **Run collision demo**. Tuesday at 15:00 London gets taken; 15:30 is committed. Select a calendar block to see exactly what it means or switch between London and New York. The receipt contains the invite, threaded reply, original UID, rejected slot, and committed replacement. **Download proof ZIP** to verify it in the desk or with `python -m rebook verify PATH_TO_ZIP`. The verifier needs no live database.

- **Test lab:** block Maya until 17:00 Tuesday and watch the same request move to Wednesday. Try an ambiguous request or wrong sender and see the review reason.
- **Stop drill:** wait for the calendar tool to be pending and press **Stop run** in the top bar. The filmed run recorded **5 ms** on the supervisor's stop metric; the child exited, and the terminal receipt verified no calendar or outbox changes.
- **Run history:** filter by outcome and open a receipt. The URL identifies the selected run, so it can be reopened in the same workspace.
- **Watch a real file arrival:** create an `incoming` folder and start `python -m rebook serve --watch incoming`. Generate an email elsewhere with `python -m rebook sample-email -o fresh.eml`, then move it into `incoming` on the same filesystem. The desk follows the newly created run without a click. Stop pauses the watched queue until **Resume inbox**, even if the desk is restarted. For headless use: `python -m rebook watch incoming`.

[Reproduce the unattended inbox run](docs/unattended-inbox.md): a fresh request, the same file delivered twice, and an original Trap Pack email, with the verified calendar update and review receipts.

## Try your own chat and email

In **Scheduling chat**, enter a request in plain English. For example:

- “Book a 30-minute Design review on Wednesday.” When Rebook asks for a time, answer “Between 2 and 5 pm London time.” The meeting appears on the calendar and its invitation lands in the local outbox.
- “Actually, move it to Thursday at 3 pm.” Chat remembers the last meeting it booked or moved and keeps the meeting’s duration and invitation UID.
- “When are we both free on Wednesday afternoon?” Choose an offered slot and give it a meeting title. Rebook rechecks availability before booking; a lookup alone writes nothing.

The attendee’s time zone is the default, shown above the composer. The sample desk resolves “tomorrow” and weekdays against its displayed replay date. Use a named zone or an explicit date if needed. **Start new request** clears pending details without deleting meetings. Chat is processed offline; conversation and bookings survive reloads in the same workspace.

**Test whether both inputs use the same calendar:** On a fresh sample desk, book the Design review above at Wednesday 15:00. Click **Download editable .eml**. In a text editor, preserve its headers and replace the message body with “Please move our Studio check-in to Wednesday from 15:00 to 15:30 London time.” Upload it via **Import .eml**. Rebook reports no opening and writes no reply because the chat booking already occupies that slot. Compare the [booking receipt](traces/chat-demo-booking/receipt.json) and [edited-email receipt](traces/chat-demo-email-conflict/receipt.json). You can also import a reply to a chat-created invite to move that meeting.

For a fresh custom desk:

```sh
python -m rebook --db .rebook/studio.sqlite3 --profile examples/design-review.json serve --port 8766
```

Import the matching `.eml`. The trusted profile controls `.test` identities, thread, original event, work hours, focus blocks, and time zones. Set `as_of` to `null` to use the system clock. A profile initializes an empty database and persists across restarts; use a new database to load a different one. A `.eml` cannot change the profile.

## Optional hosted intent check

Set `OPENROUTER_API_KEY` in your shell (see `.env.example`), then select **Hosted AI** in the desk or run:

```sh
python -m rebook demo --scenario natural --engine hosted
```

That sample asks “Would it work to move our…?” The model can classify its intent; the offline email grammar asks for a clearer request. The free `baidu/ernie-5.5-flash-preview:free` model gets one bounded call. If the provider is unavailable, an explicit request that independently passes offline rules still completes; other requests go to review. The recording used a [successful hosted verdict](traces/chat-demo-collision/trace.jsonl). A separate [rate-limit run](traces/judge-demo-collision/trace.jsonl) shows a real HTTP 429 and offline recovery. Imported email and chat stay offline.

## Evidence and limits

- **31/31 hand-labeled synthetic requests:** 14 correct updates, 17 appropriate reviews, zero wrong writes. In the [recorded Windows run](tests/workload-results.json), median **60.9 ms**, p95 **101.3 ms** from intake to terminal state; excludes setup and deliberate demo pacing. This is a machine workload, not a human time-saving claim. [Organizer timing sheet](docs/organizer-study.md).
- Run `python -m unittest discover -s tests -v` for the 27 regressions; `python -m tests.workload` for the workload; or `python -m rebook verify traces/chat-demo-booking` to check the recorded booking. Fresh Windows setup, keyless startup, custom challenge, and receipt verification took **15.1 seconds** in one measured run. See [browser verification](docs/verification.md#browser-checks) to rerun the desk checks.
- [AGENT.md](AGENT.md) explains the workflow and write tools; [SAFETY.md](SAFETY.md) explains permissions and exactly where Stop takes effect.
- **Boundary:** each workspace uses its configured organizer and attendee across one persistent SQLite calendar and local outbox. No Gmail/Exchange transport; imported `.eml` headers are not provider-authenticated. Rebook respects weekday work hours, 30-minute minimum notice, and a two-week scheduling window. Chat asks for clarification on unclear requests. An incoming email for a new meeting can get options; explicit chat bookings add a meeting.
