"""Prepare private Power BI inputs from a validated local procurement database."""
import argparse
import csv
import sqlite3
from pathlib import Path
from contextlib import closing
import pandas as pd
from src.analyze_procurement import analyze, complete

ROOT = Path(__file__).resolve().parents[1]


def export_tables(db, groups=None):
    report = analyze(db, groups)
    cursor = db.execute('''WITH supplier AS (
        SELECT contract_id, CASE WHEN COUNT(*)=1 THEN MIN(supplier_id) END AS supplier_id,
               COUNT(*) AS supplier_count
        FROM bridge_contract_supplier GROUP BY contract_id
    ), ranked AS (
        SELECT *, ROW_NUMBER() OVER (PARTITION BY contract_id, repeat_group_id ORDER BY item_id) AS rn
        FROM v_target_items
    )
    SELECT i.item_id, i.contract_id, i.mnn_id, c.contract_date, c.customer_id, d.region,
           s.supplier_id, COALESCE(s.supplier_count,0) AS supplier_count,
           i.quantity, i.unit_price, i.amount_kopecks, i.needs_review,
           i.unresolved_exact_repeat, i.repeat_group_id,
           CASE WHEN i.unresolved_exact_repeat=0 OR i.rn=1 THEN 1 ELSE 0 END AS keep_one
    FROM ranked i JOIN fact_contracts c USING(contract_id)
    LEFT JOIN dim_customer d USING(customer_id)
    LEFT JOIN supplier s USING(contract_id) ORDER BY i.item_id''')
    fields = [c[0] for c in cursor.description]
    rows = [dict(zip(fields, r)) for r in cursor]
    approval = dict(zip(groups.item_id, groups.price_group)) if groups is not None else {}
    for r in rows:
        group = approval.get(r['item_id'])
        r['price_group'] = str(group) if group is not None else None
        r['price_a'] = int(group is not None and r['unit_price'] is not None and r['unit_price'] > 0)
        r['price_b'] = int(r['price_a'] and complete(pd.Series(r)))
        r['both_missing'] = int(r['quantity'] is None and r['amount_kopecks'] is None)
    # One row per item per scenario. DAX measures require exactly one scenario.
    fact = [dict(r, scenario='A_keep_all') for r in rows]
    fact += [dict(r, scenario='B_keep_one') for r in rows if r['keep_one']]
    for s in report['v_repeat_sensitivity']:
        part = [r for r in fact if r['scenario']==s['scenario']]
        amounts = [r['amount_kopecks'] for r in part if r['amount_kopecks'] is not None]
        actual = (len(part), len({r['contract_id'] for r in part}), len(amounts), sum(amounts) if amounts else None)
        expected = tuple(s[k] for k in ('item_count','contract_count','known_amount_rows','known_amount_kopecks'))
        if actual != expected:
            raise ValueError('Power BI export differs from SQL')
    mnn = [dict(zip(('mnn_id','mnn_name','pharmacological_class'),r)) for r in db.execute('SELECT * FROM dim_mnn ORDER BY mnn_id')]
    return {'fact_procurement': fact, 'dim_mnn': mnn,
            'dim_scenario': [{'scenario':s} for s in ('A_keep_all','B_keep_one')]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--price-groups', type=Path)
    args = p.parse_args()
    source = ROOT/'data/local_db/cardiopharm.sqlite'
    if not source.is_file():
        p.error('Local database not found')
    groups = pd.read_csv(args.price_groups, dtype={'price_group':str}) if args.price_groups else None
    with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        tables = export_tables(db, groups)
    out = ROOT/'data/local_db/power_bi'
    out.mkdir(exist_ok=False)
    for name, rows in tables.items():
        with (out/(name+'.csv')).open('x', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print('Private Power BI inputs saved')


if __name__ == '__main__':
    main()
