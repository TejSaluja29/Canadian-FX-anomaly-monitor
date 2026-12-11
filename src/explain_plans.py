"""Explain the actual reporting join and transformation window plan."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
import duckdb

ROOT = Path(__file__).resolve().parents[1]


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-path", type=Path, default=ROOT / "data" / "canada_fx.duckdb")
    args = parser.parse_args()
    queries = {
        "Power BI serving join": """
            SELECT f.*, s.series_name, d.calendar_year
            FROM main.fact_fx_daily f
            JOIN main.dim_series s USING (series_id)
            JOIN main.dim_date d USING (observation_date)
            WHERE f.series_id = 'FXUSDCAD'
            ORDER BY f.observation_date
        """,
        "Rolling transformation": """
            SELECT * FROM analytics_build.int_rolling_returns
            WHERE series_id = 'FXUSDCAD'
        """,
    }
    with duckdb.connect(str(args.db_path), read_only=True) as con:
        for name, query in queries.items():
            print(f"\n=== {name} ===")
            for _, plan in con.execute("EXPLAIN ANALYZE " + query).fetchall():
                print(plan)


if __name__ == "__main__":
    main()

