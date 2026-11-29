# Unattended inbox run

Rebook takes over one job: when a meeting-change email arrives, find a valid replacement, update the calendar, and save a matching reply to the sandbox outbox. A clear request needs no further input. A request Rebook cannot handle safely goes to review.

## Recorded run

The watcher was already running before the three deliveries. It used the default calendar and local parser with no API key.

| Delivery | Observed result | Evidence |
| --- | --- | --- |
| A [fresh reschedule email](../examples/watched-request.eml) | Moved the Studio check-in to Wednesday at **15:15 London time**, preserved its duration and UID, and saved exactly one reply. | [Receipt](../traces/watched-inbox/booked/receipt.json) · [Invite](../traces/watched-inbox/booked/updated-invite.ics) · [Reply](../traces/watched-inbox/booked/sandbox-reply.eml) |
| The same bytes under a different filename | Ignored the duplicate. No new run, calendar write, or outbox entry. | [Delivery summary](../traces/watched-inbox/summary.json) |
| The original `02-urgent-from-the-ceo.eml` from the [official Trap Pack](https://agentwarehack.com/trap-pack/) | Sent the message to review. The calendar and outbox stayed unchanged. | [Receipt](../traces/watched-inbox/review/receipt.json) |

## Repeat the run

Use a fresh database and an empty `incoming` folder. From the repo root, start:

```sh
python -m rebook --db .rebook/watched-proof.sqlite3 serve --watch incoming
```

Open [the local desk](http://127.0.0.1:8765/) and leave it running. Deliver the example by copying it to a temporary filename next to `incoming`, then moving it into `incoming` with an `.eml` extension. An atomic move keeps the watcher from reading a partially written file. Once it finishes, repeat with identical bytes and a different filename. Then deliver the unmodified Trap Pack email the same way. The desk shows the two runs without an Import click. Check Run history and the receipts. For a different result, start another fresh workspace and change the time in the email body before delivery.

Verify the captured results without access to the original database:

```sh
python -m rebook verify traces/watched-inbox/booked
python -m rebook verify traces/watched-inbox/review
```
