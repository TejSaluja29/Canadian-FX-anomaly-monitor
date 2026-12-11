# DuckDB query-plan analysis

Run from the project root after a successful pipeline build:

```powershell
.\.venv\Scripts\python.exe -m src.explain_plans
```

The script executes two read-only EXPLAIN ANALYZE queries. The first is a representative FX-only reporting join, rather than the full two-series Power BI import. The second examines the rolling-return transformation through the dbt intermediate views.

## Observations

Measured on December 11, 2026 using DuckDB 2.0.1 on a temporary copy of the warehouse with the same candidate SQL models. The snapshot contained 5,058 fact rows, 2,480 FX observations and 2,581 distinct dates. These are single-run timings, not benchmarks. After live dbt publication, the same script ran successfully against the working database, returning 2,480 rows for each query (0.0281 s and 0.0213 s respectively).

| Query | Output rows | Observed total time |
| --- | ---: | ---: |
| FX serving join | 2,480 | 0.0104 s |
| FX rolling transformation | 2,480 | 0.0145 s |

### Reporting join

- The fact scan applies the FX series filter and reads 2,480 rows. A sequential scan is appropriate for this small analytical relation.
- The series dimension uses an index scan on its key, returning one matching series; the date dimension is scanned, returning 2,581 rows.
- Two inner hash joins match series and observation dates. Each produces 2,480 rows, which confirms the dimensions do not multiply the fact grain.
- The ORDER BY operator sorts by observation date. The final projection returns requested columns.

### Rolling transformation

- A filtered raw observation scan supplies 2,480 FX rows.
- The first window operator computes LAG within series ordered by observation date.
- Projections calculate the arithmetic change and return.
- The second window operator computes AVG, STDDEV_SAMP and COUNT over the same previous-30-row frame. Its observed operator time was 10 ms.
- Both window stages retain one output row per observation. The series predicate is pushed into the raw scan; no unrelated policy rows are required for this FX-only query.

## Interpretation

The engine chooses physical execution operators such as scans, hash joins and windows. EXPLAIN shows a plan without measuring actual execution; EXPLAIN ANALYZE executes it and reports observed cardinalities and timing.

At this data volume, there is no demonstrated need for additional indexes or performance tuning. If the dataset grew substantially, compare actual scan counts, join cardinalities, memory and runtime using controlled repeated runs. Keep the ordering and partitioning needed for return correctness; do not optimize away the historical baseline. Timings differ by environment, cache and data volume.
