PRAGMA foreign_keys = ON;

CREATE TABLE dim_mnn (
    mnn_id INTEGER PRIMARY KEY,
    mnn_name TEXT NOT NULL UNIQUE,
    pharmacological_class TEXT
);
CREATE TABLE dim_customer (
    customer_id INTEGER PRIMARY KEY,
    region TEXT
);
CREATE TABLE dim_supplier (supplier_id INTEGER PRIMARY KEY);
CREATE TABLE dim_manufacturer (manufacturer_id INTEGER PRIMARY KEY);
CREATE TABLE dim_date (
    date_id TEXT PRIMARY KEY NOT NULL,
    CHECK (length(date_id) = 10 AND date(date_id) IS NOT NULL AND date(date_id) = date_id)
);
CREATE TABLE fact_contracts (
    contract_id INTEGER PRIMARY KEY,
    customer_id INTEGER REFERENCES dim_customer(customer_id),
    contract_date TEXT REFERENCES dim_date(date_id)
);
CREATE TABLE bridge_contract_supplier (
    contract_id INTEGER NOT NULL REFERENCES fact_contracts(contract_id),
    supplier_id INTEGER NOT NULL REFERENCES dim_supplier(supplier_id),
    PRIMARY KEY (contract_id, supplier_id)
);
CREATE TABLE fact_procurement_items (
    item_id INTEGER PRIMARY KEY,
    contract_id INTEGER NOT NULL REFERENCES fact_contracts(contract_id),
    mnn_id INTEGER REFERENCES dim_mnn(mnn_id),
    match_status TEXT NOT NULL CHECK (match_status IN (
        'Целевое МНН', 'Комбинация с целевым МНН', 'Вне девяти МНН', 'На проверку')),
    composition TEXT,
    form_normalized TEXT,
    strength_value NUMERIC,
    strength_unit TEXT,
    unit_normalized TEXT,
    consumer_pack_size NUMERIC,
    consumer_pack_unit TEXT,
    quantity NUMERIC CHECK (quantity IS NULL OR typeof(quantity) IN ('integer','real')),
    unit_price NUMERIC CHECK (unit_price IS NULL OR typeof(unit_price) IN ('integer','real')),
    amount_kopecks INTEGER CHECK (amount_kopecks IS NULL OR typeof(amount_kopecks) = 'integer'),
    needs_review INTEGER NOT NULL CHECK (needs_review IN (0,1)),
    price_attributes_complete INTEGER NOT NULL CHECK (price_attributes_complete IN (0,1)),
    unresolved_exact_repeat INTEGER NOT NULL CHECK (unresolved_exact_repeat IN (0,1)),
    repeat_group_id INTEGER,
    CHECK ((match_status = 'Целевое МНН') = (mnn_id IS NOT NULL)),
    CHECK (price_attributes_complete = 0 OR match_status = 'Целевое МНН'),
    CHECK (match_status <> 'На проверку' OR needs_review = 1),
    CHECK (unresolved_exact_repeat = 0 OR needs_review = 1),
    CHECK ((repeat_group_id IS NOT NULL) = (unresolved_exact_repeat = 1))
);
CREATE TABLE fact_drug_registry (
    registry_row_id INTEGER PRIMARY KEY,
    mnn_id INTEGER REFERENCES dim_mnn(mnn_id),
    composition TEXT,
    registration_id INTEGER,
    form_normalized TEXT,
    strength_value NUMERIC,
    strength_unit TEXT
);
CREATE TABLE bridge_registry_manufacturer (
    registry_row_id INTEGER NOT NULL REFERENCES fact_drug_registry(registry_row_id),
    manufacturer_id INTEGER NOT NULL REFERENCES dim_manufacturer(manufacturer_id),
    PRIMARY KEY (registry_row_id, manufacturer_id)
);
CREATE TABLE fact_price_registry (
    price_row_id INTEGER PRIMARY KEY,
    mnn_id INTEGER REFERENCES dim_mnn(mnn_id),
    composition TEXT,
    form_normalized TEXT,
    strength_value NUMERIC,
    strength_unit TEXT,
    consumer_pack_size NUMERIC,
    consumer_pack_unit TEXT,
    registered_price NUMERIC,
    effective_from TEXT,
    effective_to TEXT,
    record_status TEXT
);
CREATE TABLE bridge_price_manufacturer (
    price_row_id INTEGER NOT NULL REFERENCES fact_price_registry(price_row_id),
    manufacturer_id INTEGER NOT NULL REFERENCES dim_manufacturer(manufacturer_id),
    PRIMARY KEY (price_row_id, manufacturer_id)
);
CREATE INDEX idx_items_contract ON fact_procurement_items(contract_id);
CREATE INDEX idx_items_mnn ON fact_procurement_items(mnn_id);
CREATE INDEX idx_items_repeat ON fact_procurement_items(contract_id, repeat_group_id);
