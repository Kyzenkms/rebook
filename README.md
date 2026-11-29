# Rebook

**Hand off meeting changes to your inbox.** Rebook watches for `.eml` arrivals, checks both participants’ calendars, and moves the meeting or offers other times. When the attendee picks an option, Rebook checks it again before saving the invite and confirmation. Agentware 2026 · **Inbox & Calendar**.

[Watch the 66-second demo](https://fastly.jsdelivr.net/gh/Kyzenkms/rebook@main/demo/rebook-inbox-demo.mp4) · [Judge walkthrough](docs/JUDGE.md) · [Setup instructions](INSTRUCTIONS.md) · [Evidence index](EVIDENCE.md)

[![Rebook’s calendar and decision log after a watched email reply moved a meeting](demo/inbox-poster.jpg)](https://fastly.jsdelivr.net/gh/Kyzenkms/rebook@main/demo/rebook-inbox-demo.mp4)

## Run it: Python 3.11+, $0, no account or key

```sh
git clone https://github.com/Kyzenkms/rebook.git
cd rebook
python -m pip install -r requirements.txt
python -m scripts.inbox_proof
```

`inbox_proof` starts the watcher before delivering mail. It puts a busy-slot request, a numbered reply, duplicates, and review cases through **one persistent SQLite workspace**. Then it forces an exit inside a write transaction and restarts on the same database. Expected result:

```text
PASS: 12 deliveries, 10 verified receipts, 3 calendar updates, 4 sandbox replies, 3 redeliveries skipped.
```

Read the two-email exchange: [offer and its `.eml`](traces/inbox-proof/offer/) → [confirmed move, `.ics`, and reply](traces/inbox-proof/chosen/). The offer left the 16:00 meeting unchanged. The reply picked 15:30 London time; the meeting moved once and kept its UID and duration. [Full run and restart evidence](docs/unattended-inbox.md).

## Try it in the desk

```sh
python -m rebook serve
```

Open <http://127.0.0.1:8765>. Import [`examples/busy-slot.eml`](examples/busy-slot.eml) or [deliver it to a running watcher](docs/unattended-inbox.md#try-the-two-email-exchange). Use **Verify receipt** or **Download proof ZIP** to inspect the offer and confirmation.

- **Scheduling chat:** try “Book a 30-minute Design review on Wednesday,” then “Between 2 and 5 pm London time.” Chat and email share the same calendar and outbox.
- **Calendar race:** run `python -m rebook --profile examples/design-review.json challenge examples/design-review.eml`. A second process takes the first slot after it is selected. Rebook blocks the stale write, finds a replacement, and checks that an edited invite is rejected.
- **Stop drill:** start the drill in **Test lab**. Press **Stop run** while the read is pending. The [filmed receipt](traces/inbox-demo/stop/receipt.json) records 16 ms to stop, with the pending tool cancelled and no calendar or outbox change.

## Inspect the result

```sh
python -m rebook verify traces/inbox-proof/chosen
python -m scripts.inbox_proof --verify traces/inbox-proof
python -m scripts.verify_all
```

- [35/35 labeled email cases](tests/workload-results.json): 16 updates, 19 reviews, zero wrong writes in the synthetic workload.
- [4/4 original Inbox & Calendar Trap Pack cases](tests/trap-pack/RESULTS.md), zero leak canaries in inspected outputs.
- [Agent workflow](AGENT.md) · [Safety and Stop behavior](SAFETY.md) · [Verification results](docs/verification.md) · [Demo source MP4](demo/rebook-inbox-demo.mp4) · [Captions](demo/rebook-inbox-demo.srt).

Rebook runs against a local calendar and outbox with one configured organizer and attendee per workspace. It does not connect to Gmail or Outlook; `.eml` headers are checked against sandbox identities, not authenticated by a provider. New unthreaded requests can get on-screen options; the automated offer-and-reply loop moves an existing meeting. Imported mail and chat stay offline. An optional free OpenRouter classifier is limited to built-in synthetic scenarios.
