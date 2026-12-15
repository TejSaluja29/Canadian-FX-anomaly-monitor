-- Python-owned raw, metadata, quality checks, and stable serving tables.
-- dbt builds candidate models in analytics_build; src.pipeline publishes validated rows.
CREATE TABLE IF NOT EXISTS dim_series (
    series_id VARCHAR PRIMARY KEY,
    series_name VARCHAR NOT NULL,
    unit VARCHAR NOT NULL,
    frequency VARCHAR NOT NULL,
    source_url VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_observation (
    series_id VARCHAR NOT NULL,
    observation_date DATE NOT NULL,
    source_value DOUBLE,
    ingested_at TIMESTAMP NOT NULL,
    PRIMARY KEY (series_id, observation_date)
);

CREATE TABLE IF NOT EXISTS series_rules (
    series_id VARCHAR PRIMARY KEY,
    category VARCHAR NOT NULL,
    max_age_days INTEGER NOT NULL,
    overlap_days INTEGER NOT NULL,
    positive BOOLEAN NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_date (
    observation_date DATE PRIMARY KEY,
    calendar_year INTEGER NOT NULL,
    calendar_month INTEGER NOT NULL,
    calendar_quarter INTEGER NOT NULL,
    day_of_week VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS fact_fx_daily (
    series_id VARCHAR NOT NULL,
    observation_date DATE NOT NULL,
    source_value DOUBLE,
    daily_change DOUBLE,
    percent_change DOUBLE,
    rolling_mean_30 DOUBLE,
    rolling_stddev_30 DOUBLE,
    anomaly_flag BOOLEAN,
    PRIMARY KEY (series_id, observation_date)
);

CREATE TABLE IF NOT EXISTS quality_check (
    check_name VARCHAR NOT NULL,
    checked_at TIMESTAMP NOT NULL,
    passed BOOLEAN NOT NULL,
    observed_value VARCHAR,
    expected_rule VARCHAR NOT NULL
);

