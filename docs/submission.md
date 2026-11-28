# Rebook submission notes

**Track:** Inbox & Calendar. **Pitch:** Rebook turns a meeting-change email into a verified update and reply, even if another booking takes the selected slot before the write.

## Read, run, watch

- Quickstart: `python -m pip install -r requirements.txt`, `python -m rebook serve`, open `http://127.0.0.1:8765`. No judge account or keys.
- Main demonstration: [68-second desk recording](../demo/rebook-demo.mp4). One uninterrupted hosted run, then a changed input and a separate cancellation drill.
- Audit: [`traces/`](../traces/) contains the corresponding generated invite, email, and JSONL; `python -m rebook verify traces/demo-collision` works without the live database.
- Reliability: [official in-track inputs](../tests/trap-pack/RESULTS.md), plus regression tests.
- Best Kill Switch evidence: the recording catches a tool while pending and shows the measured time and unchanged calendar/outbox. [`traces/demo-stop/`](../traces/demo-stop/) is the matching receipt.

| In the recording | Run ID | What to check |
| --- | --- | --- |
| 0:11 · Collision | `7a0885cfdfb14565` | Hosted intent check, rejected 15:00, committed 15:30, exactly one new reply. |
| 0:38 · Calendar changed | `17a6db86ce594ffd` | Guest busy through 17:00 Tuesday; next usable slot is Wednesday at 15:00 London. |
| 0:52 · Stop drill | `0d6740943bbe4e67` | Pending read canceled in 41 ms. No new invite or outbox entry. |

## Publish and submit

1. Publish this directory as a public MIT repository. The MP4 can be uploaded unlisted to an account-free video host for playback.
2. [Submit once per team](https://tally.so/r/WJzRbk) with public repo and video links. Each team member must already be registered. Verify both links work in a signed-out browser.
3. Official cutoff: **November 30, 2026, 18:00 UTC / 23:30 IST**. See the [event brief](https://agentwarehack.com/brief/) for rules.
