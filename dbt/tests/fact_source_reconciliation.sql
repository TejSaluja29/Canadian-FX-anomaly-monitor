SELECT coalesce(r.series_id, f.series_id) AS series_id,
       coalesce(r.observation_date, f.observation_date) AS observation_date
FROM (SELECT * FROM {{ source('warehouse', 'raw_observation') }}
      WHERE series_id IN ('FXUSDCAD', 'V39079')) r
FULL OUTER JOIN {{ ref('fact_fx_daily') }} f USING (series_id, observation_date)
WHERE r.series_id IS NULL OR f.series_id IS NULL
   OR r.source_value IS DISTINCT FROM f.source_value
