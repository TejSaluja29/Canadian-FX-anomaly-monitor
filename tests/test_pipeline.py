import datetime as dt
import json
import math
from unittest.mock import Mock

import duckdb
import pytest
import requests

from src import ingest, pipeline


def test_fetch_parses_values_and_request_parameters(monkeypatch):
    response = Mock()
    response.json.return_value = {"observations": [
        {"d": "2026-01-05", "FXUSDCAD": {"v": "1.38"}},
        {"d": "2026-01-06", "FXUSDCAD": {"v": ""}},
    ]}
    get = Mock(return_value=response)
    monkeypatch.setattr(ingest.requests, "get", get)
    start, end = dt.date(2026, 1, 5), dt.date(2026, 1, 6)
    assert ingest.fetch_series("FXUSDCAD", start, end) == [
        ("FXUSDCAD", start, 1.38), ("FXUSDCAD", end, None)]
    assert get.call_args.kwargs["params"] == {"start_date": "2026-01-05", "end_date": "2026-01-06"}


def test_retry_on_failure(monkeypatch):
    get = Mock(side_effect=requests.ConnectionError("offline"))
    sleep = Mock()
    monkeypatch.setattr(ingest.requests, "get", get)
    monkeypatch.setattr(ingest.time, "sleep", sleep)
    with pytest.raises(RuntimeError, match="API request failed"):
        ingest.fetch_series("FXUSDCAD", dt.date.today(), dt.date.today())
    assert get.call_count == 4
    assert [call.args[0] for call in sleep.call_args_list] == [1, 2, 4]


@pytest.mark.parametrize("value", [None, math.nan, math.inf, 0, -1])
def test_invalid_fx_value_is_rejected(value):
    day = dt.date.today()
    with pytest.raises(ValueError, match="Invalid source value"):
        pipeline.validate_records([("FXUSDCAD", day, value)], day, day)


def test_duplicate_batch_rejected():
    day = dt.date.today()
    record = ("FXUSDCAD", day, 1.3)
    with pytest.raises(ValueError, match="Duplicate"):
        pipeline.validate_records([record, record], day, day)


def test_unknown_series_rejected():
    day = dt.date.today()
    with pytest.raises(ValueError, match="Unexpected"):
        pipeline.validate_records([("UNKNOWN", day, 1.0)], day, day)


def test_repeat_load_updates_value_without_duplicates(tmp_path, monkeypatch):
    day = dt.date.today()
    rate = [1.35]

    def fetch(sid, start, end):
        return [(sid, day, rate[0] if sid == "FXUSDCAD" else 2.5)]

    monkeypatch.setattr(ingest, "fetch_series", fetch)
    db = tmp_path / "repeat.duckdb"
    assert pipeline.load_raw(db, day, day)["received_rows"] == len(ingest.SERIES)
    rate[0] = 1.42
    result = pipeline.load_raw(db, None, day)
    assert result["series_requested_starts"]["FXUSDCAD"] == (day - dt.timedelta(days=7)).isoformat()
    assert result["series_requested_starts"]["W.BCPI"] == (day - dt.timedelta(days=120)).isoformat()
    assert result["series_requested_starts"]["INFLATION_CPITOTAL_NSA_YY"] == (day - dt.timedelta(days=400)).isoformat()
    with duckdb.connect(str(db), read_only=True) as con:
        assert con.execute("SELECT count(*) FROM raw_observation").fetchone()[0] == len(ingest.SERIES)
        assert con.execute("SELECT source_value FROM raw_observation WHERE series_id='FXUSDCAD'").fetchone()[0] == 1.42


def test_failed_validation_preserves_existing_publication(tmp_path, monkeypatch):
    db = tmp_path / "failure.duckdb"
    day = dt.date.today()
    with duckdb.connect(str(db)) as con:
        ingest.init_db(con)
        con.execute("INSERT INTO fact_fx_daily VALUES ('FXUSDCAD', ?, 1.3, NULL, NULL, NULL, NULL, NULL)", [day])
    monkeypatch.setattr(ingest, "fetch_series", lambda sid, start, end: [(sid, day, 1.4 if sid == "FXUSDCAD" else 2.5)])
    monkeypatch.setattr(pipeline, "build_models", Mock(side_effect=RuntimeError("dbt test failed")))
    log_dir = tmp_path / "logs"
    with pytest.raises(RuntimeError, match="dbt test failed"):
        pipeline.run_pipeline(db, log_dir, day, day)
    with duckdb.connect(str(db), read_only=True) as con:
        assert con.execute("SELECT source_value FROM fact_fx_daily").fetchone()[0] == 1.3
    summary = json.loads(next(log_dir.glob("*/summary.json")).read_text())
    assert summary["status"] == "failed" and summary["failed_stage"] == "dbt"


def test_publish_rollback_protects_both_serving_tables(tmp_path):
    db = tmp_path / "rollback.duckdb"
    day = dt.date.today()
    with duckdb.connect(str(db)) as con:
        ingest.init_db(con)
        con.execute("INSERT INTO dim_date VALUES (?, 2026, 1, 1, 'Monday')", [day])
        con.execute("INSERT INTO fact_fx_daily VALUES ('FXUSDCAD', ?, 1.3, NULL, NULL, NULL, NULL, NULL)", [day])
        con.execute("CREATE SCHEMA analytics_build")
        con.execute("CREATE TABLE analytics_build.dim_date AS SELECT * FROM main.dim_date")
        # Missing candidate fact deliberately triggers failure after deletion.
    with pytest.raises(duckdb.Error):
        pipeline.publish(db)
    with duckdb.connect(str(db), read_only=True) as con:
        assert con.execute("SELECT count(*) FROM dim_date").fetchone()[0] == 1
        assert con.execute("SELECT source_value FROM fact_fx_daily").fetchone()[0] == 1.3


def test_late_mart_failure_rolls_back_all_publication(tmp_path):
    db = tmp_path / 'late-failure.duckdb'
    day = dt.date.today()
    with duckdb.connect(str(db)) as con:
        ingest.init_db(con)
        con.execute("INSERT INTO dim_date VALUES (?, 2026, 1, 1, 'Monday')", [day])
        con.execute("INSERT INTO fact_fx_daily VALUES ('FXUSDCAD', ?, 1.3, NULL, NULL, NULL, NULL, NULL)", [day])
        con.execute('CREATE TABLE main.fact_market_observation AS SELECT 1 AS marker')
        con.execute('CREATE SCHEMA analytics_build')
        con.execute('CREATE TABLE analytics_build.dim_date AS SELECT * FROM main.dim_date')
        con.execute('CREATE TABLE analytics_build.fact_fx_daily AS SELECT * FROM main.fact_fx_daily')
        con.execute('UPDATE analytics_build.fact_fx_daily SET source_value=1.4')
        con.execute('CREATE TABLE analytics_build.fact_market_observation AS SELECT 2 AS marker')
        # Missing risk mart fails after legacy and market replacements.
    with pytest.raises(duckdb.Error):
        pipeline.publish(db)
    with duckdb.connect(str(db), read_only=True) as con:
        assert con.execute('SELECT source_value FROM main.fact_fx_daily').fetchone()[0] == 1.3
        assert con.execute('SELECT marker FROM main.fact_market_observation').fetchone()[0] == 1
