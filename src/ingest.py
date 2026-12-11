from __future__ import annotations

import datetime as dt
import time
from pathlib import Path
from typing import Any

import duckdb
import requests

ROOT = Path(__file__).resolve().parents[1]
API = "https://www.bankofcanada.ca/valet"
SERIES = {
    "FXUSDCAD": ("USD/CAD daily average exchange rate", "Canadian dollars per US dollar"),
    "V39079": ("Target for the overnight rate", "Percent"),
}
INITIAL_START = dt.date(2017, 1, 3)


def fetch_series(series_id: str, start: dt.date, end: dt.date) -> list[tuple[str, dt.date, float | None]]:
    url = f"{API}/observations/{series_id}/json"
    params = {"start_date": start.isoformat(), "end_date": end.isoformat()}
    for attempt in range(4):
        try:
            response = requests.get(url, params=params, timeout=30)
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("observations"), list):
                raise ValueError(f"Unexpected API JSON shape for {series_id}")
            result = []
            for item in payload["observations"]:
                raw = item.get(series_id, {}).get("v")
                result.append((series_id, dt.date.fromisoformat(item["d"]), None if raw in (None, "") else float(raw)))
            return result
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as exc:
            if attempt == 3:
                raise RuntimeError(f"API request failed for {series_id}: {exc}") from exc
            time.sleep(2**attempt)
    raise RuntimeError("Unreachable retry state")


def init_db(con: duckdb.DuckDBPyConnection) -> None:
    con.execute((ROOT / "sql" / "warehouse.sql").read_text(encoding="utf-8"))
    rows = [(sid, name, unit, "Business daily", f"{API}/series/{sid}/json")
            for sid, (name, unit) in SERIES.items()]
    con.executemany(
        "INSERT INTO dim_series VALUES (?, ?, ?, ?, ?) ON CONFLICT(series_id) DO UPDATE SET "
        "series_name=excluded.series_name, unit=excluded.unit, frequency=excluded.frequency, source_url=excluded.source_url",
        rows,
    )


def run_checks(con: duckdb.DuckDBPyConnection) -> list[tuple[str, bool, str, str]]:
    checks = []
    def add(name: str, bad_count: int, rule: str) -> None:
        checks.append((name, bad_count == 0, str(bad_count), rule))

    add("duplicate_observation_keys", con.execute("SELECT count(*) FROM (SELECT series_id, observation_date FROM raw_observation GROUP BY 1,2 HAVING count(*)>1)").fetchone()[0], "Zero duplicate (series_id, observation_date) keys")
    add("null_dates", con.execute("SELECT count(*) FROM raw_observation WHERE observation_date IS NULL").fetchone()[0], "Zero null observation dates")
    add("null_values", con.execute("SELECT count(*) FROM raw_observation WHERE source_value IS NULL").fetchone()[0], "Zero null source values")
    present = {row[0] for row in con.execute("SELECT DISTINCT series_id FROM raw_observation").fetchall()}
    add("expected_series_coverage", len(set(SERIES) - present), "Both FXUSDCAD and V39079 have at least one observation")
    freshness = con.execute("SELECT series_id, max(observation_date) FROM raw_observation GROUP BY 1").fetchall()
    today = dt.date.today()
    stale = [sid for sid in SERIES if sid not in dict(freshness) or (today - dict(freshness).get(sid, today)).days > 7]
    add("source_freshness_7_calendar_days", len(stale), "Each series latest date is within 7 calendar days of local run date")
    con.execute("DELETE FROM quality_check")
    con.executemany("INSERT INTO quality_check VALUES (?, current_timestamp, ?, ?, ?)", checks)
    failed = [name for name, passed, _, _ in checks if not passed]
    if failed:
        raise RuntimeError("Quality checks failed: " + ", ".join(failed))
    return checks


def main() -> None:
    # Backward-compatible entry point. dbt now owns the transformations.
    from src.pipeline import main as run
    run()


if __name__ == "__main__":
    main()

