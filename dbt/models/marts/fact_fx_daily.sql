SELECT series_id, observation_date, source_value, daily_change, percent_change,
       rolling_mean_30, rolling_stddev_30,
       CASE WHEN prior_rows = 30 AND rolling_stddev_30 > 0
                  AND abs(percent_change - rolling_mean_30) > 3 * rolling_stddev_30
            THEN TRUE
            WHEN prior_rows = 30 AND rolling_stddev_30 >= 0 THEN FALSE
       END AS anomaly_flag
FROM {{ ref('int_rolling_returns') }}
WHERE series_id IN ('FXUSDCAD', 'V39079')
