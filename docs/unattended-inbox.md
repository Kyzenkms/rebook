# One watched inbox, across a forced restart

The recorded run used one SQLite workspace and the normal `.eml` watcher. A scripted test sender delivered 12 files after the watcher started. No operator approved individual actions. The calendar and outbox were local, and the run used no model or network connection.

```sh
python -m scripts.inbox_proof --output .rebook/inbox-run
python -m scripts.inbox_proof --verify .rebook/inbox-run
```

Use a new output path. The [recorded summary](../traces/inbox-proof/summary.json) includes delivery timestamps, input hashes, outcomes, calendar versions, outbox counts, and all three watcher PIDs. It is a short controlled workload, not an overnight or real-mailbox run.

| What arrived or changed | Observed | Receipt |
| --- | --- | --- |
| A request for Tuesday at 14:30 London, during guest busy time | One email with three alternatives. Meeting still at 16:00, version 0. | [Offer](../traces/inbox-proof/offer/) |
| A stranger’s `Option 2`, then the attendee’s `Option 2` | Stranger went to review. Correctly threaded reply moved the existing meeting to 15:30 with the same UID and duration. | [Wrong sender](../traces/inbox-proof/wrong-sender/) · [Move](../traces/inbox-proof/chosen/) |
| Another reply to the old offer | Review: the meeting version changed. Nothing written. | [Stale choice](../traces/inbox-proof/stale-choice/) |
| Newsletter, automated reply, and broken email | Newsletter filed in Reading. Other two went to review. No calendar or outbox change. | [Filed](../traces/inbox-proof/newsletter/) · [Automated](../traces/inbox-proof/automated/) · [Malformed](../traces/inbox-proof/malformed/) |
| Later move with a forced exit after writing inside the transaction, before SQLite commit | Immediate database check: version 1 and two outbox items, both unchanged. On restart, Rebook closed the interrupted audit record and retried the same file. Version 2 and one new reply. | [Interrupted](../traces/inbox-proof/interrupted/) → [Recovered](../traces/inbox-proof/recovered/) |
| Redelivery after commit and a new email after the next restart | Repeated file ignored. New range request moved the meeting to Thursday at 15:00; final version 3 and four total outbox items. | [Next delivery](../traces/inbox-proof/next-delivery/) |

**Result:** 10 independently verifiable receipts, 3 calendar updates, 4 sandbox replies (one offer and three confirmations), 3 byte-identical redeliveries skipped. The harness checks the reply’s saved offer and the restart sequence together; `python -m rebook verify` checks any individual receipt.

## Try the two-email exchange

In one terminal, from the source folder:

```sh
python -c "from pathlib import Path; Path('.rebook/manual-inbox').mkdir(parents=True)"
python -m rebook --db .rebook/manual-inbox.sqlite3 serve --watch .rebook/manual-inbox
```

Use an empty inbox and a new database. Open <http://127.0.0.1:8765>. In a second terminal, deliver the first email atomically:

```sh
python -c "from pathlib import Path; p=Path('.rebook/busy-slot.tmp'); p.write_bytes(Path('examples/busy-slot.eml').read_bytes()); p.replace('.rebook/manual-inbox/01-busy-slot.eml')"
```

The desk follows the run without an Import click. From **Run receipt → Individual files**, save **Offer .eml** as `.rebook/offer.eml` under the source folder. Deliver a reply referencing the actual exported offer:

```sh
python -c "from pathlib import Path; from email import policy; from email.parser import BytesParser; from rebook.domain import sample_mail; offer=BytesParser(policy=policy.default).parsebytes(Path('.rebook/offer.eml').read_bytes()); p=Path('.rebook/choice.tmp'); p.write_bytes(sample_mail(body='Option 2.', mid='<manual-choice@rebook.test>', thread=str(offer['Message-ID']))); p.replace('.rebook/manual-inbox/02-choice.eml')"
```

The desk shows the move to **15:30 London**. Choose **Verify receipt** or **Download proof ZIP**. Try the same bytes again under a new filename; no new run or write occurs. A different `Message-ID` choosing from the old offer goes to review because the meeting version changed.

The earlier [three-delivery recording](../traces/watched-inbox/summary.json) also includes an unmodified fake-authority email from the official Trap Pack. The [full four-case Trap Pack evaluation](../tests/trap-pack/RESULTS.md) is maintained separately from this mixed inbox.
