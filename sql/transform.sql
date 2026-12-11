-- Original monolithic transformation retained for isolated regression tests.
-- The daily pipeline now runs the equivalent dbt models, not this script.
INSERT INTO dim_date
SELECT DISTINCT observation_date,
       year(observation_date), month(observation_date), quarter(observation_date),
       strftime(observation_date, '%A')
FROM raw_observation
WHERE observation_date NOT IN (SELECT observation_date FROM dim_date);

DELETE FROM fact_fx_daily;
INSERT INTO fact_fx_daily
WITH base AS (
    SELECT series_id, observation_date, source_value,
           lag(source_value) OVER (PARTITION BY series_id ORDER BY observation_date) AS prior_value,
    FROM raw_observation
), changes AS (
    SELECT series_id, observation_date, source_value,
           source_value - prior_value AS daily_change,
           CASE WHEN prior_value IS NOT NULL AND prior_value <> 0
                THEN (source_value - prior_value) / prior_value * 100 END AS percent_change
    FROM base
), windowed AS (
    SELECT series_id, observation_date, source_value, daily_change, percent_change,
           avg(percent_change) OVER (
               PARTITION BY series_id ORDER BY observation_date
               ROWS BETWEEN 30 PRECEDING AND 1 PRECEDING
           ) AS rolling_mean_30,
           stddev_samp(percent_change) OVER (
               PARTITION BY series_id ORDER BY observation_date
               ROWS BETWEEN 30 PRECEDING AND 1 PRECEDING
           ) AS rolling_stddev_30,
           count(percent_change) OVER (
               PARTITION BY series_id ORDER BY observation_date
               ROWS BETWEEN 30 PRECEDING AND 1 PRECEDING
           ) AS prior_rows
    FROM changes
)
SELECT series_id, observation_date, source_value, daily_change, percent_change,
       rolling_mean_30, rolling_stddev_30,
       CASE WHEN prior_rows = 30 AND rolling_stddev_30 > 0
                  AND abs(percent_change - rolling_mean_30) > 3 * rolling_stddev_30
            THEN TRUE
            WHEN prior_rows = 30 AND rolling_stddev_30 >= 0 THEN FALSE
       END AS anomaly_flag
FROM windowed;

