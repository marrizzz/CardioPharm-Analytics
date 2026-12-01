CREATE TABLE grls_detail (
    registry_row_id INTEGER PRIMARY KEY REFERENCES fact_drug_registry,
    status TEXT NOT NULL, composition_type TEXT NOT NULL, substance INTEGER NOT NULL,
    trade_name TEXT
);
CREATE TABLE price_detail (
    price_row_id INTEGER PRIMARY KEY REFERENCES fact_price_registry,
    trade_name TEXT, coating TEXT, release TEXT, needs_review INTEGER NOT NULL
);
