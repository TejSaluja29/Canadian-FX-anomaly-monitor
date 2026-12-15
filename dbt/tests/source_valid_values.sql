SELECT o.series_id, o.observation_date
FROM {{ ref('stg_observations') }} o
LEFT JOIN {{ source('warehouse', 'series_rules') }} r USING (series_id)
WHERE r.series_id IS NULL OR NOT isfinite(o.source_value)
   OR (r.positive AND o.source_value <= 0)
