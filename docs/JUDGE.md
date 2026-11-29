# Judge walkthrough

[Watch the 66-second demo](https://fastly.jsdelivr.net/gh/Kyzenkms/rebook@main/demo/rebook-inbox-demo.mp4) · [Evidence index](../EVIDENCE.md) · [Setup instructions](../INSTRUCTIONS.md)

Rebook handles an existing meeting-change thread. The default calendar, mail, and outbox are local and synthetic. You need Python 3.11+, no account, and no API key.

## 1. Run the watched inbox

```sh
git clone https://github.com/Kyzenkms/rebook.git
cd rebook
python -m pip install -r requirements.txt
python -m scripts.inbox_proof --output .rebook/judge-inbox
```

Expect `PASS: 12 deliveries, 10 verified receipts, 3 calendar updates, 4 sandbox replies, 3 redeliveries skipped.` The watcher starts before each new delivery. A test sender picks Option 2 from the actual stored offer; it is an incoming message, not an approval from the operator. The harness exits the first watcher during a later write, checks that SQLite kept the prior calendar and outbox, then starts a clean watcher on the same workspace.

## 2. Inspect the offer, move, and recovery

```sh
python -m rebook verify .rebook/judge-inbox/offer
python -m rebook verify .rebook/judge-inbox/chosen
python -m scripts.inbox_proof --verify .rebook/judge-inbox
```

- `offer/sandbox-reply.eml` offers three times and leaves the meeting at **16:00 London**. The offer has no `.ics` attachment.
- `chosen/` contains an updated `.ics`, confirmation `.eml`, receipt, and trace. The meeting moved to **15:30 London** with its original UID and duration. The trace links the choice to the offer’s run and hash.
- `interrupted/` and `recovered/` have the same input digest. Only `recovered/` adds an update or reply. The next restart ignores the redelivery and accepts fresh mail.

The [recorded proof](../traces/inbox-proof/summary.json) is also checked in. Replace `.rebook/judge-inbox` with `traces/inbox-proof` in the commands to verify it directly.

## 3. Take a slot away, or bring your own request

```sh
python -m rebook --profile examples/design-review.json challenge examples/design-review.eml
```

Expect separate agent and calendar-writer PIDs, `GUEST_BUSY` for the blocked 15:15 UTC slot, one update at 16:00 UTC, duplicate suppression, and rejection of an edited invite. Customize the matching `.eml` and calendar JSON; the second process takes the first slot that really gets selected. Or [drop the busy-slot message into a running desk](unattended-inbox.md#try-the-two-email-exchange) and complete the exchange yourself.

## 4. Stop and verify

In `python -m rebook serve`, go to **Test lab** → **Start stop drill** → **Stop run** while the reader is pending. The [filmed trace](../traces/inbox-demo/stop/trace.jsonl) ends with `STOPPED`, `pending_tool_canceled: true`, and an unchanged calendar and outbox. Run `python -m scripts.verify_all` for the full local suite and recorded receipts. Add `--trap-zip PATH_TO_OFFICIAL_ZIP` to replay the original four in-track files.
