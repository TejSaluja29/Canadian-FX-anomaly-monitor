SELECT coalesce(m.series_id, r.series_id) AS series_id,
       coalesce(m.observation_date, r.observation_date) AS observation_date
FROM (SELECT * FROM {{ ref('fact_market_observation') }} WHERE category = 'fx') m
FULL OUTER JOIN {{ ref('fact_currency_risk') }} r USING (series_id, observation_date)
WHERE m.series_id IS NULL OR r.series_id IS NULL
   OR m.period_return_pct IS DISTINCT FROM r.daily_return_pct
   OR (r.prior_rows < 30 AND r.anomaly_flag IS NOT NULL)
