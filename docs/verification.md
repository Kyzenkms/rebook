# Rebook verification

Observed results on synthetic calendar and mail inputs. These measurements do not claim organizer time savings or hackathon points.

| Check | Result |
| --- | --- |
| Windows regression suite, Python 3.11.9 | 29/29 passed, including a process exit during the write transaction, stale offer rejection, and Stop before commit. |
| Ubuntu regression suite, Python 3.12.3 | 29/29 passed in a Linux workspace; the standard library email parser and receipt verifier were also exercised on that version. |
| Persistent watched inbox | [12 deliveries across three watcher processes](../traces/inbox-proof/summary.json): 10 verified receipts, 3 moves, 4 sandbox replies, 3 redeliveries ignored. Ran against one local workspace. |
| Scheduling workload | [35/35 labeled outcomes](../tests/workload-results.json): 16 updates and 19 reviews. Zero wrong writes. Each case uses an independent database. |
| Official Trap Pack | [4/4 original Inbox & Calendar files](../tests/trap-pack/RESULTS.md), zero leak canaries in inspected outputs. Other tracks were not scored. |
| Independent writer | [Custom-calendar challenge](../traces/independent-challenge/challenge.json): blocked the first choice, moved to 16:00 UTC, wrote one reply, rejected an edited invite. |
| Offline proof verification | `verify_all` replays the checked-in receipts, including the official Trap Pack runs, historical demos, and new offer, confirmation, and restart runs. |
| Browser | Chromium checks cover keyboard navigation, chat clarification across reload, mobile booking, inbox watch and pause, time-zone controls, and proof ZIP tampering. Viewports: 320, 375, 390, 667, 768, 1024, and 1440 px. |
| Accessibility | axe-core reported zero violations in the tested desktop, mobile, booking, email offer, completed-run, slot table, lab, and history states. Touch was browser-emulated. |
| Stop | [Filmed receipt](../traces/inbox-demo/stop/receipt.json): supervisor recorded 16 ms with the pending reader cancelled and no calendar or outbox changes. The regression checks again beyond the reader’s original deadline. |

## Reproduce

```sh
python -m pip install -r requirements.txt
python -m scripts.verify_all
python -m scripts.verify_all --trap-zip PATH_TO_OFFICIAL_TRAP_PACK_ZIP
```

The default command runs the tests, workload, race, and a fresh watched-inbox proof, then verifies the saved receipts. Add the official ZIP to rerun the four source Trap Pack cases. The [organizer study sheet](organizer-study.md) describes a separate hands-on timing exercise; no organizer trials were measured for this release.

## Browser checks

```sh
python -m pip install playwright
python -m playwright install chromium
python -m scripts.check_desk --captures .rebook/desk-previews
```

Pass `--axe PATH_TO_AXE_MIN_JS` to repeat the accessibility scan. The desk itself needs neither Playwright nor axe. To record the watched demo again, install FFmpeg, then run `python -m scripts.capture_demo --inbox --output .rebook/new-film --traces .rebook/new-film/receipts`. The recording waits for the real watcher and saves the exact runs it shows.
