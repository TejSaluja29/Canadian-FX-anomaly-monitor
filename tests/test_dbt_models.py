import datetime as dt

import duckdb
import pandas as pd
import pytest

from src import ingest, pipeline
from pathlib import Path


def test_dbt_models_against_independent_returns(tmp_path, monkeypatch):
    today = dt.date.today()
    # 45 consecutive synthetic observations, with alternating quiet returns and an isolated large move.
    days = [today - dt.timedelta(days=44-i) for i in range(45)]
    prices = [1.3]
    for i in range(1, len(days)):
        move = 0.03 if i == 34 else (0.001 if i % 2 else -0.001)
        prices.append(prices[-1] * (1 + move))
    data = {
        "FXUSDCAD": list(zip(days, prices)),
        "V39079": list(zip(days, [2.5] * len(days))),
    }
    for sid in ingest.SERIES:
        data.setdefault(sid, list(zip(days, [2.5] * len(days))))
    monkeypatch.setattr(ingest, "fetch_series", lambda sid, start, end:
                        [(sid, d, p) for d, p in data[sid] if start <= d <= end])
    db = tmp_path / "synthetic.duckdb"
    result = pipeline.run_pipeline(db, tmp_path / "logs", days[0], today)
    assert result["status"] == "success"
    assert result["published_rows"] == {"FXUSDCAD": 45, "V39079": 45}
    with duckdb.connect(str(db)) as con:
        published = con.execute("SELECT * FROM main.fact_fx_daily ORDER BY series_id, observation_date").df()
        assert con.execute("SELECT count(*) FROM main.fact_market_observation").fetchone()[0] == 45 * len(ingest.SERIES)
        assert con.execute("SELECT count(*) FROM main.fact_currency_risk").fetchone()[0] == 45 * 6
        assert con.execute("SELECT count(*) FROM main.fact_economic_context").fetchone()[0] == 45
        assert con.execute("SELECT count(*) FROM main.fact_market_observation WHERE category='inflation' AND period_return_pct IS NOT NULL").fetchone()[0] == 0
        # Run the original pre-dbt SQL only on this disposable test database.
        con.execute((Path(__file__).resolve().parents[1] / "sql" / "transform.sql").read_text(encoding="utf-8"))
        original = con.execute("SELECT * FROM main.fact_fx_daily WHERE series_id IN ('FXUSDCAD', 'V39079') ORDER BY series_id, observation_date").df()
        pd.testing.assert_frame_equal(published, original, check_exact=False, rtol=1e-10, atol=1e-12)
        facts = con.execute("SELECT * FROM fact_fx_daily WHERE series_id='FXUSDCAD' ORDER BY observation_date").df()
        policy = con.execute("SELECT anomaly_flag FROM fact_fx_daily WHERE series_id='V39079' ORDER BY observation_date").df()
    returns = pd.Series(prices).pct_change() * 100
    mean = returns.shift().rolling(30).mean()
    sd = returns.shift().rolling(30).std(ddof=1)
    expected = (returns - mean).abs() > 3 * sd
    assert facts.anomaly_flag.isna().sum() == 31
    assert facts.loc[34, "anomaly_flag"]
    assert (facts.anomaly_flag.fillna(False).astype(bool) == expected).all()
    assert policy.anomaly_flag.isna().sum() == 31
    assert not policy.anomaly_flag.fillna(False).any()
    assert facts.loc[34,"rolling_mean_30"] == pytest.approx(mean[34])
    assert facts.loc[34,"rolling_stddev_30"] == pytest.approx(sd[34])

def test_real_dbt_test_failure_keeps_published_snapshot(tmp_path, monkeypatch):
    today = dt.date.today()
    db = tmp_path / "invalid.duckdb"
    with duckdb.connect(str(db)) as con:
        ingest.init_db(con)
        con.execute("INSERT INTO fact_fx_daily VALUES ('FXUSDCAD', ?, 1.3, NULL, NULL, NULL, NULL, NULL)", [today])
        con.execute("INSERT INTO raw_observation VALUES ('UNEXPECTED', ?, 1.5, current_timestamp)", [today])
    monkeypatch.setattr(ingest, "fetch_series", lambda sid, start, end: [(sid, today, 1.4 if sid == "FXUSDCAD" else 2.5)])
    with pytest.raises(RuntimeError, match="dbt build failed"):
        pipeline.run_pipeline(db, tmp_path / "logs", today, today)
    with duckdb.connect(str(db), read_only=True) as con:
        assert con.execute("SELECT source_value FROM main.fact_fx_daily").fetchone()[0] == 1.3
    import json
    run = next((tmp_path / "logs").iterdir())
    summary = json.loads((run / "summary.json").read_text())
    assert summary["status"] == "failed" and summary["failed_stage"] == "dbt"
    results = json.loads((run / "target" / "run_results.json").read_text())
    assert any(item["status"] == "fail" for item in results["results"])
