# Epicor Kinetic reporting toolkit

[![tests](https://github.com/Nicholas-BI/epicor-kinetic-reporting-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/Nicholas-BI/epicor-kinetic-reporting-toolkit/actions/workflows/ci.yml) **Python 3.12 · DuckDB · OData/REST** · [Project write-up](https://nicholas-bi.github.io/portfolio-site/projects/epicor-toolkit.html) · Part of [Nicholas Kimber's portfolio](https://nicholas-bi.github.io/portfolio-site/)

A working Python toolkit that pulls manufacturing data out of an Epicor Kinetic–style REST API, lands it in DuckDB, and builds the five reports a plant manager asks for first: **on-time delivery, job cost variance, WIP aging, inventory turns and labor efficiency**. It finishes with a one-page HTML report that says where to look.

The whole thing runs end to end in about three seconds against a local mock server, with no accounts or licenses needed. Every number in the reports is checked by a test.

**All data here is fictional.** "Bramblewood Fabrication" (company `BWF`) is a made-up metal fabricator. Every customer, part, employee and dollar figure is generated from a fixed random seed by [`mock_server/generate.py`](mock_server/generate.py). No data, queries or code from any real company were used.

**"Epicor-style", not Epicor.** The client follows the publicly documented shape of the Kinetic REST v2 API: OData business-object endpoints, BAQ endpoints, API key plus user authentication, `$select`/`$filter`/`$top`/`$skip` paging. Table and field names follow Kinetic's conventions (`JobHead`, `LaborDtl`, `PartTran`, `OrderRel` …) and are simplified where noted below. The mock server is an independent implementation written for testing, not Epicor software.

![Plant report written by the demo](docs/images/epicor-plant-report.png)

*The self-contained plant report the demo writes.*

## Try it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
make all          # tests, then the demo
# or just:
python -m epicor_toolkit demo
```

The demo starts the mock API on a random local port with 5% of requests failing on purpose (429s and 503s, so the retry logic does real work), extracts all 14 sources, builds the warehouse and reports, and writes:

- `output/plant_report.html`, a self-contained page (no internet needed) with charts and tables
- `output/reports/*.csv`, one file per report table
- `data/warehouse.duckdb`, the warehouse, for poking at with SQL

## The problem

Kinetic has the data for all of these reports, but it is spread across a dozen tables, and the screens and canned reports answer one job or one order at a time. A plant manager wants the opposite: the whole shop, trended, with the few things worth acting on pulled to the top. In practice that usually means someone exporting BAQs to Excel every Monday and rebuilding the same pivot tables.

This toolkit does that work as a repeatable pipeline:

1. **Extract** through the REST API, the supported way to read Kinetic from outside, with paging, retries and incremental loads so it can run every night.
2. **Model** the raw tables into clean staging views and report tables in plain SQL that another analyst can read and change.
3. **Guard** the results: if shipments exceed releases or labor doesn't tie to the job operations, the run fails instead of publishing a wrong number.
4. **Report** in a form people will actually open.

## What it found in the sample data

The generator plants a handful of realistic problems. The reports are built to surface them without being told where they are:

| Report | What it shows |
|---|---|
| On-time delivery | OTD runs 92–94% until summer, then falls to **70% in August** and recovers by October. The weld cell is the common thread: it was short-staffed June–August. One customer that routinely asks for 7–10 day lead times sits at 62%. |
| Labor efficiency | Weld is the one resource group under 90% (86% over the last three months). A welder hired in May ramps from 56% to about 85% efficiency, the normal learning curve, visible by employee. |
| Job cost variance | Jobs ran 6% over estimate. **Two thirds of the overrun is material price**, not usage: steel went up 9% in April and the part standards were never updated, so 16 parts are flagged "Update material standard cost". Three frame parts are flagged "Review WELD standard" because their weld hours run about 30% over standard on every job. Guard parts are flagged for scrap. |
| WIP aging | 40 open jobs, about $54K of WIP. Four jobs worth $4.3K have had no labor in over 60 days, the ones on hold that nobody closed. |
| Inventory turns | The plant turns about 15.6 times a year, but $15.6K of stock is slow: an overbought aluminum sheet, a stainless sheet nobody uses, and two finished parts with no sales. |

## How it works

```mermaid
flowchart LR
    API[Kinetic-style REST v2<br/>OData BOs + BAQs] -->|paged, retried| C[EpicorClient]
    C --> L[landing/<br/>NDJSON per run]
    L --> R[(DuckDB<br/>raw_* tables)]
    R --> S[staging views<br/>stg_*]
    S --> P[report tables<br/>rpt_*]
    P --> G{guards}
    G -- any rows --> X[stop, publish nothing]
    G -- clean --> O[CSV + HTML report]
```

### The client ([`epicor_toolkit/client.py`](epicor_toolkit/client.py))

- **URLs.** Business objects at `{base}/{instance}/api/v2/odata/{company}/{Service}/{EntitySet}` (for example `Erp.BO.JobEntrySvc/JobEntries`) and BAQs at `.../{company}/BaqSvc/{BaqID}/Data`, the same patterns shown in public Epicor community examples.
- **Auth.** v2 needs an API key and a user. The key goes in an `X-API-Key` header (public examples also show it passed as an `api-key` query parameter; either is a one-line change). The user is HTTP Basic or a bearer token. Secrets come from `EPICOR_*` environment variables and never appear in logs or `repr()`.
- **Paging.** Pulls in `$top`/`$skip` windows and also follows `@odata.nextLink` when the server pages on its own, with a guard against a server that hands back the same link twice.
- **Retries.** 429 and 5xx responses and dropped connections are retried with exponential backoff and jitter, and a `Retry-After` header is honored. Other 4xx errors fail immediately with the server's message, because retrying a bad filter or a bad password only makes things worse.
- **Filters.** A small helper builds OData filter strings with correct quoting, so a customer name with an apostrophe doesn't break a query.

### Extract ([`epicor_toolkit/extract.py`](epicor_toolkit/extract.py))

Fourteen sources: six business objects for master data and eight BAQs for the transactional tables. Each run lands its rows as newline-delimited JSON under `data/landing/<source>/<run_id>.ndjson` before loading them, so any number can be traced back to exactly what the API returned.

Labor and part transactions load **incrementally** on their date field with a lookback window (3 days by default): the window is deleted and reloaded, which picks up late-posted and corrected rows without duplicating anything. Every run is logged to an `etl_runs` table with row and request counts.

### Reports ([`sql/`](sql))

Plain SQL files, run in order by [`epicor_toolkit/reports.py`](epicor_toolkit/reports.py):

| File | Tables | Definition |
|---|---|---|
| `01_on_time_delivery.sql` | `rpt_otd_release`, `rpt_otd_monthly`, `rpt_otd_customer` | A release is on time if it **shipped in full** by its required date plus a grace period (0 days by default, `--grace-days` to change). Partial shipments count late. Measured by count and by value. |
| `02_job_cost_variance.sql` | `rpt_job_cost`, `rpt_job_cost_variance`, `rpt_cost_variance_part_op`, `rpt_cost_variance_part` | Actual vs. estimated labor, burden and material on closed jobs. Material variance is split into **usage** (quantity) and **price** (unit cost), because they have different owners and different fixes. Each part gets a suggested action. |
| `03_wip_aging.sql` | `rpt_wip_aging`, `rpt_wip_aging_summary` | Open released jobs by age, valued at cost to date. A job is **stalled** if no labor has posted in 21 days. |
| `04_inventory_turns.sql` | `rpt_inventory_month_end`, `rpt_inventory_turns`, `rpt_inventory_turns_plant`, `rpt_inventory_turns_class` | Month-end balances are rebuilt backwards from today's on-hand through `PartTran`. Turns = 12 months of usage cost over average inventory. Parts with no usage in 12 months or over 180 days on hand are flagged. |
| `05_labor_efficiency.sql` | `rpt_labor_efficiency_monthly`, `rpt_labor_efficiency_employee` | **Efficiency** = earned hours (quantity completed × standard) over actual production hours. **Utilization** = direct hours over total clocked hours. By resource group and by employee. |

[`sql/guards/guards.sql`](sql/guards/guards.sql) holds five checks that must return zero rows: no release shipped more than ordered, no shipment without a release, labor that ties to job operations, no negative month-end inventory, and no duplicate release keys.

## Design choices

- **REST, not database access.** Reading the SQL database directly is faster, but it isn't possible on Epicor's cloud, it bypasses security, and it breaks on upgrades. The API is slower and fussier, so the client is built for that: paging, retries, incremental loads.
- **BAQs for transactions, business objects for master data.** BAQs return exactly the columns needed in one flat result (`Table_Field` naming) and are much lighter than pulling full business objects with all their child tables.
- **Land raw, then model.** Raw JSON is kept per run, raw tables mirror the API, and all business logic lives in SQL. When a number looks wrong you can walk it back one layer at a time.
- **Fail loud.** A guard failure stops the run before any CSV or HTML is written. A wrong OTD number that looks right is worse than a missing one.
- **Suggested actions, not just numbers.** The cost report ends each part with "Review WELD standard" or "Update material standard cost", because that is the question the report exists to answer.

## Running against a real server

```bash
cp .env.example .env   # fill in, then export the variables
export $(grep -v '^#' .env | xargs)
python -m epicor_toolkit extract --full       # first load
python -m epicor_toolkit extract              # nightly incremental
python -m epicor_toolkit report --as-of 2026-12-01
```

You would need to create the eight `TK-*` BAQs in Kinetic (their columns are listed in `epicor_toolkit/extract.py` and the mock server) and an API key scoped to them.

## Next steps before production

- **Deleted rows.** Incremental loads catch new and changed rows inside the lookback window, but not deletions. A weekly full reload or a key comparison against `SysRevID` would cover it.
- **Real cost detail.** The sample keeps standard costs on `Part`. Real Kinetic costs live in `PartCost` per cost method, and job actuals come from `JobAsmbl`/`JobOper`/`JobMtl` rollups with more nuance (subcontract, outside operations, multiple assemblies).
- **Schedules and alerts.** Run nightly from Task Agent, Windows Task Scheduler or cron, and email the HTML report or post it to Teams.
- **Power BI.** The CSVs load directly, or point Power BI at the DuckDB file or a Parquet export.

## Layout

```
mock_server/     generate.py (fictional data), server.py (Kinetic-style REST mock)
epicor_toolkit/  client.py, extract.py, reports.py, html_report.py, cli.py
sql/             staging/, reports/, guards/
tests/           client, filters, extract (full + incremental), report values
```

## Tests

```bash
python -m pytest
```

40 tests in about seven seconds. They cover paging at several page sizes, retry and backoff behavior, auth failures, OData filter parsing, full and incremental loads (including a corrected row arriving late), and the report numbers themselves: OTD and efficiency are recomputed independently in Python from the raw data and compared, and each planted problem above is checked to show up where it should.

Built with Python 3.11+, DuckDB and requests.

---

Part of the portfolio of Nicholas Kimber, systems analyst and Power BI developer: [project write-up](https://nicholas-bi.github.io/portfolio-site/projects/epicor-toolkit.html) · [portfolio site](https://nicholas-bi.github.io/portfolio-site/).

## License

MIT. See [LICENSE](LICENSE).

## Author

Built by Nicholas Kimber, systems analyst and Power BI developer. More projects and my resume are on my [portfolio site](https://nicholas-bi.github.io/portfolio-site/), and I'm on [LinkedIn](https://www.linkedin.com/in/nicholas-kimber-12b73a276).
