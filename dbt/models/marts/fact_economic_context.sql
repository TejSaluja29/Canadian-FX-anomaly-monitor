-- Align yields and FX only on common observed dates; keep inflation/commodities at native grain in the market fact.
WITH daily AS (
    SELECT observation_date,
        max(source_value) FILTER (WHERE series_id = 'FXUSDCAD') AS usd_cad,
        max(source_value) FILTER (WHERE series_id = 'V39079') AS policy_rate_pct,
        max(source_value) FILTER (WHERE series_id = 'BD.CDN.2YR.DQ.YLD') AS yield_2y_pct,
        max(source_value) FILTER (WHERE series_id = 'BD.CDN.10YR.DQ.YLD') AS yield_10y_pct,
        max(source_value) FILTER (WHERE series_id = 'CEER_BROADN') AS ceer_index,
        max(source_value) FILTER (WHERE series_id = 'CEER_BROADN_XUS') AS ceer_ex_us_index
    FROM {{ ref('fact_market_observation') }}
    WHERE frequency IN ('Daily', 'Business daily')
    GROUP BY observation_date
)
SELECT *, yield_10y_pct - yield_2y_pct AS yield_curve_spread_pp
FROM daily WHERE usd_cad IS NOT NULL
