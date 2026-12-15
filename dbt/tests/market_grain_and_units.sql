SELECT series_id, observation_date
FROM {{ ref('fact_market_observation') }}
GROUP BY 1, 2
HAVING count(*) <> 1
UNION ALL
SELECT series_id, observation_date
FROM {{ ref('fact_market_observation') }}
WHERE (category IN ('policy_rate', 'bond_yield', 'inflation') AND period_return_pct IS NOT NULL)
   OR (category IN ('fx', 'currency_strength', 'commodity') AND period_change_pp IS NOT NULL)
