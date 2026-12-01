-- Каждая позиция участвует в денежном показателе один раз.
CREATE TEMP VIEW market_items AS
WITH suppliers AS (
 SELECT contract_id, CASE WHEN COUNT(*)=1 THEN MIN(supplier_id) END AS supplier_id
 FROM bridge_contract_supplier GROUP BY contract_id
)
SELECT i.*, m.mnn_name, m.pharmacological_class, substr(c.contract_date,1,7) AS month,
       c.customer_id, d.region, s.supplier_id
FROM v_target_items i JOIN fact_contracts c USING(contract_id)
JOIN dim_mnn m USING(mnn_id) LEFT JOIN dim_customer d USING(customer_id)
LEFT JOIN suppliers s USING(contract_id);

CREATE TEMP VIEW ranked_participants AS
WITH totals AS (
 SELECT 'Поставщик' AS role,supplier_id AS participant,SUM(amount_kopecks) AS cents,
        COUNT(DISTINCT contract_id) AS contracts FROM market_items GROUP BY supplier_id
 UNION ALL
 SELECT 'Заказчик',customer_id,SUM(amount_kopecks),COUNT(DISTINCT contract_id)
 FROM market_items GROUP BY customer_id
), shares AS (
 SELECT *,100.0*cents / NULLIF(SUM(cents) OVER(PARTITION BY role),0) AS pct FROM totals
)
SELECT *,ROW_NUMBER() OVER(PARTITION BY role ORDER BY (participant IS NULL),cents DESC,participant) AS position
FROM shares;

CREATE TEMP VIEW market_concentration AS
SELECT role, COUNT(participant) AS participants,
       SUM(CASE WHEN participant IS NOT NULL THEN pct END) AS coverage_pct,
       SUM(CASE WHEN participant IS NOT NULL AND position<=5 THEN pct END) AS top5_pct,
       SUM(CASE WHEN participant IS NOT NULL AND position<=10 THEN pct END) AS top10_pct,
       CASE WHEN COUNT(CASE WHEN participant IS NULL AND cents>0 THEN 1 END)=0
            THEN SUM(pct*pct) END AS hhi
FROM ranked_participants GROUP BY role;
