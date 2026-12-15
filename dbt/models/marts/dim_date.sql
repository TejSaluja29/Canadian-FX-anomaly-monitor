SELECT DISTINCT observation_date,
       year(observation_date)::INTEGER AS calendar_year,
       month(observation_date)::INTEGER AS calendar_month,
       quarter(observation_date)::INTEGER AS calendar_quarter,
       strftime(observation_date, '%A') AS day_of_week
FROM {{ ref('stg_observations') }}
WHERE series_id IN ('FXUSDCAD', 'V39079')
