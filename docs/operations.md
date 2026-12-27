# Running PayGuard: load, failures, monitoring and backup

All numbers were measured on 27 December 2026 on one Windows laptop (16 logical processors, 16 GB memory). The test users, the app and the database shared that laptop, so a server may behave differently. Repeat them with `tools/load_test.py` and `tools/failure_drill.py`.

## Load test

Simulated reviewers click continuously with no pauses. Real reviewers read for a while between clicks, so 50 simulated users are far more demanding than 50 people.

| Data | App copies | Users | Requests per second | Typical (p50) | Slow (p95) | Errors |
|---|---|---|---|---|---|---|
| 3,473 cases | 1 | 5 | 219 | 23 ms | 33 ms | 0 |
| 3,473 cases | 1 | 50 | 210 | 253 ms | 281 ms | 0 |
| 34,730 cases, before fixes | 1 | 25 | 194 | 132 ms | 176 ms | 0 |
| 34,730 cases, after fixes | 1 | 25 | 242 | 107 ms | 129 ms | 0 |
| 34,730 cases, after fixes | 4 | 50 | 777 | 66 ms | 94 ms | 0 |

The first two rows were measured before the fixes. Each row is a single run of about 7 seconds, so small differences mean little.

**The bottleneck is Python, not the database.** One app copy uses one processor core. The database answers a typical query in under 0.5 ms.

**What was fixed**

1. Listing days counted every case ever published, so it slowed as data grew. An index now supports that count.
2. Large answers went through a slow general-purpose conversion. They now use plain JSON.
3. Beyond one core, run more copies. Four copies handled 3.2 times the load of one, because no copy keeps anything in its own memory.

## Failure drills

The drill breaks a disposable copy while eight reviewers are saving decisions.

| Failure | Result |
|---|---|
| Web app killed without warning | Answering again 2.7 s after restart |
| Database crashed | App reported "not available", then recovered by itself 2.5 s after the database started |
| Confirmed decisions lost | 0 of 888 |
| Decisions without exactly one audit entry | 0 |

Sixteen requests were cut off and eight were refused. Those reviewers saw an error and could try again.

## Backup

```powershell
& "$HOME\.venvs\payguard\Scripts\python.exe" -m p2p.backup
```

Every backup is restored into a temporary database and compared with the original before it counts. In the drill this took 2.6 s in total. The last 14 are kept.

Building this check exposed a real problem: version 18 backup tools produced a file that the version 16 server could not restore. The tool now insists on matching versions.

Backups contain password hashes and review notes, so store them privately. Nothing schedules them yet.

## Monitoring

| Check | Address | Act when |
|---|---|---|
| App is running | `/healthz` | It fails: restart the app |
| Database and queue are ready | `/readyz` | It fails for a minute: check the database |
| Speed and errors | `/metrics` (needs a token) | p95 above 0.5 s, or any 5xx errors for 5 minutes |
| Connections waiting | `payguard_db_connections_waiting` | Above 0 for a minute: add an app copy |

Every request also writes one log line with an ID, status and duration. The alert limits are starting points, not tested values, and no alerting service is connected.

With several app copies, collect `/metrics` from each one.

## If something goes wrong

1. **Find the request.** The answer's `X-Request-ID` header matches the log line, and the audit entry if one was saved.
2. **Bad release:** redeploy the previous commit. Database changes so far only add things, so older code still works.
3. **Damaged data:** restore the newest file from `~/.payguard/backups` into a new database, check it, then switch the app's address to it.
