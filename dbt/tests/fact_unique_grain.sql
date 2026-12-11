SELECT series_id, observation_date
FROM {{ ref('fact_fx_daily') }}
GROUP BY 1, 2
HAVING count(*) <> 1
