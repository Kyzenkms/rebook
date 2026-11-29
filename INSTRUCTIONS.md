# Rebook setup and commands

## Install

Use Python 3.11 or newer. If `python` is unavailable, use `py -3.11` on Windows or `python3` on macOS/Linux. Windows installs pinned IANA time-zone data; macOS/Linux use the system time-zone database.

```sh
git clone https://github.com/Kyzenkms/rebook.git
cd rebook
python -m pip install -r requirements.txt
```

An extracted source ZIP works too; run commands from the folder that contains this file. The default workflow costs $0 and needs no credentials.

## Run the proof

```sh
python -m scripts.inbox_proof
python -m scripts.inbox_proof --output .rebook/judge-inbox
python -m scripts.inbox_proof --verify .rebook/judge-inbox
```

The first command uses a temporary workspace and prints the result. The second retains new proof files; use a fresh output path. The last verifies the complete recorded exchange and restart with no access to its database. See the [judge order of operations](docs/JUDGE.md).

## Open the local desk

```sh
python -m rebook serve
```

Open <http://127.0.0.1:8765>. The default database is `.rebook/desk.sqlite3`; `--db PATH` before `serve` selects a separate workspace. `serve --port 8766` uses a different local port.

- **Import .eml:** upload a message under 48 KiB with a plain-text body. Try [the busy-slot sample](examples/busy-slot.eml) to make a threaded offer. Messages asking to move an existing meeting need the configured sender, recipient, and invite or outbox thread.
- **Scheduling chat:** ask “When are we both free on Wednesday afternoon?” Choose an opening and supply a meeting title. For a new booking, try “Book a 30-minute Design review on Wednesday” followed by “Between 2 and 5 pm London time.” Chat remembers a pending request across reloads; **Start new request** clears draft details.
- **Test lab:** change guest availability, try a wrong sender or unclear time, or **Start stop drill** and press **Stop run** at “Tool pending.”
- **Run history:** select a run to inspect its log and exact artifacts. The URL identifies the run on that workspace.

## Watch for mail

Create an empty `incoming` directory, then start the desk on a fresh database:

```sh
python -m rebook --db .rebook/watched.sqlite3 serve --watch incoming
```

Open the desk, then move a complete `.eml` into `incoming` from elsewhere on the same filesystem. An atomic rename prevents reading a partially transferred message. [Manual delivery and option-reply commands](docs/unattended-inbox.md#try-the-two-email-exchange).

For a headless watcher, use `python -m rebook --db .rebook/watched.sqlite3 watch incoming`. Add `--once` to drain currently visible mail and exit. Keep source files in the inbox if you want unfinished deliveries retried after a process exit. A completed or intentionally stopped delivery is not repeated by the watcher. **Stop run** on a watched desk pauses the queue until **Resume inbox**, even after a restart. Use `watch incoming --resume` for a paused headless workspace. Reprocess an intentionally stopped file explicitly with `inbox FILE` or **Import .eml**.

## Customize and challenge the calendar

```sh
python -m rebook --profile examples/design-review.json challenge examples/design-review.eml --proof-dir .rebook/berlin-proof
python -m rebook verify .rebook/berlin-proof/run
python -m rebook --db .rebook/berlin.sqlite3 --profile examples/design-review.json serve --port 8766
```

The independent calendar writer takes 15:15 UTC; a verified 45-minute move to 16:00 UTC is expected. A trusted profile sets `.test` identities, original meeting, thread, working hours, time zones, and focus and busy intervals. `as_of` is the replay clock; set it to `null` and set future calendar dates to use system time. The workspace stores its profile; use a new database to load a different one.

Move requests accept an explicit time or range with a named zone, for example “Wednesday at 3:30 pm London time” or “Wednesday, 15:30–16:30 London time.” If a specific time is busy, a recognized attendee can receive up to three same-day alternatives in the local outbox. Reply `Option 2` to that offer’s Message-ID. An unclear, expired, or now-busy option leaves the meeting unchanged for review. Supported dates and windows are bounded by weekday working hours, at least 30 minutes of notice, and a two-week horizon.

## Verify and test

```sh
python -m rebook verify traces/inbox-proof/chosen
python -m rebook verify PATH_TO_PROOF_ZIP
python -m scripts.verify_all
python -m scripts.verify_all --trap-zip PATH_TO_OFFICIAL_TRAP_PACK_ZIP
```

The proof verifier replays calendar policy and checks stored outputs against the trace and receipt. The last command includes the four [official in-track cases](tests/trap-pack/RESULTS.md). [Developer browser checks](docs/verification.md#browser-checks) use optional tooling, not needed for judging.

## Optional hosted intent check

Set `OPENROUTER_API_KEY` in your shell and run `python -m rebook demo --scenario natural --engine hosted`. The free `baidu/ernie-5.5-flash-preview:free` model can classify one built-in synthetic message; it cannot change the scheduling window or call tools. Failure falls back only when the offline rules independently accept the request. Imported mail, chat, and the watched demo stay offline. See [AGENT.md](AGENT.md) and [SAFETY.md](SAFETY.md).
