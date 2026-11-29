# Rebook — Instructions

Schedule from chat or email on one calendar. Rebook checks both
participants' availability, blocks stale writes, and produces an
invite and a receipt you can verify independently. This file is the
complete setup and run guide. The default run costs **$0** and needs
no API key.

## 1. Requirements

- Python 3.11 or newer
- Windows uses one pinned IANA time-zone package (in
  `requirements.txt`); Linux and macOS use system time-zone data

## 2. Install

```sh
git clone https://github.com/Kyzenkms/rebook.git
cd rebook
python -m pip install -r requirements.txt
```

## 3. The judge challenge ($0, no key)

```sh
python -m rebook challenge --proof-dir .rebook/judge-proof
python -m rebook verify .rebook/judge-proof/run
```

The challenge starts from a fresh database. A separate process reads
the actual first candidate slot and reserves it; Rebook must replan,
write one reply, and ignore a second delivery of the same email. It
then edits a copy of the exported invite and checks that
verification **fails**. The proof directory holds both processes'
receipts. Expected last line:

```
Receipt verified: trace, policy replay, and persisted outcome.
```

Bring a different meeting — the Toronto–Berlin example has different
hours, focus time, and participants:

```sh
python -m rebook --profile examples/design-review.json challenge examples/design-review.eml
```

If no valid slot remains, the correct outcome is no reply and no
calendar write.

## 4. Verify any recorded run

```sh
python -m rebook verify traces/chat-demo-booking
```

Works on any run directory or proof ZIP. The verifier needs no live
database — it replays the trace and policy and compares them with
the persisted outcome.

## 5. The desk (GUI)

```sh
python -m rebook serve          # http://127.0.0.1:8765
```

- **Run collision demo** — Tuesday 15:00 London is taken by another
  process; Rebook commits 15:30 instead. Click a calendar block to
  see what it means; switch between London and New York.
- **Test lab** — block Maya until 17:00 Tuesday and watch the same
  request move to Wednesday. Try an ambiguous request or a wrong
  sender and see the review reason.
- **Stop drill** — wait for the calendar tool to be pending and
  press **Stop run** in the top bar. The run dies with no calendar
  or outbox changes, and the terminal receipt verifies that.
- **Run history** — filter by outcome, open any receipt, and use
  **Download proof ZIP** to verify it (§4).

## 6. Book from chat

In **Scheduling chat**, type plain English:

- "Book a 30-minute Design review on Wednesday." When Rebook asks
  for a time, answer "Between 2 and 5 pm London time." The meeting
  appears on the calendar and its invitation lands in the local
  outbox.
- "Actually, move it to Thursday at 3 pm." Chat remembers the last
  meeting it booked or moved, keeping its duration and invitation
  UID.
- "When are we both free on Wednesday afternoon?" Pick an offered
  slot and give it a title. Rebook rechecks availability before
  booking; a lookup alone writes nothing.

**Start new request** clears pending details without deleting
meetings. Chat is processed offline; conversations and bookings
survive reloads in the same workspace.

## 7. Schedule from email

Generate a sample request, then deliver it as a file:

```sh
python -m rebook sample-email -o fresh.eml
```

- **Import** — upload any `.eml` in the desk (*Import .eml*). A
  duplicate delivery of the same email is ignored.
- **Watch a folder** — `python -m rebook serve --watch incoming`,
  then move an `.eml` into `incoming/` on the same filesystem; the
  desk follows the new run without a click. Headless:
  `python -m rebook watch incoming`. Stop pauses the watched queue
  until **Resume inbox**, even across desk restarts.
- **Chat vs email, same calendar** — book a slot in chat, download
  the editable `.eml`, change its body to ask for a conflicting
  move, and import it: Rebook reports no opening and writes no
  reply, because both inputs share one calendar.

Step-by-step reproduction of the unattended inbox run is in
`docs/unattended-inbox.md`.

## 8. A custom desk

```sh
python -m rebook --db .rebook/studio.sqlite3 --profile examples/design-review.json serve --port 8766
```

The trusted profile controls `.test` identities, the thread, the
original event, work hours, focus blocks, and time zones. Set
`as_of` to `null` to use the system clock. A profile initialises an
empty database and persists across restarts; use a new database to
load a different profile. An `.eml` cannot change the profile.

## 9. Tests and workload

```sh
python -m unittest discover -s tests -v     # 27 regressions
python -m tests.workload                    # hand-labeled workload results
```

## 10. Optional: hosted intent check

Set `OPENROUTER_API_KEY` in your shell (see `.env.example`), select
**Hosted AI** in the desk, or run:

```sh
python -m rebook demo --scenario natural --engine hosted
```

The model can only classify intent — one bounded call. Imported
email and chat stay offline regardless.

## 11. Boundaries

- Each workspace has one configured organiser and attendee, one
  persistent SQLite calendar, and a local outbox. There is no
  Gmail/Exchange transport; imported `.eml` headers are not
  provider-authenticated.
- Rebook respects weekday work hours, a 30-minute minimum notice,
  and a two-week scheduling window.
- Unclear requests go to review with a stated reason — they are
  never guessed into a calendar write.

More detail: `AGENT.md` (workflow and write tools), `SAFETY.md`
(permissions and exactly where Stop takes effect),
`docs/verification.md` (rerunning the desk checks),
`docs/submission.md` (the submission packet).
