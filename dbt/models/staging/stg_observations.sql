SELECT series_id, observation_date, source_value, ingested_at
FROM {{ source('warehouse', 'raw_observation') }}
