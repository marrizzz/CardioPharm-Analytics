-- Separate source aggregates. Counts of registrations are not sales or market shares.
CREATE VIEW IF NOT EXISTS v_grls_assortment AS
SELECT m.mnn_name, r.form_normalized, r.strength_value, r.strength_unit,
       COUNT(*) AS registry_rows, COUNT(DISTINCT r.registration_id) AS known_registration_ids,
       COUNT(*) - COUNT(r.registration_id) AS missing_registration_rows
FROM fact_drug_registry r JOIN dim_mnn m USING (mnn_id)
GROUP BY m.mnn_name,r.form_normalized,r.strength_value,r.strength_unit;

CREATE VIEW IF NOT EXISTS v_grls_manufacturer AS
SELECT m.mnn_name, b.manufacturer_id, COUNT(DISTINCT r.registry_row_id) AS registry_rows,
       COUNT(DISTINCT r.registration_id) AS known_registration_ids
FROM fact_drug_registry r JOIN dim_mnn m USING(mnn_id)
LEFT JOIN bridge_registry_manufacturer b USING(registry_row_id)
GROUP BY m.mnn_name,b.manufacturer_id;

-- Manufacturer rows may overlap: never sum counts across manufacturers.
CREATE VIEW IF NOT EXISTS v_price_registry_status AS
SELECT m.mnn_name, p.record_status, COUNT(*) AS registry_rows,
       COUNT(p.registered_price) AS known_price_rows
FROM fact_price_registry p JOIN dim_mnn m USING(mnn_id)
GROUP BY m.mnn_name,p.record_status;

-- Status at the source snapshot, not reconstructed historical validity.
CREATE VIEW IF NOT EXISTS v_price_registry_active_snapshot AS
SELECT p.* FROM fact_price_registry p WHERE p.record_status='Действующая';
