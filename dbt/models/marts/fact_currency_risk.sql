-- Only exchange rates receive the daily 30-observation statistical screen.
SELECT m.series_id, m.observation_date, m.source_value,
       m.period_return_pct AS daily_return_pct,
       r.rolling_mean_30, r.rolling_stddev_30, r.prior_rows,
       CASE WHEN r.prior_rows = 30 AND r.rolling_stddev_30 > 0
            THEN abs(m.period_return_pct - r.rolling_mean_30) / r.rolling_stddev_30 END AS severity_sd,
       CASE WHEN r.prior_rows = 30 AND r.rolling_stddev_30 > 0
            THEN abs(m.period_return_pct - r.rolling_mean_30) > 3 * r.rolling_stddev_30
            WHEN r.prior_rows = 30 AND r.rolling_stddev_30 = 0 THEN FALSE END AS anomaly_flag,
       (m.source_value / nullif(lag(m.source_value, 5) OVER w, 0) - 1) * 100 AS return_5_observations_pct,
       (m.source_value / nullif(lag(m.source_value, 21) OVER w, 0) - 1) * 100 AS return_21_observations_pct
FROM {{ ref('fact_market_observation') }} m
JOIN {{ ref('int_rolling_returns') }} r USING (series_id, observation_date)
WHERE m.category = 'fx'
WINDOW w AS (PARTITION BY m.series_id ORDER BY m.observation_date)
