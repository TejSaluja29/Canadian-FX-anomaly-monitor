SELECT coalesce(r.series_id, f.series_id) AS series_id,
       coalesce(r.observation_date, f.observation_date) AS observation_date
FROM {{ source('warehouse', 'raw_observation') }} r
FULL OUTER JOIN {{ ref('fact_market_observation') }} f USING (series_id, observation_date)
WHERE r.series_id IS NULL OR f.series_id IS NULL OR r.source_value IS DISTINCT FROM f.source_value
