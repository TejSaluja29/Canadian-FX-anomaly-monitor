import datetime as dt

import duckdb
import pytest

from src import ingest, pipeline
from src.series_catalog import SERIES, LEGACY_SERIES


def test_catalog_has_mixed_frequency_and_units():
    assert len(SERIES) == 14
    assert set(LEGACY_SERIES) <= SERIES.keys()
    assert SERIES['W.BCPI'].frequency == 'Weekly'
    assert SERIES['INFLATION_CPITOTAL_NSA_YY'].frequency == 'Monthly'
    assert not SERIES['INFLATION_CPITOTAL_NSA_YY'].positive


def test_new_series_backfills_independently(tmp_path, monkeypatch):
    today = dt.date.today()
    db = tmp_path / 'migration.duckdb'
    with duckdb.connect(str(db)) as con:
        ingest.init_db(con)
        con.execute("INSERT INTO raw_observation VALUES ('FXUSDCAD', ?, 1.3, current_timestamp)", [today])
    requests = {}
    def fetch(sid, start, end):
        requests[sid] = start
        return [(sid, start, 1.4), (sid, today, 1.4)]
    monkeypatch.setattr(ingest, 'fetch_series', fetch)
    pipeline.load_raw(db, None, today)
    assert requests['FXUSDCAD'] == today - dt.timedelta(days=7)
    assert requests['FXEURCAD'] == ingest.INITIAL_START
    assert requests['INFLATION_CPITOTAL_NSA_YY'] == dt.date(2017, 1, 1)


def test_truncated_initial_history_fails(tmp_path, monkeypatch):
    today = dt.date.today()
    monkeypatch.setattr(ingest, 'fetch_series', lambda sid, start, end: [(sid, today, 1.4)])
    with pytest.raises(ValueError, match='Incomplete initial historical coverage'):
        pipeline.load_raw(tmp_path / 'truncated.duckdb', None, today)


def test_negative_inflation_and_yields_are_valid_but_negative_fx_is_not():
    today = dt.date.today()
    pipeline.validate_records([('INFLATION_CPITOTAL_NSA_YY', today, -0.4),
                               ('BD.CDN.2YR.DQ.YLD', today, -0.1)], today, today)
    with pytest.raises(ValueError, match='Invalid source value'):
        pipeline.validate_records([('FXEURCAD', today, -0.4)], today, today)
