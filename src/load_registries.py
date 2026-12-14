"""Import verified GRLS and price-register tables independently of EIS."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pandas as pd

from src.load_eis import NAMES, lookup, num, val

ROOT = Path(__file__).resolve().parents[1]
COMMON = ("mnn", "form", "strength", "strength_unit", "manufacturer_keys")
GRLS = COMMON + ("registration_key",)
PRICES = COMMON + (
    "pack_size", "pack_unit", "registered_price", "effective_from", "effective_to", "status",
)
STATUSES = ("Действующая", "Изменённая", "Исключённая")


def require_columns(frame, columns):
    if frame.empty or not frame.columns.is_unique or set(frame.columns) != set(columns):
        raise ValueError("Expected nonempty verified input with exact canonical columns")


def positive(value):
    number = num(value)
    if number is not None and number <= 0:
        raise ValueError("Expected positive numeric value")
    return str(number) if number is not None else None


def iso(value):
    text = val(value)
    if text is not None and date.fromisoformat(text).isoformat() != text:
        raise ValueError("Expected ISO date YYYY-MM-DD")
    return text


def manufacturers(value):
    keys = json.loads(val(value) or "[]")
    if not isinstance(keys, list):
        raise ValueError("Expected JSON array of verified manufacturer keys")
    for key in keys:
        if not isinstance(key, str) or not key.strip() or key != key.strip():
            raise ValueError("Invalid manufacturer key")
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate manufacturer key in a record")
    return keys


def common_fields(row, names):
    name = val(row["mnn"])
    if name not in names:
        raise ValueError("Only confirmed single-ingredient target INNs are allowed")
    strength = positive(row["strength"])
    unit = val(row["strength_unit"])
    if (strength is None) != (unit is None):
        raise ValueError("Strength and unit must both be present or both unknown")
    return names[name], name, val(row["form"]), strength, unit


def add_manufacturers(db, row, row_id, manufacturer_ids, table):
    if table == "grls":
        query = "INSERT INTO bridge_registry_manufacturer VALUES (?,?)"
    else:
        query = "INSERT INTO bridge_price_manufacturer VALUES (?,?)"
    for key in manufacturers(row["manufacturer_keys"]):
        manufacturer = lookup(manufacturer_ids, key)
        db.execute("INSERT OR IGNORE INTO dim_manufacturer VALUES (?)", (manufacturer,))
        db.execute(query, (row_id, manufacturer))


def insert_grls(db, frame, names, manufacturer_ids):
    registration_ids = {}
    for row_id, row in enumerate(frame.to_dict("records"), 1):
        mnn_id, name, form, strength, unit = common_fields(row, names)
        registration = lookup(registration_ids, val(row["registration_key"]))
        db.execute("INSERT INTO fact_drug_registry VALUES (?,?,?,?,?,?,?)",
                   (row_id, mnn_id, name, registration, form, strength, unit))
        add_manufacturers(db, row, row_id, manufacturer_ids, "grls")
    return len(registration_ids)


def insert_prices(db, frame, names, manufacturer_ids):
    for row_id, row in enumerate(frame.to_dict("records"), 1):
        mnn_id, name, form, strength, unit = common_fields(row, names)
        pack = positive(row["pack_size"])
        pack_unit = val(row["pack_unit"])
        if (pack is None) != (pack_unit is None):
            raise ValueError("Pack size and unit must both be present or both unknown")
        start = iso(row["effective_from"])
        end = iso(row["effective_to"])
        if start is not None and end is not None and end < start:
            raise ValueError("Invalid effective-date interval")
        status = val(row["status"])
        if status not in STATUSES:
            raise ValueError("Unknown register status; confirm the local mapping")
        db.execute("INSERT INTO fact_price_registry VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (row_id, mnn_id, name, form, strength, unit, pack, pack_unit,
                    positive(row["registered_price"]), start, end, status))
        add_manufacturers(db, row, row_id, manufacturer_ids, "prices")


def load_registries(db, grls, prices):
    require_columns(grls, GRLS)
    require_columns(prices, PRICES)
    if db.in_transaction:
        raise ValueError("Use a clean connection; import runs in its own transaction")
    db.execute("PRAGMA foreign_keys=ON")
    names = dict(db.execute("SELECT mnn_name,mnn_id FROM dim_mnn"))
    if set(names) != set(NAMES):
        raise ValueError("Expected the nine confirmed INNs in dim_mnn")
    for table in ("fact_drug_registry", "fact_price_registry", "dim_manufacturer"):
        if db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            raise ValueError("Registry tables must be empty")
    before = db.execute("SELECT * FROM v_procurement_total").fetchone()
    manufacturer_ids = {}
    with db:
        registrations = insert_grls(db, grls, names, manufacturer_ids)
        insert_prices(db, prices, names, manufacturer_ids)
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Integrity check failed")
        if before != db.execute("SELECT * FROM v_procurement_total").fetchone():
            raise ValueError("Procurement totals changed")
        for table, frame in [("fact_drug_registry", grls), ("fact_price_registry", prices)]:
            if db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] != len(frame):
                raise ValueError("Registry row count mismatch")
    return {
        "grls_rows": len(grls), "known_registration_ids": registrations,
        "price_rows": len(prices),
        "price_status_counts": {key: int(count) for key, count in prices.status.value_counts().items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grls", type=Path, required=True)
    parser.add_argument("--prices", type=Path, required=True)
    args = parser.parse_args()
    source = ROOT / "data/local_db/cardiopharm.sqlite"
    if not source.is_file():
        parser.error("Local database not found")
    grls = pd.read_csv(args.grls, dtype=str, keep_default_na=False)
    prices = pd.read_csv(args.prices, dtype=str, keep_default_na=False)
    with closing(sqlite3.connect(source.as_uri() + "?mode=rw", uri=True)) as db:
        report = load_registries(db, grls, prices)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
