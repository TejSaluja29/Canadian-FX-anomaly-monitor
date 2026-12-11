SELECT series_id
FROM (VALUES ('FXUSDCAD'), ('V39079')) AS expected(series_id)
LEFT JOIN (
    SELECT series_id, max(observation_date) AS latest_date
    FROM {{ ref('stg_observations') }}
    GROUP BY 1
) observed USING (series_id)
WHERE latest_date IS NULL OR latest_date < current_date - INTERVAL 7 DAY
   OR latest_date > current_date
