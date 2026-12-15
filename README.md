# Canada FX Market Intelligence

A Canadian FX market intelligence project that tracks exchange rates, identifies unusual daily moves, and explores currency performance and economic conditions using Bank of Canada data. The Power BI report supports standardized monitoring. A Streamlit workbench adds currency exposure, scenario analysis, market briefings and a Gemini research assistant for business users.

The project combines Python, DuckDB, dbt, SQL, automated tests, GitHub Actions, Power BI, Streamlit and the Gemini API.

[Live Streamlit app](https://canadian-fx-intelligence.streamlit.app/) | [Pipeline runs](https://github.com/TejSaluja29/Canadian-FX-anomaly-monitor/actions/workflows/fx-pipeline.yml)

## Project highlights

| Metric | Verified result |
| --- | ---: |
| Market observations in the Phase 1 validation snapshot | 28,769 across 14 data series |
| FX observations across six currency pairs | 14,886 rows, including 14,700 eligible screenings |
| Unusual FX moves flagged | 201 |
| Final hybrid analyst strict regression accuracy | 74/75 (98.7%) |
| Evidence grounding across applicable regression requests | 54/55 (98.2%) |
| Regression responses completed without a Gemini request | 60/75 (80%) |

The AI results measure the combined warehouse and Gemini service, not Gemini alone. The initial unseen holdout achieved 19/25 (76%) before subsequent fixes. See the [hybrid analyst evaluation](#hybrid-analyst-evaluation-december-15-2026) for details and limitations.

## Architecture

```text
GitHub Actions (daily schedule, push or manual run)
  |
  +-- Restore previous successful warehouse artifact
  |
  +-- Bank of Canada Valet API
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
      GitHub Actions artifact (fx-warehouse)
        |
        +-- Manual download -> Power BI Desktop
        |
        +-- Automatic artifact sync -> Streamlit Community Cloud
                                       |
                                       +-- Exposure and scenario calculations
                                       +-- Verified warehouse answers
                                       +-- Selected evidence -> Gemini commentary
```

The same pipeline also runs locally for Power BI refreshes. The pipeline retains the previous published fact and date tables if a candidate build or test fails. Each run writes an execution summary and dbt artifacts. Only successful, validated warehouse snapshots are published for Streamlit.

## Dashboard

Open [FX - Dashboard.pbix](powerbi/FX%20-%20Dashboard.pbix) in Power BI Desktop.

| Page | Purpose |
| --- | --- |
| FX Overview | Exchange-rate trends, period performance, recent volatility and flagged days. |
| Daily Move Review | Unusual returns, their recent baseline and flagged-event severity. |
| Historical Patterns | Return distributions, monthly averages, annual volatility and flag counts. |
| Policy Rate Context | Overnight target history and absolute FX moves at different target levels. |

### FX Overview
![FX Overview](docs/screenshots/fx-overview.png)

### Daily Move Review
![Daily Move Review](docs/screenshots/daily-move-review.png)

### Historical Patterns
![Historical Patterns](docs/screenshots/historical-patterns.png)

### Policy Rate Context
![Policy Rate Context](docs/screenshots/policy-rate-context.png)

## Streamlit workbench

Open the [live workbench](https://canadian-fx-intelligence.streamlit.app/) in your browser. No local installation is needed to explore the hosted app.

| Page | Purpose |
| --- | --- |
| Exposure book | Enter hypothetical payables and receivables, compare CAD values with budget or historical rates, apply independent currency shocks, and export a CSV. |
| Market briefing | Explain currency moves and their business impact using validated FX data, selected exposures and economic context. Gemini generates the narrative. |
| AI Analyst | Have a natural conversation, ask follow-up questions using recent session context, and research bounded warehouse evidence and optional hypothetical exposures. |

<!--
### Exposure book
![Exposure book](docs/screenshots/exposure-book.png)

### Market briefing
![Market briefing](docs/screenshots/market-briefing.png)

### AI Analyst
![AI Analyst](docs/screenshots/ai-analyst.png)
-->

Numerical calculations run in Python using Decimal arithmetic and published DuckDB facts. The AI Analyst uses a hybrid research service: high-confidence rate, return, indicator and exposure requests receive directly verified warehouse answers without an API call; open-ended interpretations and conversation use Gemini with question-specific evidence. Gemini receives selected evidence, not database credentials or SQL execution access. Financial analysis must cite known evidence identifiers, constrained by the structured response schema. Validated reference tokens are replaced by Python with warehouse figures; independently typed digits are rejected except for known bond maturity labels. Invalid responses and transient connection/service failures have bounded recovery attempts, and the briefing retains a deterministic fallback. The interface labels warehouse-calculated responses separately from Gemini responses. Citation validation is not a guarantee of semantic accuracy. The analyst retains up to six recent conversation turns as context, treats current evidence as authoritative, and excludes previous exposure-bearing turns when exposure sharing is disabled.

## Data and methodology

The public [Bank of Canada Valet API](https://www.bankofcanada.ca/valet/docs/) supplies 14 series:

- `FXUSDCAD`: indicative daily average exchange rate, in CAD per USD.
- `V39079`: overnight policy rate target, in percent.
- `FXEURCAD`, `FXGBPCAD`, `FXJPYCAD`, `FXAUDCAD`, `FXMXNCAD`: additional CAD-quoted daily FX rates.
- `CEER_BROADN`, `CEER_BROADN_XUS`: daily nominal Canadian effective exchange rate indexes (total and excluding USD).
- `BD.CDN.2YR.DQ.YLD`, `BD.CDN.10YR.DQ.YLD`: Canadian benchmark government bond yields, in percent.
- `W.BCPI`, `W.ENER`: weekly commodity and energy price indexes.
- `INFLATION_CPITOTAL_NSA_YY`: monthly headline CPI inflation, already expressed as year-over-year percent change.

Incremental loading uses a separate watermark for each series. Daily series use a seven-day overlap, weekly indexes 120 days and monthly inflation 400 days to capture recent revisions. Missing series backfill independently. Composite-key upserts support repeat runs. Freshness thresholds are 7, 21 and 75 calendar days respectively. SQL computes FX percentage returns and flags absolute deviations greater than three sample standard deviations from the preceding 30 observed returns. The current return is excluded from its baseline.

The expanded published tables are `fact_market_observation` (native observation frequency and units), `fact_currency_risk` (six FX pairs, rolling risk and 5/21-observation returns), and `fact_economic_context` (same-date USD/CAD, policy rate, yields and effective exchange rates). Rates and inflation use percentage-point changes, not price returns. The existing `fact_fx_daily` and `dim_date` preserve the original two-series report contract. All serving tables are published in one transaction following successful tests.

Weekly and monthly observations stay at their source frequency. Historical comparisons use the latest available revised observations, not historical release vintages. No forward-looking event analysis or causal claims are made.

## Project structure

```text
app.py                       # Streamlit UI
.streamlit/config.toml       # Streamlit theme and server settings
src/workbench.py             # Read-only analytical queries, exposure and evidence
src/gemini.py                # Conversational and briefing Gemini response validation
src/analyst.py               # Question routing, deterministic analytics and evidence selection
src/evaluate_ai.py           # Rate-limited live AI benchmark and fixed rubrics
src/workbench_sync.py        # Optional GitHub warehouse artifact synchronization
src/ingest.py                # API extraction and raw quality checks
src/series_catalog.py        # Series definitions, units, frequency and revision windows
src/pipeline.py              # Pipeline orchestration and publication
src/explain_plans.py         # DuckDB execution-plan analysis
src/github_snapshot.py       # Restore a successful workflow snapshot
.github/workflows/           # GitHub Actions CI and daily refresh
sql/warehouse.sql            # Stable serving schema
sql/transform.sql            # Original SQL reference for comparison
dbt/                         # Models, sources, tests and configuration
tests/                       # Python unit and integration tests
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

The initial run backfills from January 3, 2017 (January 1 for monthly series). Subsequent runs use individual overlapping incremental ranges. The earlier `python -m src.ingest` entry point also invokes the full pipeline.

### Run the workbench

Add your Gemini key to the root .env file (see .env.example). It is excluded from Git. The app also works without a key for exposure analysis and deterministic market commentary.

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
```

Open http://localhost:8501. The default database is data/canada_fx.duckdb. To use a different validated snapshot, set FX_DUCKDB_PATH. Exposure entries are session-local, not stored in the warehouse. Do not enter confidential data. User-entered exposure amounts are sent to Gemini only when the explicit exposure-sharing checkbox is enabled. Questions, selected evidence and bounded recent conversational context are sent to the Google API on generation. Prior numeric answers are redacted from context; exposure-bearing turns are excluded when sharing is off. Model selection is configurable through GEMINI_MODEL (default gemini-3.5-flash-lite).

The briefing is generated on demand and cached per session by primary/fallback model, selected currency and the actual evidence payload. Unchanged page reruns reuse the response, while changing the facts or included exposures generates a new briefing. Failed generations remain cached until Regenerate briefing is selected, preventing repeated failed API requests. An alternate Gemini model (default gemini-3.1-flash-lite, configurable with GEMINI_FALLBACK_MODEL) handles transient service errors or failed validation repair, with a maximum of three requests per answer and actual model attribution in the UI. Quota or authentication failures do not trigger a model switch. Set the fallback variable to an empty value to disable it.

### GitHub Actions

The [FX pipeline workflow](.github/workflows/fx-pipeline.yml) is configured for daily execution at 7:17 PM Toronto time. It also runs on pushes, pull requests and manual dispatches. Every run executes the offline Python/integration tests. Only non-PR runs on the repository's default branch restore and publish live data.

1. A GitHub-hosted runner checks out the project, installs dependencies and tests the code.
2. It restores the most recent available successful default-branch warehouse artifact (searching the latest 30 successful runs). If none exists, the pipeline backfills from January 2017. Earlier two-series snapshots are supported during migration.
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

In the Phase 1 expansion check, the live Valet backfill produced 28,769 observations across 14 series. All five raw checks, 27 dbt tests and 27 Python tests passed. The original 5,058 published Power BI fact rows matched exactly; the updated legacy fact contains 5,060 rows and still has 30 USD/CAD flags. The expanded currency-risk fact contains 14,886 rows and the economic-context fact contains 2,481 rows. A local incremental replay of 116 captured source records preserved every published market value (excluding ingestion timestamps), with no duplicates. On December 15, 2026, [GitHub Actions run #7](https://github.com/TejSaluja29/Canadian-FX-anomaly-monitor/actions/runs/49478465658) completed successfully and published the expanded warehouse and diagnostics artifacts.

The December 14 workbench validation passed all 42 Python tests, including 15 workbench tests. Live Gemini briefing and synthetic exposure research requests returned validated source identifiers. On December 15, Streamlit Community Cloud deployment and initial warehouse artifact retrieval were verified by opening the hosted workbench, which displayed December 14 Bank of Canada observations.

The follow-up AI Analyst fix passed all 18 workbench tests, including numeric reference rendering, single-retry behavior, and chat history persistence. The indicator inventory returned all eight warehouse indicators in the running app; a live Gemini research query also returned verified USD/CAD figures.

A separate resume verification queried the actual warehouse: 28,769 raw and 28,769 published market observations, zero duplicate series/date keys, and exact reconciliation of all source values. The 14,886 FX rows contain 14,700 eligible statistical screenings and 201 flags. All 45 Python tests passed before the subsequent service-unavailability fix. Its two new tests and modified Streamlit navigation test also passed in targeted runs. Temporary Gemini server failures receive one retry; exposure presets provide a locally calculated result without requiring external AI or exposure sharing.

After observing intermittent upstream HTTP 503 and model-validation failures, the alternate-model routing and exposure-summary reference payload passed six targeted tests. A live Streamlit exposure summary returned a verified Gemini 3.1 Flash Lite response with the correct CAD cash-flow and scenario values. These checks are not a statistical evaluation of model accuracy.

### AI evaluation (December 14, 2026)

The conversational analyst passed a 51-test Python suite. A separate live benchmark evaluated 50 fixed research questions using the December 11 warehouse snapshot and a fictional three-position exposure book. The primary Gemini model was 3.5 Flash Lite, with 3.1 Flash Lite as fallback. The benchmark used the production API wrapper, with all requests and retries paced below the configured quota. Each successful response was reviewed against a prewritten answer key; missing details, failures and wrong-currency answers were counted as incorrect. No personal exposure data was used.

| Baseline metric (prompt v5) | Measured result |
| --- | ---: |
| Completed validated responses | 44/50 (88%) |
| Fully correct responses under the strict rubric | 38/50 (76%) |
| Correct numerical values, including two spelled-out values | 23/29 (79.3%) |
| Required values rendered through verified reference tokens | 21/29 (72.4%) |
| Relevant, evidence-supported answers among completed evidence-dependent requests | 30/32 (93.8%) |
| Relevant, evidence-supported answers across all evidence-dependent requests | 30/38 (78.9%) |
| Appropriate abstentions on unsupported requests | 10/10 (100%) |

The 50 questions covered FX figures (13/15 fully correct), interpretation (5/10), exposure analysis (5/10), economic indicators (5/5) and unsupported requests (10/10). There were 73 API attempts, including nine upstream HTTP 503 responses. Median API time per completed scenario, excluding intentional pacing, was 8.15 seconds. Six scenarios could not return a validated response, four were incomplete and two used the wrong currency. The source checks, reference validation and manual rubric review measure different things; none constitutes a general guarantee of accuracy.

The two wrong-currency cases revealed that changing the dropdown could incorrectly redirect a conversational follow-up. Prompt v6 adds explicit prior-currency resolution and rejects mismatched FX sources. Both cases passed a separate live regression run, and all 25 workbench tests passed after the change. The full 50-case baseline is preserved unchanged; the complete benchmark has not been repeated on v6.

Reproduce the evaluation locally with an API key and the validated warehouse. The first command displays the test rubrics without making API requests. The second consumes live Gemini quota and saves responses, timing and automatic coverage checks to an ignored log. Choose a new output filename for each run.

```powershell
.\.venv\Scripts\python.exe -m src.evaluate_ai --dry-run
.\.venv\Scripts\python.exe -m src.evaluate_ai --output logs/ai-evaluation-new.json --rpm 11
.\.venv\Scripts\python.exe -m src.evaluate_ai --cases 22 23 --output logs/ai-followup-new.json --rpm 10
```

The fixed baseline, assistant-performed per-case review and regression results are stored locally under `logs/`; their filenames begin with `ai-evaluation-20261214`. The scripted checks do not automatically grade qualitative correctness. Review each answer against its rubric before reporting accuracy.

### Hybrid analyst evaluation (December 15, 2026)

The original 50 cases were repeated unchanged through the hybrid research service. A second set of 25 questions used new wording, different selected currencies, multi-source interpretations and a different fictional book. The first-run holdout was not used to tune the initial hybrid implementation. Both sets use the same December 11 warehouse snapshot and fixed rubrics; the assistant reviewed each response, including model explanations and local answers. Failed or incomplete answers count as incorrect.

| First hybrid run (v7) | Original regression (50) | First holdout (25) | Combined (75) |
| --- | ---: | ---: | ---: |
| Strict full-rubric accuracy | 49/50 (98%) | 19/25 (76%) | 68/75 (90.7%) |
| Completed responses | 49/50 | 24/25 | 73/75 (97.3%) |
| Required numerical values and references | 29/29 | 12/14 | 41/43 (95.3%) |
| Evidence-supported among completed evidence-dependent requests | 38/38 | 15/16 | 53/54 (98.1%) |
| Appropriate abstention | 10/10 | 4/4 | 14/14 (100%) |

The initial 75-case run returned 51 warehouse-calculated responses, eight local capability responses and 14 Gemini responses; two failed. The 20 actual HTTP attempts included three upstream HTTP 503s and a transport timeout. The original accuracy rose from 38/50 to 49/50, but the first holdout revealed incomplete explanations and an indicator-selection error. This is an end-to-end hybrid system comparison, not a claim about raw Gemini model accuracy. The separate holdout score is preserved rather than overwritten by later retesting.

After the v8 fixes, all 75 known questions were evaluated again as a regression set. Fifty of 50 original scenarios and 24 of 25 repeated holdout scenarios met the full rubric (74/75, 98.7%). The first holdout above remains the actual pre-fix generalization check; the repeated set is not unseen.

| Final v8 regression metric | Result |
| --- | ---: |
| Strict full-rubric accuracy | 74/75 (98.7%) |
| Completed validated answers | 74/75 (98.7%) |
| Required exact figures and verified references | 42/43 (97.7%) |
| Evidence grounding among all applicable requests | 54/55 (98.2%) |
| Evidence grounding among completed applicable requests | 54/54 (100%) |
| Appropriate abstentions | 14/14 (100%) |
| Responses completed without a Gemini request | 60/75 (80%) |

The sole failed scenario was a two-versus-ten-year bond-yield comparison: an upstream 503 was followed by two invalid fallback responses, and the unsupported numeric text was rejected rather than displayed. The 60 local answers include 52 calculated warehouse answers and eight capability checks; 14 live Gemini responses completed, and one failed. On the unchanged original 50 cases, accuracy rose from 76% to 100% (+24 percentage points), and 43/50 (86%) were resolved locally without an API request. The v8 evaluation recovered from a Windows sharing lock at 54 recorded cases and completed only missing IDs. Recorded API attempt counts exclude any unrecorded requests during interruption. The outputs and per-case reviews are preserved in Git-ignored `logs/ai-evaluation-20261215-hybrid*.json` files.

Software verification: the 61-test full project suite passed for v7. The final workbench suite passed 36 of 37 tests; the remaining briefing-evidence assertion was updated to verify the intentionally narrower evidence scope and passed in its isolated rerun. All 37 final workbench tests were thereby verified across those runs without double-counting. The benchmark ran locally against the production research service. The hosted workbench subsequently loaded its GitHub warehouse successfully; the full AI benchmark was not repeated on Streamlit Cloud.

Run both sets through the same production research service and review their results:

```powershell
.\.venv\Scripts\python.exe -m src.evaluate_ai --suite all --output logs/ai-hybrid-new.json --rpm 11
```

The `--suite baseline` and `--suite holdout` options run the respective sets. `--gemini-only` bypasses the new local routing for a separate assessment of the API wrapper. `--resume` recovers a matching interrupted checkpoint while preserving its recorded results. Logs include recorded HTTP attempts, response provenance and verified-reference coverage, not just a single accuracy score. The exercise is a fixed, assistant-reviewed portfolio benchmark, not an independent production validation.

### Automatic artifact refresh for Streamlit

The [deployed workbench](https://canadian-fx-intelligence.streamlit.app/) retrieves warehouse artifacts from the scheduled GitHub pipeline. To deploy your own instance, set `FX_GITHUB_REPOSITORY` to your GitHub owner/repository, `FX_GITHUB_TOKEN` to a fine-grained token with read-only Actions access for that repository, and `GEMINI_API_KEY` to your Gemini key in Streamlit deployment secrets. For local cloud-sync testing, use the ignored `.env` file. The app checks for the latest successful, non-expired default-branch artifact on opening/reruns, with a five-minute cache. Refresh data bypasses the cache.

The optional cloud mode downloads into a separate ignored data/workbench-cloud.duckdb cache so the working Power BI database is untouched. It validates advertised artifact contents, reconciliation counts and observation dates before replacing the prior downloaded snapshot. It never forwards the GitHub token to the signed artifact storage URL. If the refresh fails, it retains the existing usable local/cloud snapshot and reports the failure. It does not run while the app is closed. The GitHub workflow continues on its own schedule. No GitHub token is needed for the local-only mode.

### Refresh Power BI

Use the local pipeline to refresh the local database, or download the `fx-warehouse` artifact from a successful GitHub Actions run and extract `canada_fx.duckdb` into the local `data/` folder (close any database connections first). Set Python scripting to an environment with DuckDB and pandas. In Transform data, update the existing Python source path to the local `data/canada_fx.duckdb`; `powerbi/query.py` contains the equivalent query. Apply and refresh after a successful pipeline run. GitHub Actions refreshes the downloadable warehouse, not the PBIX on your computer.

## Scope

A deployed analytical portfolio project, not a real-time trading platform or forecasting model. The exchange rate is an indicative daily average. Anomaly flags identify observations for further investigation. Policy-rate comparisons describe associations, not causal effects.

The expanded warehouse, scheduled GitHub Actions pipeline, Power BI report and deployed Streamlit workbench with Gemini integration form the completed portfolio release. A larger independently reviewed AI evaluation and any forecasting/ML model are potential future work, outside the current scope. Keep the local `.env` out of version control and credentials in deployment secrets; `.env.example` documents the configuration.

Source: [Bank of Canada exchange rates](https://www.bankofcanada.ca/rates/exchange/) and [Valet API](https://www.bankofcanada.ca/valet/).
