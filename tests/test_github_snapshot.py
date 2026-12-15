import subprocess
from pathlib import Path

import duckdb
import pytest

from src import github_snapshot as snapshots


def run_row(run_id, event="push", branch="main", status="completed", conclusion="success"):
    return {"id": run_id, "event": event, "head_branch": branch,
            "status": status, "conclusion": conclusion}


def artifact(expired=False, name="fx-warehouse"):
    return {"name": name, "expired": expired}


def test_latest_available_success_is_selected(monkeypatch):
    calls = []

    def api(endpoint, *args):
        calls.append(endpoint)
        if "/workflows/" in endpoint:
            return {"workflow_runs": [run_row(9), run_row(8, event="pull_request"),
                                      run_row(7, branch="feature"), run_row(6, conclusion="failure"),
                                      run_row(5), run_row(4)]}
        return {"artifacts": [artifact(expired=True)] if "/5/" in endpoint else [artifact()]}

    monkeypatch.setattr(snapshots, "gh_json", api)
    assert snapshots.find_snapshot("owner/repo", "main", current_run="9") == 4
    assert calls == ["repos/owner/repo/actions/workflows/fx-pipeline.yml/runs",
                     "repos/owner/repo/actions/runs/5/artifacts",
                     "repos/owner/repo/actions/runs/4/artifacts"]


def test_first_run_does_not_download(monkeypatch, tmp_path):
    monkeypatch.setattr(snapshots, "gh_json", lambda *args: {"workflow_runs": []})
    dest = tmp_path / snapshots.FILENAME
    assert snapshots.restore_snapshot("owner/repo", "main", dest) is None
    assert not dest.exists()


def test_api_failure_is_not_treated_as_first_run(monkeypatch, tmp_path):
    def fail(*args):
        raise subprocess.CalledProcessError(1, "gh")

    monkeypatch.setattr(snapshots, "gh_json", fail)
    with pytest.raises(subprocess.CalledProcessError):
        snapshots.restore_snapshot("owner/repo", "main", tmp_path / snapshots.FILENAME)


def test_restore_refuses_existing_local_warehouse(tmp_path):
    dest = tmp_path / snapshots.FILENAME
    dest.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        snapshots.restore_snapshot("owner/repo", "main", dest)
    assert dest.read_bytes() == b"existing"


@pytest.mark.parametrize("consistent", [True, False])
def test_download_validates_before_publishing(monkeypatch, tmp_path, consistent):
    monkeypatch.setattr(snapshots, "find_snapshot", lambda *args: 42)

    def fake_download(command, **kwargs):
        directory = Path(command[command.index("--dir") + 1])
        with duckdb.connect(str(directory / snapshots.FILENAME)) as con:
            con.execute("CREATE TABLE raw_observation AS SELECT 1 AS id")
            con.execute("CREATE TABLE fact_fx_daily AS SELECT 1 AS id")
            con.execute("CREATE TABLE dim_date AS SELECT 1 AS id")
            con.execute("CREATE TABLE dim_series AS SELECT 1 AS id")
            if not consistent:
                con.execute("DELETE FROM fact_fx_daily")

    monkeypatch.setattr(snapshots.subprocess, "run", fake_download)
    dest = tmp_path / snapshots.FILENAME
    if consistent:
        assert snapshots.restore_snapshot("owner/repo", "main", dest) == 42
        assert dest.is_file()
    else:
        with pytest.raises(RuntimeError, match="inconsistent"):
            snapshots.restore_snapshot("owner/repo", "main", dest)
        assert not dest.exists()


@pytest.mark.parametrize("consistent", [True, False])
def test_expanded_snapshot_preserves_legacy_contract(monkeypatch, tmp_path, consistent):
    monkeypatch.setattr(snapshots, "find_snapshot", lambda *args: 42)
    def fake_download(command, **kwargs):
        directory = Path(command[command.index("--dir") + 1])
        with duckdb.connect(str(directory / snapshots.FILENAME)) as con:
            con.execute("CREATE TABLE raw_observation AS SELECT * FROM (VALUES ('FXUSDCAD'),('V39079'),('FXEURCAD')) t(series_id)")
            con.execute("CREATE TABLE fact_fx_daily AS SELECT * FROM raw_observation WHERE series_id IN ('FXUSDCAD','V39079')")
            con.execute("CREATE TABLE fact_market_observation AS SELECT *, CASE WHEN series_id LIKE 'FX%' THEN 'fx' ELSE 'policy_rate' END category FROM raw_observation")
            con.execute("CREATE TABLE fact_currency_risk AS SELECT * FROM fact_market_observation WHERE category='fx'")
            con.execute("CREATE TABLE fact_economic_context AS SELECT * FROM fact_fx_daily WHERE series_id='FXUSDCAD'")
            con.execute("CREATE TABLE dim_date AS SELECT 1 AS id")
            con.execute("CREATE TABLE dim_series AS SELECT 1 AS id")
            if not consistent:
                con.execute("DELETE FROM fact_currency_risk")
    monkeypatch.setattr(snapshots.subprocess, "run", fake_download)
    dest = tmp_path / snapshots.FILENAME
    if consistent:
        assert snapshots.restore_snapshot('owner/repo', 'main', dest) == 42
        assert dest.is_file()
    else:
        with pytest.raises(RuntimeError, match='inconsistent'):
            snapshots.restore_snapshot('owner/repo', 'main', dest)
        assert not dest.exists()
