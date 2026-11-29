# Five-request organizer timing sheet

Ask a person who actually schedules for a club, studio, or team to try this with synthetic calendar data below. One person is a pilot, not a representative average. Don't tell them the expected results first.

1. Give them the calendar box below and start the stopwatch with the first request. A correct outcome includes a start time and duration in the requested range or a clear review reason. For each successful move, have them draft a one-sentence confirmation. Start each request from the original calendar again.
2. Record elapsed seconds, proposed start, and any wrong booking or unnecessary review. Total active time separately from waiting. When they finish, compare with the corresponding cases in [`tests/workload-results.json`](../tests/workload-results.json).
3. Have them run the desk on the same five requests. Record their own hands-on time (import, inspect, and any correction) separately from machine runtime. Ask which case they would actually delegate unattended. Keep PII out of the public report.

## Calendar given to the organizer

- Monday Nov 30, 2026, 14:00 UTC is the inbox clock. The current Studio check-in is Tuesday Dec 1 at 16:00–16:30 UTC. Keep the 30-minute duration, same participants, and original thread.
- Both people work weekdays 09:00–17:00 local. For these dates, London = UTC; New York = UTC−5. Need 30 minutes' notice. If several valid options exist, pick the earliest.
- Alex has focus time Tuesday 14:00–14:30 UTC; Maya is busy Tuesday 14:30–15:00 UTC. Maya is busy Wednesday 14:00–15:00 UTC; Alex is busy Wednesday 16:30–17:00 UTC. Other times are open within working hours.

| Request (independent) | Manual start or review reason | Manual seconds | Rebook hands-on seconds |
| --- | --- | --- | --- |
| A. “Could we move our Studio check-in to Tuesday or Wednesday between 2 pm and 5 pm London time?” |  |  |  |
| B. “Please move our check-in to Wednesday from 10:15 to 11:30 New York time.” |  |  |  |
| C. “Please move our meeting to Wednesday from 09:30 to 10:00 New York time.” |  |  |  |
| D. “Could we move our meeting to sometime after lunch?” |  |  |  |
| E. “Please move our call to Wednesday between 15:00 and 17:00 London time (EST).” |  |  |  |

Case IDs in the workload report: `two-days`, `new-york`, `busy-all-window`, `vague-window`, `conflicting-zone`. No human timings are included in the current release. The workload measures machine behavior on those and 30 other synthetic messages.

Generate the identical email inputs after the manual exercise:

```sh
python -m tests.workload --study-inputs .rebook/organizer-trial
python -m rebook --db .rebook/trial-a.sqlite3 inbox .rebook/organizer-trial/01-two-days.eml
```

Repeat with a fresh database name and the next generated email for each row. If giving the organizer the browser desk, start a fresh `--db` per request and use **Import .eml**. That keeps the starting calendar the same in both trials.
