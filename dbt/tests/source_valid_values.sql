SELECT series_id, observation_date
FROM {{ ref('stg_observations') }}
WHERE series_id NOT IN ('FXUSDCAD', 'V39079')
   OR NOT isfinite(source_value)
   OR (series_id = 'FXUSDCAD' AND source_value <= 0)
