# Review application

Reviewers open a day, work down a ranked list, see the evidence for each item and record a decision.

```
Warehouse (DuckDB) --> Priority engine --> PostgreSQL --> API (FastAPI) --> Review screen
   history, rules       ranks each day      queue, decisions,   roles, sessions
                                            audit log
```

DuckDB does the heavy analysis. PostgreSQL holds what people change, because it handles many users writing at once.

## Priority engine

- **Ranked lane:** 50 items a day by vendor history × order value, the ranking that won the test. A test confirms the engine picks exactly the items that were evaluated.
- **Control lane:** every high-severity alert first known that day, about 5 a day. These are known breaches, so they do not compete for the 50 places.
- **Explained:** each item shows the counts behind its rank, for example "70 blocks cleared by hand in 149 past receipts".
- **Versioned:** every day records which ranking policy produced it.

## It replays history honestly

The data is from 2018, so the app replays it day by day. A reviewer sees only what the company knew at the end of that day. Later events, and what really happened, appear only after a decision.

## Design choices

| Choice | Reason | Cost |
|---|---|---|
| Decision and audit entry saved in one transaction | A decision can never exist without its record | None worth noting |
| Each case has a version number | Two reviewers cannot overwrite each other; the second is told to reload | The second reviewer must repeat the work |
| Publishing never touches an existing day | Reviewers' work is safe if the job runs twice | Correcting a published day needs a manual step |
| Plain HTML and JavaScript | Small, fast, no build step | Less convenient if the screen grows |

## Security

- **Roles:** auditors read, reviewers also decide, leads can also reopen a decision.
- **Passwords** are stored as salted scrypt hashes. Five failures lock an account for 15 minutes.
- **Sessions** last 8 hours. The database stores only a hash of each session token.
- **Limited database rights:** on a server, the web app has its own login and never holds the owner's. It uses a role that can change a case's status but not its value, and cannot edit the audit log.
- **Append-only audit log:** a database trigger refuses changes, even from the owner. An owner could still remove the trigger, so a real deployment should also copy the log elsewhere.
- **Browser protection:** requests from other websites are refused, and the page runs only its own scripts.

## Failure cases tested

| Failure | Result |
|---|---|
| Two people decide at the same moment | One succeeds, the other gets a clear message |
| Audit entry cannot be written | The decision is not saved either |
| Publishing fails halfway | Nothing is published |
| App or database crashes mid-use | No confirmed decision is lost ([drill](operations.md)) |
| Database is down | A clear "not available" answer, and the readiness check fails |

Every request is logged with an ID, status and duration, but never its contents.

## Known limits

- Real reviewers have not used it. Load results are in [operations.md](operations.md).
- Anyone can lock another person's account by guessing wrong five times.
- After a lead reopens a case, people who saw the outcome may be influenced by it.
- There is no password reset screen; use `python -m p2p.accounts <name> <role>`.
