-- Native observation grain; never treat percentages as prices or weeks/months as days.
SELECT o.series_id, o.observation_date, s.series_name, s.unit, s.frequency,
       r.category, o.source_value, raw.ingested_at,
       CASE WHEN r.category IN ('fx', 'currency_strength', 'commodity')
            THEN o.percent_change END AS period_return_pct,
       CASE WHEN r.category IN ('policy_rate', 'bond_yield', 'inflation')
            THEN o.daily_change END AS period_change_pp
FROM {{ ref('int_daily_returns') }} o
JOIN {{ ref('stg_observations') }} raw USING (series_id, observation_date)
JOIN {{ source('warehouse', 'dim_series') }} s USING (series_id)
JOIN {{ source('warehouse', 'series_rules') }} r USING (series_id)
