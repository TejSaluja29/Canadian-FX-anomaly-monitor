# Canada FX Anomaly Monitor

A local data engineering and analytics project that tracks USD/CAD exchange rates, identifies unusual daily moves, and explores historical FX behavior under different Bank of Canada policy-rate levels.

The project combines Python, DuckDB, dbt, SQL, automated tests, GitHub Actions, and Power BI.

## Architecture

```text
Bank of Canada Valet API
          |
          v
Python ingestion (incremental upserts + source checks)
          |
          v
DuckDB raw observations
          |
          v
dbt staging -> intermediate -> candidate fact/dimension models
          |
          v
dbt tests -> transactional publication to stable serving tables
          |
          v
Python / pandas -> Power BI Desktop
```

The pipeline retains the previous published fact and date tables if a candidate build or test fails. Each run writes a persistent execution summary and dbt artifacts.

## Dashboard

Open [FX - Dashboard.pbix](powerbi/FX%20-%20Dashboard.pbix) in Power BI Desktop.

| Page | Purpose |
| --- | --- |
| FX Overview | Exchange-rate trends, period performance, recent volatility and flagged days. |
| Daily Move Review | Unusual returns, their recent baseline and flagged-event severity. |
| Historical Patterns | Return distributions, monthly averages, annual volatility and flag counts. |
| Policy Rate Context | Overnight target history and absolute FX moves at different target levels. |

## Data and methodology

The public [Bank of Canada Valet API](https://www.bankofcanada.ca/valet/docs/) supplies:

- `FXUSDCAD`: indicative daily average exchange rate, in CAD per USD.
- `V39079`: overnight policy rate target, in percent.

A seven-calendar-day incremental overlap and composite-key upserts support repeat runs and recent source revisions. SQL computes daily percentage returns and flags absolute deviations greater than three sample standard deviations from the preceding 30 observed returns. The current return is excluded from its baseline.

## Project structure

```text
src/ingest.py                # API extraction and raw quality checks
src/pipeline.py              # Pipeline orchestration and publication
src/explain_plans.py         # DuckDB execution-plan analysis
src/github_snapshot.py       # Restore a successful workflow snapshot
.github/workflows/           # GitHub Actions CI and daily refresh
sql/warehouse.sql            # Stable serving schema
sql/transform.sql            # Original SQL reference for comparison
dbt/                         # Models, sources, tests and configuration
tests/                       # Python unit and integration tests
docs/query_plan.md           # Execution-plan findings
powerbi/                     # PBIX report, import query and theme
requirements.txt             # Python dependencies
```

Generated databases, logs and dbt artifacts are excluded from version control.

## Getting started

Requires Python 3.12, internet access for ingestion, and Power BI Desktop to view the report.

From the project root (PowerShell):

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m src.pipeline
.\.venv\Scripts\python.exe -m pytest -q
```

The initial run backfills from January 3, 2017. Subsequent runs use the overlapping incremental range. The earlier `python -m src.ingest` entry point also invokes the full pipeline.

### GitHub Actions

The [FX pipeline workflow](.github/workflows/fx-pipeline.yml) is configured for daily execution at 7:17 PM Toronto time. It also runs on pushes, pull requests and manual dispatches. Every run executes the offline Python/integration tests. Only non-PR runs on the repository's default branch restore and publish live data.

1. A GitHub-hosted runner checks out the project, installs dependencies and tests the code.
2. It restores the most recent available successful default-branch warehouse artifact (searching the latest 30 successful runs). If none exists, the pipeline backfills from January 3, 2017.
3. The pipeline fetches overlapping observations, builds and tests dbt models, then transactionally publishes validated data.
4. Successful runs upload the DuckDB file as the `fx-warehouse` artifact. Run summaries and dbt diagnostics are uploaded separately as `fx-run-diagnostics`, including pipeline failures. Both have 30-day retention.

The database is not committed to Git. Artifacts provide short-term state between ephemeral runners, not a permanent cloud database. API or download errors fail the workflow instead of being treated as an initial backfill. The workflow uses read-only repository permissions and GitHub's built-in token; no additional credentials are needed.

Once the workflow is pushed to the default branch of a GitHub repository with Actions enabled, inspect **Actions > FX pipeline** to view runs, or select **Run workflow** to trigger a refresh. Scheduled tasks on your own computer are not required. Scheduled runs may be delayed, and public repositories may have inactive schedules disabled by GitHub after 60 days of no repository activity.

For SQL plan analysis, run:

```powershell
.\.venv\Scripts\python.exe -m src.explain_plans
```

### Validation

In the December 11, 2026 release check, the live pipeline published 5,058 observations and passed five raw checks and all 16 dbt data tests. All 14 original Python tests passed. After adding GitHub Actions snapshot handling, the expanded 20-test suite passed locally. Two isolated replays matched every pre-refactor fact and date row; the FX screening results remained unchanged.

The Power BI Desktop report was refreshed and saved on December 11, 2026. All four pages rendered successfully, and the full-range report matched the warehouse: latest USD/CAD of 1.4378 (December 10), 2,449 evaluated FX days and 30 flagged days.

### Refresh Power BI

Use the local pipeline to refresh the local database, or download the `fx-warehouse` artifact from a successful GitHub Actions run and extract `canada_fx.duckdb` into the local `data/` folder (close any database connections first). Set Python scripting to an environment with DuckDB and pandas. In Transform data, update the existing Python source path to the local `data/canada_fx.duckdb`; `powerbi/query.py` contains the equivalent query. Apply and refresh after a successful pipeline run. GitHub Actions refreshes the downloadable warehouse, not the PBIX on your computer.

## Scope

A local analytical portfolio project, not a real-time trading platform or forecasting model. The exchange rate is an indicative daily average. Anomaly flags identify observations for further investigation. Policy-rate comparisons describe associations, not causal effects.

Source: [Bank of Canada exchange rates](https://www.bankofcanada.ca/rates/exchange/) and [Valet API](https://www.bankofcanada.ca/valet/).
