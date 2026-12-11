SELECT f.series_id, f.observation_date
FROM {{ ref('fact_fx_daily') }} f
JOIN {{ ref('int_rolling_returns') }} r USING (series_id, observation_date)
WHERE f.anomaly_flag IS DISTINCT FROM
    CASE WHEN r.prior_rows = 30 AND r.rolling_stddev_30 > 0
              AND abs(r.percent_change - r.rolling_mean_30) > 3 * r.rolling_stddev_30
         THEN TRUE
         WHEN r.prior_rows = 30 AND r.rolling_stddev_30 >= 0 THEN FALSE
    END
