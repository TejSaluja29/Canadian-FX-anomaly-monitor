"""Orchestrate validated ingestion, dbt candidate models, and atomic publication."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import duckdb
from filelock import FileLock

from src import ingest

ROOT = Path(__file__).resolve().parents[1]
DBT = ROOT / "dbt"


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def validate_records(records, start: dt.date, end: dt.date) -> None:
    seen = set()
    for sid, day, value in records:
        key = (sid, day)
        if sid not in ingest.SERIES or not start <= day <= end:
            raise ValueError(f"Unexpected series/date: {key}")
        if value is None or not math.isfinite(value) or (ingest.SERIES[sid].positive and value <= 0):
            raise ValueError(f"Invalid source value: {key}")
        if key in seen:
            raise ValueError(f"Duplicate source key in batch: {key}")
        seen.add(key)


def load_raw(db_path: Path, start: dt.date | None, end: dt.date) -> dict:
    """Fetch before opening a write transaction; keep raw writes repeat-safe."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(db_path)) as con:
        ingest.init_db(con)
        prior = dict(con.execute("SELECT series_id, max(observation_date) FROM raw_observation GROUP BY 1").fetchall())
    starts = {}
    for sid, spec in ingest.SERIES.items():
        floor = ingest.INITIAL_START.replace(day=1) if spec.frequency == "Monthly" else ingest.INITIAL_START
        starts[sid] = start if start is not None else (
            max(floor, prior[sid] - dt.timedelta(days=spec.overlap_days)) if sid in prior else floor)
    begin = min(starts.values())
    if begin > end:
        raise ValueError("start-date must be on or before end-date")
    records = []
    for sid, series_start in starts.items():
        if series_start > end:
            raise ValueError(f"start-date is after end-date for {sid}")
        batch = ingest.fetch_series(sid, series_start, end)
        if any(row[0] != sid for row in batch):
            raise ValueError(f"Unexpected series returned for {sid}")
        validate_records(batch, series_start, end)
        if start is None and sid not in prior:
            # Initial history must reach the expected starting period, not just
            # contain a recent observation. Explicit partial backfills are exempt.
            spec = ingest.SERIES[sid]
            tolerance = {"Monthly": 31, "Weekly": 14}.get(spec.frequency, 7)
            if not batch or min(row[1] for row in batch) > series_start + dt.timedelta(days=tolerance):
                raise ValueError(f"Incomplete initial historical coverage for {sid}")
        records.extend(batch)
    with duckdb.connect(str(db_path)) as con:
        con.execute("BEGIN TRANSACTION")
        try:
            if records:
                now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
                con.executemany(
                    """INSERT INTO raw_observation VALUES (?, ?, ?, ?)
                       ON CONFLICT(series_id, observation_date) DO UPDATE SET
                       source_value=excluded.source_value, ingested_at=excluded.ingested_at""",
                    [(*row, now) for row in records],
                )
            checks = ingest.run_checks(con)
            counts = dict(con.execute("SELECT series_id, count(*) FROM raw_observation GROUP BY 1").fetchall())
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    return {"requested_start": begin.isoformat(), "requested_end": end.isoformat(),
            "series_requested_starts": {sid: day.isoformat() for sid, day in starts.items()},
            "received_rows": len(records), "series_rows": counts,
            "raw_quality_checks_passed": len(checks)}


class DbtBuildError(RuntimeError):
    def __init__(self, counts: dict, artifact_dir: Path):
        self.counts = counts
        super().__init__(f"dbt build failed or non-passing tests: {counts}; see {artifact_dir / 'dbt-output.txt'}")


def build_models(db_path: Path, artifact_dir: Path) -> dict:
    """Execute dbt in an isolated process after releasing the DuckDB connection."""
    artifact_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(FX_DUCKDB_PATH=db_path.resolve().as_posix(), DBT_SEND_ANONYMOUS_USAGE_STATS="false", PYTHONUTF8="1")
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        executable = executable.with_name("python.exe")
    command = [
        str(executable), "-c",
        "from dbt.cli.main import dbtRunner; import sys; r=dbtRunner().invoke(sys.argv[1:]); sys.exit(0 if r.success else 1)",
        "build", "--project-dir", str(DBT), "--profiles-dir", str(DBT),
        "--target-path", str(artifact_dir / "target"), "--log-path", str(artifact_dir),
        "--no-use-colors",
    ]
    with (artifact_dir / "dbt-output.txt").open("w", encoding="utf-8") as out:
        result = subprocess.run(command, cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    report_path = artifact_dir / "target" / "run_results.json"
    counts: dict[str, int] = {}
    if report_path.exists():
        result_data = json.loads(report_path.read_text(encoding="utf-8"))
        for node in result_data["results"]:
            if node["unique_id"].startswith("test."):
                status = node["status"]
                counts[status] = counts.get(status, 0) + 1
    if result.returncode or not counts or set(counts) != {"pass"}:
        raise DbtBuildError(counts, artifact_dir)
    return {"dbt_tests": counts}


def publish(db_path: Path) -> dict:
    """Replace only the stable serving rows after all candidate tests pass."""
    with duckdb.connect(str(db_path)) as con:
        con.execute("BEGIN TRANSACTION")
        try:
            con.execute("DELETE FROM main.fact_fx_daily")
            con.execute("DELETE FROM main.dim_date")
            con.execute("""INSERT INTO main.dim_date
                         SELECT observation_date, calendar_year, calendar_month, calendar_quarter, day_of_week
                         FROM analytics_build.dim_date""")
            con.execute("""INSERT INTO main.fact_fx_daily
                         SELECT series_id, observation_date, source_value, daily_change, percent_change,
                                rolling_mean_30, rolling_stddev_30, anomaly_flag
                         FROM analytics_build.fact_fx_daily""")
            for table in ("fact_market_observation", "fact_currency_risk", "fact_economic_context"):
                con.execute(f"CREATE OR REPLACE TABLE main.{table} AS SELECT * FROM analytics_build.{table}")
            counts = dict(con.execute("SELECT series_id, count(*) FROM main.fact_fx_daily GROUP BY 1").fetchall())
            market_counts = dict(con.execute("SELECT series_id, count(*) FROM main.fact_market_observation GROUP BY 1").fetchall())
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    return {"published_rows": counts, "market_published_rows": market_counts}


def run_pipeline(db_path: Path, log_dir: Path, start: dt.date | None, end: dt.date) -> dict:
    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]
    log_dir.mkdir(parents=True, exist_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    summary = {"run_id": run_id, "started_at": utc_now(), "database": str(db_path), "status": "failed"}
    clock = time.monotonic()
    stage = "lock"
    stage_started = clock
    summary["stage_seconds"] = {}
    try:
        with FileLock(str(db_path) + ".pipeline.lock", timeout=0):
            summary["stage_seconds"]["lock"] = round(time.monotonic() - stage_started, 3)
            stage, stage_started = "ingestion", time.monotonic()
            summary.update(load_raw(db_path, start, end))
            summary["stage_seconds"][stage] = round(time.monotonic() - stage_started, 3)
            stage, stage_started = "dbt", time.monotonic()
            summary.update(build_models(db_path, log_dir / run_id))
            summary["stage_seconds"][stage] = round(time.monotonic() - stage_started, 3)
            stage, stage_started = "publish", time.monotonic()
            summary.update(publish(db_path))
            summary["stage_seconds"][stage] = round(time.monotonic() - stage_started, 3)
            summary["status"] = "success"
    except Exception as exc:
        summary["failed_stage"] = stage
        summary["stage_seconds"][stage] = round(time.monotonic() - stage_started, 3)
        if isinstance(exc, DbtBuildError):
            summary["dbt_tests"] = exc.counts
        summary["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        summary.update(finished_at=utc_now(), duration_seconds=round(time.monotonic() - clock, 3))
        # Per-run JSON lives beside dbt's logs; survives failures and later runs.
        run_dir = log_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(summary, indent=2))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", type=dt.date.fromisoformat)
    parser.add_argument("--end-date", type=dt.date.fromisoformat, default=dt.date.today())
    parser.add_argument("--db-path", type=Path, default=Path(os.environ.get("FX_DUCKDB_PATH", ROOT / "data" / "canada_fx.duckdb")))
    parser.add_argument("--log-dir", type=Path, default=ROOT / "logs")
    args = parser.parse_args()
    run_pipeline(args.db_path.resolve(), args.log_dir.resolve(), args.start_date, args.end_date)


if __name__ == "__main__":
    main()

