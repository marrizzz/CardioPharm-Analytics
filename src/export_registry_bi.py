"""Export independent, private registry tables for Power BI."""
import csv
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERIES = {
    'fact_drug_registry': '''SELECT registry_row_id,mnn_id,registration_id,
        form_normalized,strength_value,strength_unit FROM fact_drug_registry ORDER BY registry_row_id''',
    'fact_price_registry': '''SELECT price_row_id,mnn_id,form_normalized,strength_value,strength_unit,
        consumer_pack_size,consumer_pack_unit,registered_price,effective_from,effective_to,record_status
        FROM fact_price_registry ORDER BY price_row_id''',
    'grls_manufacturer_links': '''SELECT r.registry_row_id,r.mnn_id,r.registration_id,b.manufacturer_id
        FROM fact_drug_registry r LEFT JOIN bridge_registry_manufacturer b USING(registry_row_id)
        ORDER BY r.registry_row_id,b.manufacturer_id''',
}


def export_registry_tables(db):
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('Invalid foreign keys')
    if any(not db.execute('SELECT 1 FROM '+t+' LIMIT 1').fetchone()
           for t in ('fact_drug_registry','fact_price_registry')):
        raise ValueError('Both verified registries must be loaded; no registry export generated')
    tables = {}
    for name, query in QUERIES.items():
        cursor = db.execute(query)
        fields = [c[0] for c in cursor.description]
        tables[name] = (fields, cursor.fetchall())
    for name in ('fact_drug_registry','fact_price_registry'):
        fields, rows = tables[name]
        expected = db.execute('SELECT COUNT(*) FROM '+name).fetchone()[0]
        if len(rows) != expected or len({r[0] for r in rows}) != expected:
            raise ValueError('Registry row count mismatch')
    drug_rows = tables['fact_drug_registry'][1]
    links = tables['grls_manufacturer_links'][1]
    if {(r[0],r[1],r[2]) for r in links} != {(r[0],r[1],r[2]) for r in drug_rows}:
        raise ValueError('Manufacturer export lost registry records')
    return tables


def main():
    source = ROOT/'data/local_db/cardiopharm.sqlite'
    if not source.is_file():
        raise SystemExit('Local database not found')
    with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        tables = export_registry_tables(db)
    out = ROOT/'data/local_db/power_bi_registries'
    out.mkdir(exist_ok=False)
    try:
        for name, (fields, rows) in tables.items():
            with (out/(name+'.csv')).open('x',encoding='utf-8-sig',newline='') as f:
                writer = csv.writer(f)
                writer.writerow(fields)
                writer.writerows(rows)
    except BaseException:
        for name in tables:
            (out/(name+'.csv')).unlink(missing_ok=True)
        out.rmdir()
        raise
    print('Private registry tables saved')


if __name__ == '__main__':
    main()
