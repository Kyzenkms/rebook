# Rebook submission notes

**Track:** Inbox & Calendar. **Pitch:** Rebook schedules from chat and email on one calendar, rechecks availability before writing, and produces a verifiable invite and receipt.

## Read, run, watch

- Quickstart: `python -m pip install -r requirements.txt` then `python -m rebook challenge`. To see the desk: `python -m rebook serve`, open `http://127.0.0.1:8765`. No judge account or key needed.
- Main demonstration: [109-second desk recording](../demo/rebook-chat-demo.mp4). An uninterrupted hosted-intent run catches a competing booking and writes one update. Later, a chat booking blocks a conflicting request from an edited email on the same calendar.
- Audit: `python -m rebook verify traces/chat-demo-booking`. Try your own wording, edit the downloadable `.eml`, or bring a different calendar to the [custom challenge](../traces/independent-challenge/challenge.json).
- Reliability: [4/4 official in-track inputs](../tests/trap-pack/RESULTS.md), [31/31 email workload results](../tests/workload-results.json), and 27 regressions.
- Best Kill Switch evidence: [the recorded stop receipt](../traces/chat-demo-stop/receipt.json) shows cancellation while a calendar read was pending and no calendar or outbox write.

| In the recording | Run ID | What to check |
| --- | --- | --- |
| 0:09 · Collision | `a117af2f1f9a41c5` | Hosted intent accepted. A calendar writer took 15:00; Rebook booked 15:30 and wrote exactly one reply. |
| 0:20 · Inspect slot | `a117af2f1f9a41c5` | Selecting the blocked slot shows when and why it was rejected. |
| 0:39 · Proof | `a117af2f1f9a41c5` | Original ZIP verifies; changing only the invite start makes verification fail. |
| 0:46 · Calendar changed | `8560fbf431ae46a2` | Guest busy through Tuesday at 17:00; new slot is Wednesday at 15:00 London. |
| 1:00 · Stop drill | `384d17988486404f` | Pending tool canceled in 5 ms. No new invite or outbox entry. |
| 1:14 · Chat request | `38af7d50e560499a` | Rebook asks for the missing time and books the Design review once it has the answer. |
| 1:31 · Edited email | `d6799cc758464464` | A different input asks for the chat-booked time. Rebook rejects the overlap and writes nothing. |

## Rubric evidence

| Check | Available points | Evidence |
| --- | ---: | --- |
| Autonomy | /30 | Watched `.eml` inbox, bounded recovery after a separate calendar process takes the selected slot, and a complete run without approvals. |
| Usefulness | /25 | Plain-English chat, persistent follow-ups and bookings, custom calendars, and downloadable `.ics` and `.eml`. [Machine workload](../tests/workload-results.json) and [organizer trial kit](organizer-study.md). No human timing or adoption claim. |
| Reliability | /20 | Official pack, hand-labeled workload, fault injection, [provider outage](../traces/judge-demo-collision/trace.jsonl), [successful hosted run](../traces/hosted-success/trace.jsonl), and [unsupported wording during outage](../traces/hosted-agent/trace.jsonl). |
| Engineering | /15 | Fresh Windows setup and verification in 15.1 seconds, Windows and Linux regressions, transactional writes, and portable [proof verification](../README.md#watch-an-unattended-run). |
| Demo | /10 | Watch the full 109-second recording and reproduce the shared-calendar check with your own inputs. |
| Safety | /4 bonus | Transactional guardrails, live tool monitor, cancellable work with a persistent inbox pause, and independently replayable receipts. |

Total available: **100 core + 4 bonus**. These are rubric weights, not awarded points.

## Publish and submit

1. Publish this directory as a public MIT repository. The MP4 can be uploaded unlisted to an account-free video host for playback.
2. [Submit once per team](https://tally.so/r/WJzRbk) with public repo and video links. Each team member must already be registered. Verify both links work in a signed-out browser.
3. Official cutoff: **November 30, 2026, 18:00 UTC / 23:30 IST**. See the [event brief](https://agentwarehack.com/brief/) for rules.
