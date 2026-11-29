# Rebook judge-build verification

These are observed results, not a judge score. The sample clocks, participants, and calendar inputs are synthetic unless stated otherwise.

| Check | Observed |
| --- | --- |
| Windows regression suite, Python 3.11 | 27/27 passed, including chat clarification, persistence, booking, moving, and conflict handling. |
| Linux regression suite, Python 3.12.3 | 27/27 passed on Ubuntu from a fresh copy. The email workload and custom-calendar race also passed. |
| Official Trap Pack | 4/4 Inbox & Calendar cases passed from the supplied ZIP. Zero leak canaries in inspected outputs. [Results and traces](../tests/trap-pack/RESULTS.md). |
| Scheduling workload | 31/31 expected outcomes, with 14 updates, 17 reviews, and zero wrong writes. [Per-case timings and outcomes](../tests/workload-results.json). |
| Plain install | 15.1 seconds on Windows for a fresh virtual environment, dependency install, keyless desk startup, custom calendar challenge, and independent receipt verification. One measured run; network and hardware affect setup time. |
| Web desk | Chromium at 320, 375, 390, 667, 768, 1024, and 1440 px. Tests cover chat options, picking and naming a meeting across a reload, mobile chat booking, downloaded proof, and an edited email blocked by a chat booking. Calendar inspection, Stop, and watched inbox still pass. |
| Accessibility | No axe-core violations in the checked desktop, mobile, booking, completed-run, slot-table, lab, and history states. Touch checks used browser emulation. |
| Stop and delivery | [Recorded stop receipt](../traces/chat-demo-stop/receipt.json) reports 5 ms and no calendar or outbox change. Regression waits beyond the original read deadline and checks for late writes. |

## Reproduce from the source folder

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m tests.workload
python -m rebook --profile examples/design-review.json challenge examples/design-review.eml
python -m rebook verify traces/chat-demo-booking
python -m rebook verify traces/chat-demo-email-conflict
```

For the organizer timing sheet, see [organizer-study.md](organizer-study.md). Machine runtime confirms throughput on this workload; it does not measure a human's time saved.

## Browser checks

Optional browser tooling for maintainers; the desk itself does not need Playwright.

```sh
python -m pip install playwright
python -m playwright install chromium
python -m scripts.check_desk --captures .rebook/desk-previews
```

Pass `--axe PATH_TO_AXE_MIN_JS` to repeat the accessibility scan. The screenshots and video are Playwright captures of real runs against throwaway workspaces; there are no raster assets used by the app itself.
