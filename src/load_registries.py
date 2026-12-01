"""Import verified local GRLS and price-register tables without joining EIS rows."""
import argparse
import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pandas as pd
from src.load_eis import NAMES, num, val

ROOT = Path(__file__).resolve().parents[1]
COMMON = ('mnn', 'form', 'strength', 'strength_unit', 'manufacturer_keys')
GRLS = COMMON + ('registration_key',)
PRICES = COMMON + ('pack_size', 'pack_unit', 'registered_price', 'effective_from', 'effective_to', 'status')
STATUSES = ('Действующая', 'Изменённая', 'Исключённая')


def require_columns(frame, columns):
    if not frame.columns.is_unique or set(frame.columns) != set(columns) or frame.empty:
        raise ValueError('Expected nonempty verified input with exact canonical columns')


def positive(value):
    d = num(value)
    if d is not None and d <= 0:
        raise ValueError('Expected positive numeric value')
    return str(d) if d is not None else None


def iso(value):
    s = val(value)
    if s is not None and date.fromisoformat(s).isoformat() != s:
        raise ValueError('Expected ISO date YYYY-MM-DD')
    return s


def manufacturers(value):
    keys = json.loads(val(value) or '[]')
    if not isinstance(keys, list) or any(not isinstance(k, str) or not k.strip() or k != k.strip() for k in keys):
        raise ValueError('Expected JSON array of verified manufacturer keys')
    if len(set(keys)) != len(keys):
        raise ValueError('Duplicate manufacturer key in a record')
    return keys


def load_registries(db, grls, prices):
    require_columns(grls, GRLS)
    require_columns(prices, PRICES)
    if db.in_transaction:
        raise ValueError('Use a clean connection; import runs in its own transaction')
    db.execute('PRAGMA foreign_keys=ON')
    names = dict(db.execute('SELECT mnn_name,mnn_id FROM dim_mnn'))
    if set(names) != set(NAMES):
        raise ValueError('Expected the nine confirmed INNs in dim_mnn')
    for table in ('fact_drug_registry', 'fact_price_registry', 'dim_manufacturer'):
        if db.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone():
            raise ValueError('Registry tables must be empty; existing records are not overwritten')
    before = db.execute('SELECT * FROM v_procurement_total').fetchone()
    manufacturer_ids, registration_ids = {}, {}

    def allocate(pool, key):
        return pool.setdefault(key, len(pool) + 1) if key is not None else None

    def common(row):
        name = val(row['mnn'])
        if name not in names:
            raise ValueError('Only confirmed single-ingredient target INNs are allowed')
        strength, unit = positive(row['strength']), val(row['strength_unit'])
        if (strength is None) != (unit is None):
            raise ValueError('Strength and unit must both be present or both unknown')
        return names[name], name, val(row['form']), strength, unit

    def add_links(row, i, table, column):
        for key in manufacturers(row['manufacturer_keys']):
            mid = allocate(manufacturer_ids, key)
            db.execute('INSERT OR IGNORE INTO dim_manufacturer VALUES (?)', (mid,))
            db.execute(f'INSERT INTO {table} ({column},manufacturer_id) VALUES (?,?)', (i, mid))

    with db:
        for i, row in enumerate(grls.to_dict('records'), 1):
            mid, name, form, strength, unit = common(row)
            reg = allocate(registration_ids, val(row['registration_key']))
            db.execute('INSERT INTO fact_drug_registry VALUES (?,?,?,?,?,?,?)', (i, mid, name, reg, form, strength, unit))
            add_links(row, i, 'bridge_registry_manufacturer', 'registry_row_id')
        for i, row in enumerate(prices.to_dict('records'), 1):
            mid, name, form, strength, unit = common(row)
            pack, pack_unit = positive(row['pack_size']), val(row['pack_unit'])
            if (pack is None) != (pack_unit is None):
                raise ValueError('Pack size and unit must both be present or both unknown')
            start, end = iso(row['effective_from']), iso(row['effective_to'])
            if start is not None and end is not None and end < start:
                raise ValueError('Invalid effective-date interval')
            status = val(row['status'])
            if status not in STATUSES:
                raise ValueError('Unknown register status; confirm the local mapping')
            db.execute('INSERT INTO fact_price_registry VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                       (i, mid, name, form, strength, unit, pack, pack_unit, positive(row['registered_price']), start, end, status))
            add_links(row, i, 'bridge_price_manufacturer', 'price_row_id')
        if db.execute('PRAGMA foreign_key_check').fetchone() or before != db.execute('SELECT * FROM v_procurement_total').fetchone():
            raise ValueError('Integrity check failed')
        if db.execute('SELECT COUNT(*) FROM fact_drug_registry').fetchone()[0] != len(grls) or db.execute('SELECT COUNT(*) FROM fact_price_registry').fetchone()[0] != len(prices):
            raise ValueError('Registry row count mismatch')
    return {'grls_rows': len(grls), 'known_registration_ids': len(registration_ids), 'price_rows': len(prices),
            'price_status_counts': {k: int(v) for k,v in prices.status.value_counts().items()}}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--grls', type=Path, required=True)
    p.add_argument('--prices', type=Path, required=True)
    args = p.parse_args()
    source = ROOT/'data/local_db/cardiopharm.sqlite'
    if not source.is_file():
        p.error('Local database not found')
    frames = [pd.read_csv(f, dtype=str, keep_default_na=False) for f in (args.grls,args.prices)]
    with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=rw',uri=True)) as db:
        report = load_registries(db, *frames)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
