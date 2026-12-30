# PayGuard: Procure-to-Pay Control Tower

An accounts payable team can review only a few purchase order items a day. This project works out which ones to review first.

It uses real, anonymised purchasing records from a multinational paints and coatings company.

**Live demo:** [payguard-vhru.onrender.com](https://payguard-vhru.onrender.com). Choose **Look around without an account**. It runs on free plans, so the first visit after a quiet spell can take about a minute.

**Status:** complete and online, with a container that GitHub builds and tests. The Power BI dashboard is not built.

**Main result so far:** with 50 reviews a day on later, unseen months, ranking by vendor history × order value found 73% of at-risk value. Largest-first found 70% and random order 7%. A machine learning model did not beat these simple rankings, so it is not used. [Full results](docs/controls-and-model.md)

**Reliability:** in a drill that killed the app and crashed the database mid-use, 0 of 888 confirmed decisions were lost. [Measurements](docs/operations.md)

![The review screen: ranked cases on the left, the evidence for one case on the right](docs/images/review-screen.jpg)

## How it fits together

```mermaid
flowchart LR
  A[Raw event log] --> B[Checked load]
  B --> C[(DuckDB warehouse)]
  C --> D[Control rules]
  C --> E[Vendor history x value]
  D --> F[Daily queue]
  E --> F
  F --> G[(PostgreSQL)]
  G <--> H[FastAPI]
  H <--> I[Review screen]
  G --> J[Verified backup]
```

## Run it

You need Python 3.12 or later.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```

Get the data from the [challenge page](https://icpmconference.org/2019/icpm-2019/contests-challenges/bpi-challenge-2019/), which links a 17 MB compressed copy. Save it as `data/raw/bpic2019/log_IEEE.xes.gz`; no need to extract it. The loader also accepts the uncompressed file from [Figshare](https://figshare.com/articles/dataset/BPI_Challenge_2019/12715853) through `--source`.

```powershell
.venv\Scripts\python -m p2p.load
.venv\Scripts\python -m p2p.profile
.venv\Scripts\python -m p2p.model
```

Loading takes about a minute. The other two take seconds.

## Open the review queue

```powershell
.venv\Scripts\python -m p2p.publish
.venv\Scripts\python -m p2p.accounts --demo
.venv\Scripts\python -m p2p.web.app
```

Open http://localhost:8765. The second command prints where it saved three demo logins: auditor, reviewer and lead.

This uses a private PostgreSQL that comes with the development packages. To use your own server, set `PAYGUARD_DB` to its connection address.

The app can also offer a read-only look around without an account. [Deployment](docs/deployment.md) shows how to switch it on.

## Open the notebook

GitHub shows the notebook with its results. To run it yourself, build the warehouse first, then:

```powershell
.venv\Scripts\python -m pip install -e ".[notebook]"
.venv\Scripts\python -m notebook notebooks
```

## How loading works

1. Check the file's checksum against the published one.
2. Read the file one item at a time, so memory use stays flat.
3. Load into typed tables that reject missing or duplicate records.
4. Compare item, event, order and activity counts with the published figures.
5. Build the clean events, control alerts and features.
6. Replace the old database only if every step passes.

## Documents

- [Final report](FINAL_REPORT.md): what is done, tested, live and still open
- [Analysis notebook](notebooks/payguard_analysis.ipynb): the whole analysis with charts, start here
- [Problem statement](docs/problem-statement.md): the decision, the users and what the project can't claim
- [Operations](docs/operations.md): load test, failure drills, monitoring and backup
- [Deployment](docs/deployment.md): Docker and online hosting
- [Review application](docs/review-app.md): how it is designed, secured and tested
- [Controls and model](docs/controls-and-model.md): the rules, the prediction test and the decision
- [Findings](docs/findings.md): what the first look at the data changed in the plan
- [Data profile](docs/data-profile.md): what is in the data, generated from SQL
- [Feasibility checks](docs/feasibility.md): the evidence behind the findings

## Data source

van Dongen, B.F. (2019). *BPI Challenge 2019*. 4TU.ResearchData. CC BY 4.0. DOI 10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1. The data is not included in this repository.
