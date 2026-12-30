# PayGuard: final report

**Date:** 30 December 2026. **Version checked:** `0a71681`.

**Verdict: online and working, with one check left before it is called complete.** The author's own sign-in has not been tried on the live site (issue 1).

- **Live app:** https://payguard-vhru.onrender.com (choose **Look around without an account**)
- **Code:** https://github.com/Prithivkrishna15/payguard (public)

## 1. Completed features

| Part | What it does |
|---|---|
| Data loading | Checks the source file's checksum and compares counts with the published figures before replacing anything |
| Control rules | Eight rules raise 14,035 alerts on 13,171 items, each linked to the events behind it |
| Ranking | Puts 50 items a day in order by vendor history × order value |
| Review screen | Shows each day's queue and the evidence for every case, on a computer or phone. A note says the orders are from 2018 |
| Roles | Auditors read, reviewers decide, leads can also reopen a decision |
| Audit log | Records every decision in the same transaction. The app cannot change or delete entries |
| Public demo | Read-only, with no shared password, and limited per visitor |
| Operations | Health checks, metrics, request logs, and backups that are test-restored |
| Hosting | A container built and tested by GitHub, and a script that sets up the online database |

**Main result:** on later months not used for training, this ranking found 73% of at-risk value with 50 reviews a day. Largest-first found 70% and random order 7%. A machine learning model did not beat simple ranking, so it is not used. [Details](docs/controls-and-model.md)

## 2. Tests

| Check | Passed | Failed | Notes |
|---|---|---|---|
| Automated tests, local | 113 | 0 | Includes the tests that need the full dataset |
| Automated tests, GitHub | 99 | 0 | 14 skipped, because the dataset is not in the repository |
| Container on GitHub | Yes | | Built, started and checked on every push |
| Known vulnerabilities in the web packages | None found | | `pip-audit` on `requirements-web.txt` |

**Failure drill, on a local copy.** The app was killed and the database crashed while decisions were being saved. None of 1,017 confirmed decisions were lost. An earlier run, on 27 December, lost none of 888. [Details](docs/operations.md)

**Load test, on one laptop.** No errors with 25 or 50 simulated users. The live site has not been load tested.

### On the live site

| Check | Result |
|---|---|
| App and database ready (`/readyz`) | Passed |
| All 74 days and 3,473 cases available | Passed |
| Reading data without signing in | Refused (401) |
| Visitor demo at computer and phone sizes | Passed |
| Visitor tries to record a decision | Refused (403), and the case did not change |
| Request sent from another website | Refused (403) |
| Metrics without the token | Refused (401) |
| One demo visit, then 15 quick sign-in requests, each with a made-up address | 10 let through in all, 6 refused (429) |
| The app's database login tries to delete history | Refused |

### Problem found by going live

The app assumed one proxy between visitors and itself, but Render uses three. Visitors could have shared one sign-in limit. The setting was corrected, deployed and tested again.

## 3. Deployment status

| Part | Host | Details |
|---|---|---|
| App | Render, free plan, Singapore | Runs `0a71681`. Settings are in [render.yaml](render.yaml) |
| Database | Neon, free plan, Singapore | PostgreSQL 16. The app uses a limited login, never the owner's |

- The free app sleeps after about 15 minutes without visitors. The next visit can take about a minute.
- Updates are not automatic. See [deployment](docs/deployment.md).

## 4. Repository

https://github.com/Prithivkrishna15/payguard

Before it became public, its full history was searched for passwords, keys, email addresses and personal folder paths. None were found. The dataset is not included; its source and licence are credited in the [README](README.md).

## 5. Live application

https://payguard-vhru.onrender.com

## 6. Outstanding issues

| # | Importance | Issue |
|---|---|---|
| 1 | High | Signing in with a real account, deciding and reopening are tested locally but not on the live site |
| 2 | Medium | The online database has no backup. The data can be rebuilt, but decisions and notes made online could not |
| 3 | Medium | No licence, so others have no clear permission to reuse the code |
| 4 | Low | Nobody is alerted if the site goes down |
| 5 | Low | Two different visitors at the same moment were not tested against the sign-in limit |
| 6 | Low | The API page (`/docs`) loads its viewer from another website and has no content security policy |
| 7 | Low | Database schema and API pages, interview questions and planned improvements are not written up |
| 8 | Low | The Power BI dashboard was not built |

**Limits that will not change:** the data has no confirmed fraud or errors, so alert accuracy is unknown. It covers one company, mostly in 2018, with scaled money values. Real reviewers have not used the app.

## 7. Steps to resolve them

1. **Live sign-in.** Open the live app and sign in as `lead`. Record a decision on one case, then reopen it. Visitors can see the entries in the audit log, and they cannot be deleted, so write a neutral note such as "Checking the live site".
2. **Backup.** In PowerShell, in the project folder, set `PAYGUARD_OWNER_DB` as shown in [deployment, step 2](docs/deployment.md), then run the command below. It has not been tried against Neon. Repeat it after any important decisions.

   ```powershell
   & "$HOME\.venvs\payguard\Scripts\python.exe" -m p2p.backup
   ```

3. **Licence.** The author chooses one. MIT is a common choice for portfolio code. Add it as `LICENSE`. The dataset keeps its own licence, CC BY 4.0.
4. **Alerts.** Add `https://payguard-vhru.onrender.com/healthz` to an uptime service that sends email. Frequent checks also keep the free app awake and use up its free hours, so check the plan's limits first.
5. **Two visitors.** Send 11 quick sign-ins from one connection, then sign in at once from another, such as a phone on mobile data. The second must work.
6. **API page.** Serve the viewer's files from the app and apply the same policy as the other pages, or switch the page off.
7. **Documents.** Write the schema page from `sql/app/001_schema.sql` and the API page from `/openapi.json`. Then add the interview questions and planned improvements.
8. **Dashboard.** Build it from the warehouse, or remove it from the README's status line.
