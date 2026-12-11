WITH prior AS (
    SELECT series_id, observation_date, source_value,
           lag(source_value) OVER (
               PARTITION BY series_id ORDER BY observation_date
           ) AS prior_value
    FROM {{ ref('stg_observations') }}
)
SELECT series_id, observation_date, source_value,
       source_value - prior_value AS daily_change,
       CASE WHEN prior_value IS NOT NULL AND prior_value <> 0
            THEN (source_value - prior_value) / prior_value * 100 END AS percent_change
FROM prior
