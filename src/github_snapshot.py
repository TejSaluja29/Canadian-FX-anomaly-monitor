"""Restore the latest successful default-branch GitHub Actions warehouse snapshot."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

import duckdb

from src.pipeline import ROOT

WORKFLOW = "fx-pipeline.yml"
ARTIFACT = "fx-warehouse"
FILENAME = "canada_fx.duckdb"


def gh_json(*args: str) -> dict:
    completed = subprocess.run(
        ["gh", "api", "--method", "GET", *args],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return json.loads(completed.stdout)


def find_snapshot(repository: str, branch: str, current_run: str = "") -> int | None:
    """Look only at completed, successful, trusted default-branch pipeline runs."""
    runs = gh_json(
        f"repos/{repository}/actions/workflows/{WORKFLOW}/runs",
        "-f", f"branch={branch}", "-f", "status=success",
        "-f", "exclude_pull_requests=true", "-f", "per_page=30",
    )["workflow_runs"]
    for run in runs:
        run_id = run["id"]
        if (str(run_id) == current_run or run["head_branch"] != branch
                or run["event"] not in {"schedule", "workflow_dispatch", "push"}
                or run["status"] != "completed" or run["conclusion"] != "success"):
            continue
        artifacts = gh_json(
            f"repos/{repository}/actions/runs/{run_id}/artifacts",
            "-f", "name=" + ARTIFACT, "-f", "per_page=100",
        )["artifacts"]
        if any(a["name"] == ARTIFACT and not a["expired"] for a in artifacts):
            return run_id
    return None


def restore_snapshot(repository: str, branch: str, destination: Path,
                     current_run: str = "") -> int | None:
    if destination.exists():
        raise FileExistsError(f"Refusing to replace an existing database: {destination}")
    run_id = find_snapshot(repository, branch, current_run)
    if run_id is None:
        print("No available successful snapshot. Pipeline will perform its initial backfill.")
        return None
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fx-restore-", dir=destination.parent) as directory:
        subprocess.run([
            "gh", "run", "download", str(run_id), "--repo", repository,
            "--name", ARTIFACT, "--dir", directory,
        ], check=True)
        candidate = Path(directory) / FILENAME
        if not candidate.is_file() or candidate.stat().st_size == 0:
            raise RuntimeError(f"Snapshot from run {run_id} does not contain {FILENAME}")
        # Reject malformed or incomplete snapshots. Do not silently backfill on
        # an API, download, or validation error.
        with duckdb.connect(str(candidate), read_only=True) as connection:
            raw = connection.execute("SELECT count(*) FROM main.raw_observation").fetchone()[0]
            expanded = connection.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='main' AND table_name='fact_market_observation'").fetchone()[0]
            fact_table = "fact_market_observation" if expanded else "fact_fx_daily"
            facts = connection.execute(f"SELECT count(*) FROM main.{fact_table}").fetchone()[0]
            if raw == 0 or raw != facts:
                raise RuntimeError(f"Snapshot from run {run_id} has inconsistent serving rows")
            if expanded:
                legacy_raw = connection.execute("SELECT count(*) FROM main.raw_observation WHERE series_id IN ('FXUSDCAD','V39079')").fetchone()[0]
                legacy_facts = connection.execute("SELECT count(*) FROM main.fact_fx_daily").fetchone()[0]
                fx_raw = connection.execute("SELECT count(*) FROM main.fact_market_observation WHERE category='fx'").fetchone()[0]
                fx_risk = connection.execute("SELECT count(*) FROM main.fact_currency_risk").fetchone()[0]
                context = connection.execute("SELECT count(*) FROM main.fact_economic_context").fetchone()[0]
                usd = connection.execute("SELECT count(*) FROM main.fact_fx_daily WHERE series_id='FXUSDCAD'").fetchone()[0]
                if legacy_raw == 0 or legacy_raw != legacy_facts or fx_raw != fx_risk or context != usd:
                    raise RuntimeError(f"Snapshot from run {run_id} has inconsistent analytical serving rows")
            connection.execute("SELECT count(*) FROM main.dim_date").fetchone()
            connection.execute("SELECT count(*) FROM main.dim_series").fetchone()
        candidate.replace(destination)
    print(f"Restored warehouse from successful GitHub Actions run {run_id}.")
    return run_id


if __name__ == "__main__":
    restore_snapshot(
        os.environ["GITHUB_REPOSITORY"], os.environ["DEFAULT_BRANCH"],
        ROOT / "data" / FILENAME, os.environ.get("GITHUB_RUN_ID", ""),
    )
