SELECT series_id, observation_date, source_value, daily_change, percent_change,
       avg(percent_change) OVER prior_30 AS rolling_mean_30,
       stddev_samp(percent_change) OVER prior_30 AS rolling_stddev_30,
       count(percent_change) OVER prior_30 AS prior_rows
FROM {{ ref('int_daily_returns') }}
WINDOW prior_30 AS (
    PARTITION BY series_id ORDER BY observation_date
    ROWS BETWEEN 30 PRECEDING AND 1 PRECEDING
)
