CREATE VIEW v_target_items AS
SELECT * FROM fact_procurement_items WHERE match_status = 'Целевое МНН';

-- Сумма неизвестна, если ни одна стоимость не известна. Контракты не суммируются по МНН.
CREATE VIEW v_procurement_total AS
SELECT COUNT(*) AS item_count, COUNT(DISTINCT contract_id) AS contract_count,
       COUNT(amount_kopecks) AS known_amount_rows, SUM(amount_kopecks) AS known_amount_kopecks,
       COUNT(CASE WHEN quantity IS NULL AND amount_kopecks IS NULL THEN 1 END) AS both_missing_rows
FROM v_target_items;

CREATE VIEW v_procurement_mnn AS
WITH grouped AS (
    SELECT mnn_id, COUNT(*) AS item_count, COUNT(DISTINCT contract_id) AS contract_count,
           SUM(amount_kopecks) AS known_amount_kopecks
    FROM v_target_items GROUP BY mnn_id
)
SELECT m.mnn_name, m.pharmacological_class, g.item_count, g.contract_count, g.known_amount_kopecks,
       100.0 * g.known_amount_kopecks / NULLIF(SUM(g.known_amount_kopecks) OVER (), 0) AS known_amount_share_pct
FROM grouped g JOIN dim_mnn m USING (mnn_id);

CREATE VIEW v_procurement_month_region AS
SELECT substr(c.contract_date, 1, 7) AS contract_month, d.region,
       COUNT(*) AS item_count, COUNT(DISTINCT i.contract_id) AS contract_count,
       SUM(i.amount_kopecks) AS known_amount_kopecks
FROM v_target_items i JOIN fact_contracts c USING (contract_id)
LEFT JOIN dim_customer d USING (customer_id)
GROUP BY substr(c.contract_date, 1, 7), d.region;

-- Не распределяем сумму между несколькими поставщиками без основания.
CREATE VIEW v_procurement_supplier AS
WITH single_supplier AS (
    SELECT contract_id, CASE WHEN COUNT(*) = 1 THEN MIN(supplier_id) END AS supplier_id
    FROM bridge_contract_supplier GROUP BY contract_id
)
SELECT s.supplier_id, COUNT(*) AS item_count, COUNT(DISTINCT i.contract_id) AS contract_count,
       SUM(i.amount_kopecks) AS known_amount_kopecks
FROM v_target_items i LEFT JOIN single_supplier s USING (contract_id)
GROUP BY s.supplier_id;

-- Сценарий B допустим только после проверки полного ключа спорной группы при загрузке.
-- Защитная проверка: строки группы совпадают по статусу, МНН, количеству, цене и сумме.
CREATE VIEW v_invalid_repeat_groups AS
SELECT contract_id, repeat_group_id
FROM fact_procurement_items WHERE unresolved_exact_repeat = 1
GROUP BY contract_id, repeat_group_id
HAVING COUNT(*) < 2 OR COUNT(DISTINCT match_status) > 1
    OR COUNT(DISTINCT mnn_id) > 1 OR (COUNT(mnn_id) NOT IN (0, COUNT(*)))
    OR COUNT(DISTINCT amount_kopecks) > 1 OR (COUNT(amount_kopecks) NOT IN (0, COUNT(*)))
    OR COUNT(DISTINCT quantity) > 1 OR (COUNT(quantity) NOT IN (0, COUNT(*)))
    OR COUNT(DISTINCT unit_price) > 1 OR (COUNT(unit_price) NOT IN (0, COUNT(*)));

CREATE VIEW v_repeat_sensitivity AS
WITH ranked AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY contract_id, repeat_group_id ORDER BY item_id) AS rn
    FROM v_target_items
), scenarios AS (
    SELECT 'A_keep_all' AS scenario, item_id, contract_id, amount_kopecks FROM ranked
    UNION ALL
    SELECT 'B_keep_one' AS scenario, item_id, contract_id, amount_kopecks FROM ranked
    WHERE (unresolved_exact_repeat = 0 OR rn = 1)
      AND NOT EXISTS (SELECT 1 FROM v_invalid_repeat_groups)
), labels(scenario) AS (VALUES ('A_keep_all'), ('B_keep_one'))
SELECT l.scenario, COUNT(s.item_id) AS item_count, COUNT(DISTINCT s.contract_id) AS contract_count,
       COUNT(s.amount_kopecks) AS known_amount_rows, SUM(s.amount_kopecks) AS known_amount_kopecks,
       CASE WHEN l.scenario = 'B_keep_one' AND EXISTS (SELECT 1 FROM v_invalid_repeat_groups)
            THEN 'invalid_repeat_groups' ELSE 'ok' END AS calculation_status
FROM labels l LEFT JOIN scenarios s USING (scenario)
GROUP BY l.scenario;
