# Rebook · Agentware 2026 submission

| Form field | Entry |
| --- | --- |
| Project | Rebook |
| Track | Inbox & Calendar |
| One-line pitch | Hand off meeting changes to a watched inbox: Rebook offers alternatives, rechecks the chosen time, and saves a verified calendar update and reply. |
| Public repository | `https://github.com/Kyzenkms/rebook` (MIT) |
| Demo URL | `https://fastly.jsdelivr.net/gh/Kyzenkms/rebook@main/demo/rebook-inbox-demo.mp4` — [play video](https://fastly.jsdelivr.net/gh/Kyzenkms/rebook@main/demo/rebook-inbox-demo.mp4) · [source MP4](../demo/rebook-inbox-demo.mp4) · [captions](../demo/rebook-inbox-demo.srt) |
| Setup and models | Python 3.11+, SQLite, MIME and iCalendar. `python -m pip install -r requirements.txt` then `python -m scripts.inbox_proof`. Local rules, $0, no keys. Optional OpenRouter intent classification is restricted to built-in synthetic examples. |
| Judge note | The watcher processes two real `.eml` files on one sandbox calendar: busy time → offer → attendee reply → confirmed move. The 12-delivery proof also shows recovery before commit and no duplicate reply after restart. |

## Where to look in the 66-second demo

| Time | What to check |
| --- | --- |
| 0:06 | A sender puts an `.eml` in the watched folder; Rebook begins on its own. |
| 0:09 | [Offer run](../traces/inbox-demo/offer/trace.jsonl): one reply with alternatives, original meeting at 16:00. |
| 0:20 | [Choice run](../traces/inbox-demo/chosen/trace.jsonl): the next `.eml` selects Option 2 and Rebook rechecks the slot before moving the meeting to 15:30. |
| 0:28 | The exported proof ZIP verifies. At 0:33 the same ZIP with just the invite time changed fails. |
| 0:38 | [Race run](../traces/inbox-demo/collision/trace.jsonl): a second process takes the selected time; Rebook commits a different opening. |
| 0:49 | [Stop drill](../traces/inbox-demo/stop/receipt.json): pending tool cancelled, no calendar or outbox change, watched inbox paused. |

## Evidence by rubric

| Criterion | Weight | Evidence |
| --- | ---: | --- |
| Autonomy | 30% | [Watch-triggered email exchange and forced restart](unattended-inbox.md). No operator approval. |
| Usefulness | 25% | Threaded offers and confirmations are real MIME files. Chat and inbox share one calendar; the final invite preserves UID and duration. |
| Reliability | 20% | [Official in-track 4/4](../tests/trap-pack/RESULTS.md), [labeled workload 35/35](../tests/workload-results.json), and reproducible crash and stale-slot checks. |
| Engineering | 15% | [One-command verification](verification.md#reproduce), Windows and Linux results, and database-independent receipts. |
| Demo | 10% | Live local capture of a real file arrival, choice, write, verification and Stop. |
| Safety | Up to +4 | [Code-enforced write checks, live decisions, pending-tool cancellation, replayable receipts](../EVIDENCE.md). |

[Official form](https://tally.so/r/WJzRbk) · [Rules and rubric](https://agentwarehack.com/brief/) · **Cutoff: November 30, 2026, 18:00 UTC / 23:30 IST.** One entry per team. Add registered team details and submit the repository and video links.
