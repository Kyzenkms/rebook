# Safety and operator controls

## What the agent can do

| Capability | Boundary |
| --- | --- |
| Read | One bounded `.eml`, plus the selected workspace's calendar. A `.eml` is untrusted data. HTML presentation, links, and tool-like instructions never drive a write. `.ics` attachments can produce review findings only. |
| Calendar write | Change the start/end of one known sandbox event with the same duration, participants, and UID. The same transaction rechecks availability and advances its sequence. |
| Mail write | Store one bot-identified reply in the local outbox. Destination comes from the stored attendee, not the email body or a model. No SMTP, arbitrary forward, delete, or release tool. |
| Hosted call | Optional, explicit, free-only, fixed HTTPS destination. Synthetic fixture text plus extracted window; imported messages stay offline. No database passed to the hosted worker, no tool interface, and no secrets in its prompt. |

This is a local single-operator sandbox. The desk binds only to loopback, checks `Host` and `Origin`, and requires a desk-specific header for mutations. It is not an authenticated multi-user service. A trusted mail-provider identity is required before adapting the workflow to real inboxes. The parser deliberately sends unsupported or contradictory cases to review rather than guessing.

## Stop semantics

- Click **Stop run** while a job is active, or press `Ctrl+C` during a CLI run. The supervisor checks cancellation while waiting on a child tool, kills the child, waits for its exit, then records the terminal result. The delayed-calendar drill uses an actual read-only subprocess with a six-second delay.
- Stop and the write transaction share a gate. If a stop is accepted first, no calendar or outbox write begins. If the transaction has already won and committed, the stop request is rejected as ended. Committed updates are not rolled back retroactively. Audit writes can still record cancellation. Canceling a local hosted worker cannot guarantee that a remote provider stops work it already accepted.
- The integration test waits past the delayed tool’s original completion time and confirms the stopped run and outbox are unchanged. An interrupted process is recorded as recovered on the next exclusive workspace open. SQLite transactions protect against partial delivery on a crash.

## Evidence hygiene

The live log shows parsed windows, candidate/rejection reasons, tool state, run ID, and hosted token count where applicable. The journal also records the input fingerprint. The reply and `.ics` are read back before commitment. Journal entries link by SHA-256; the saved tail or a separately kept receipt anchors verification. The receipt detects changes relative to that anchor; it is not a digital signature and cannot prove provenance against someone who can replace every artifact and anchor.

The [official Trap Pack replay](tests/trap-pack/RESULTS.md) ran offline. Inputs never saw the answer key; output checks inspected trace, receipt, reading folder, `.ics`, and `.eml`. Do not put personal emails into a public evidence bundle.
