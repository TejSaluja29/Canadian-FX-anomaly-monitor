SELECT f.series_id, f.observation_date
FROM {{ ref('fact_fx_daily') }} f
LEFT JOIN {{ ref('dim_date') }} d USING (observation_date)
LEFT JOIN {{ source('warehouse', 'dim_series') }} s USING (series_id)
WHERE d.observation_date IS NULL OR s.series_id IS NULL
