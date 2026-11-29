# Near miss: an interrupted email looked finished

Rebook’s watcher remembered the bytes of every terminal inbox run. That kept repeat deliveries from creating a second reply. But recovery also gave a terminal audit record to any run whose process had died. On the next scan, the watcher skipped that email as if the calendar change had already happened. The run said `INTERRUPTED`; the meeting never moved, and no reply ever appeared.

We sent the same valid `.eml` to two fresh workspaces. The normal one produced one update and reply. In the other, a process exited after intake; a restarted watcher returned successfully but left zero replies. That distinguished lost work from a parser problem.

The fix was to make `inbox_seen` ignore recovered `INTERRUPTED` attempts. That record still closes the failed attempt’s audit trail. If the file is still in the folder, the new watcher can try it again. A committed or deliberately stopped run still suppresses automatic redelivery.

The [regression](../tests/test_rebook.py) goes further: it executes the real write path, then exits after the calendar update, outbox row and receipt have been written inside SQLite, before commit. The [interrupted receipt](../traces/inbox-proof/interrupted/receipt.json) shows the previous calendar and outbox. The [retry](../traces/inbox-proof/recovered/receipt.json) writes one update and reply, even though another restart sees the same bytes. Reproduce with `python -m scripts.inbox_proof`.

The lesson: terminal audit state and completed delivery are two different facts. Dedupe should depend on what made it across the write boundary.
