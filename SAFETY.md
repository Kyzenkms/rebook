# Safety and operator controls

## What the agent can do

| Capability | Boundary |
| --- | --- |
| Read | One bounded `.eml` or local chat turn, plus the selected workspace’s calendar. Email is untrusted data. HTML presentation, links, and tool-like instructions do not drive a write. `.ics` attachments can produce review findings only. |
| Configure | A local operator can initialize a fresh workspace with validated `.test` identities and calendar JSON. Email and chat cannot change that profile. |
| Calendar write | Chat can create a meeting for the configured participants. Either channel can move a known meeting with the same duration, participants, and UID. A choice reply must reference the actual sandbox offer, match its attendee and meeting version, and select a slot that is still available. The write transaction checks both calendars. |
| Mail write | Store one bot-identified invitation, offer, or confirmation per run in the local outbox. The destination comes from the stored attendee. An offer does not reserve a slot. Automated replies and threaded list mail do not trigger scheduling writes. No SMTP, arbitrary forwarding, or event deletion. |
| Hosted call | Optional, explicit, free-only, fixed HTTPS destination. Only synthetic fixture text and its extracted window are sent. Imported email and chat stay offline. No database passed to the hosted worker, no tool interface, and no secrets in its prompt. |

This is a local single-operator sandbox. The desk binds only to loopback, checks `Host` and `Origin`, and requires a desk-specific header for mutations. It is not an authenticated multi-user service. A trusted mail-provider identity is required before adapting the workflow to real inboxes. The parser deliberately sends unsupported or contradictory cases to review rather than guessing.

## Stop semantics

- Click **Stop run** or press `Ctrl+C` during a CLI run. The supervisor signals the active child directly; the worker is reaped before the run is reported stopped. The drill kills a real read-only calendar process with a six-second delay.
- Waiting for another SQLite writer does not hold the stop gate. Once Rebook obtains the transaction and the gate, its short commit wins or stop does. If stop wins, no Rebook calendar/outbox write begins; committed updates are not reversed. Audit writes may wait for the database. Canceling a local hosted worker does not guarantee that a provider stops an already-accepted request.
- Stop on a watched desk pauses the queue until an explicit resume. Terminal stop records persist the pause across a restart; a stopped file is not retried automatically. Recovery records interrupted runs at the next exclusive workspace open and retries those deliveries if their source files are still present. A committed delivery is not written again. [Crash and redelivery proof](docs/unattended-inbox.md).

## Evidence hygiene

The live log shows parsed windows, candidate and rejection reasons, tool state, run ID, and hosted usage when reported. The journal includes the input fingerprint and normalized calendar facts, but not the chat transcript. Recent chat turns and pending details are stored in the local SQLite workspace. Rebook reads back outbox artifacts before commitment. A proof ZIP is read in memory without extracting entries. Journal entries link by SHA-256; keep the receipt or its tail separately to detect later editing. This is not a digital signature and cannot establish provenance when someone can replace both the chain and its anchor.

The [official Trap Pack replay](tests/trap-pack/RESULTS.md) ran offline. Inputs never saw the answer key; output checks inspected trace, receipt, reading folder, `.ics`, and `.eml`. Do not put personal emails into a public evidence bundle.
