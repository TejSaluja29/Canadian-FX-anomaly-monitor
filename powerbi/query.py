# Power BI Python Script connector query. Edit DB_PATH for your machine.

from pathlib import Path
import duckdb
import pandas as pd

DB_PATH = Path(r"C:\Users\tejsa\OneDrive\Desktop\Canada FX anomaly flag project\data\canada_fx.duckdb")
con = duckdb.connect(str(DB_PATH), read_only=True)
dataset = con.execute("""
    SELECT f.series_id, s.series_name, s.unit, s.frequency,
           f.observation_date, d.calendar_year, d.calendar_month,
           d.calendar_quarter, d.day_of_week, f.source_value,
           f.daily_change, f.percent_change, f.rolling_mean_30,
           f.rolling_stddev_30, f.anomaly_flag
    FROM fact_fx_daily f
    JOIN dim_series s USING (series_id)
    JOIN dim_date d USING (observation_date)
    ORDER BY f.series_id, f.observation_date
""").df()
con.close()
