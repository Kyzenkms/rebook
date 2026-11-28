# Rebook

**From “can we move this?” to a verified calendar update and reply.** Rebook processes one email end to end, respects both calendars and protected focus time, and replans if its first choice disappears before the write. Built for [Agentware 2026](https://agentwarehack.com/brief/) · **Inbox & Calendar**.

[Watch the 68-second demo](demo/rebook-demo.mp4) · [Open the matching receipt](traces/demo-collision/receipt.json) · [Read the Trap Pack results](tests/trap-pack/RESULTS.md)

## Run in two commands

Python 3.11+; Windows uses the pinned IANA time-zone data package. macOS and Linux use the system database. No Node, cloud account, API key, or model download for the default path.

```sh
python -m pip install -r requirements.txt
python -m rebook serve
```

Open **http://127.0.0.1:8765**. Choose **Run collision demo** and leave it alone. Rebook tries Tuesday at 15:00 London time. Another booking takes that slot. The write gate rejects it, checks availability again, and commits **15:30 London / 10:30 New York**. Open the reply, download its `.eml` and `.ics`, or click **Verify receipt** to check the decision and the persisted files.

### Change an input and check the result

| Do this | You should see |
| --- | --- |
| Run **Process request** twice on a fresh desk | First delivery moves the invite to 15:00 London; second delivery changes nothing. |
| In **Test lab**, keep Maya busy until **17:00** | The same request lands on Wednesday at 15:00 London instead. |
| Start the **Stop drill**; click **Stop run** when the tool is pending | The calendar reader is killed; calendar version and outbox count stay unchanged. |
| Try a wrong sender or an ambiguous request | A reason appears in the receipt. No calendar or mail write. |

The lab uses isolated copies of the calendar. The desk and inbox import share the same persistent workspace. Start another workspace with `python -m rebook --db .rebook/another.sqlite3 serve --port 8766`.

## Headless and unattended

```sh
python -m rebook demo --scenario collision --proof-dir .rebook/my-proof
python -m rebook verify .rebook/my-proof
```

The independent verifier needs only the exported directory. It recomputes slots, checks the stale-slot rejection and write gate, and checks the calendar and MIME bytes against the receipt. To verify the recording instead, run `python -m rebook verify traces/demo-collision`.

For a file-triggered job, stop any server using the same database, create `incoming/`, and start `python -m rebook watch incoming`. In another terminal, run `python -m rebook sample-email -o fresh.eml` and move `fresh.eml` into `incoming/` on the same filesystem. Rebook processes it without a prompt. You can also run `python -m rebook inbox fresh.eml` or import it from the desk. The sample email shows the expected sandbox addresses and thread. Watch mode remembers deliveries across restarts. For a one-time scan, add `--once`.

## Optional hosted intent check

Set `OPENROUTER_API_KEY` in your shell (see `.env.example`), then select **Hosted AI** in the desk or run:

```sh
python -m rebook demo --scenario natural --engine hosted
```

That sample asks “Would it work to move our…?” The offline grammar escalates it; the model can classify its intent. Calendar windows, recipient, thread, and writes are still validated in code. OpenRouter is pinned to the free `baidu/ernie-5.5-flash-preview:free` variant: one bounded request, no paid fallback. Availability is provider-dependent. Imported mail always takes the offline path. Default judge run costs **$0**.

## Evidence and limits

- `python -m unittest discover -s tests -v` checks collision recovery, rollback, duplicate delivery, mutated inputs, clock changes, and cancellation beyond the tool's original finish time.
- **Measured on Windows:** a fresh virtual environment installed the dependency, started the desk, ran the keyless collision scenario, and verified its exported receipt in **12.1 seconds**. The recorded Stop run canceled a pending read in **41 ms**; calendar version and outbox count stayed unchanged.
- [AGENT.md](AGENT.md) explains the workflow and write tools; [SAFETY.md](SAFETY.md) explains permissions and exactly where Stop takes effect.
- **Operational sandbox:** Rebook writes to real SQLite state, generates a real revision of the original invite, and delivers a threaded MIME reply to a local outbox. It does not connect to Gmail, Exchange, or real attendees. The replay date, workshop calendar, and participants are fictional. Imported `.eml` headers are not provider-authenticated sender identities. Unsupported timing, duration changes, and imported calendar invitations go to review. New meeting requests get local options, not bookings.
