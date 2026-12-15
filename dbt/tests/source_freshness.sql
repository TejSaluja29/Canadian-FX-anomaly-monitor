SELECT series_id
FROM {{ source('warehouse', 'series_rules') }} expected
LEFT JOIN (
    SELECT series_id, max(observation_date) AS latest_date
    FROM {{ ref('stg_observations') }}
    GROUP BY 1
) observed USING (series_id)
WHERE latest_date IS NULL OR date_diff('day', latest_date, current_date) > expected.max_age_days
   OR latest_date > current_date
