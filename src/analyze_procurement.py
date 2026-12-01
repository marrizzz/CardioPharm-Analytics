"""Local procurement summaries and price sensitivity; no source rows are exported."""
import argparse
import json
import sqlite3
from decimal import Decimal
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def records(frame):
    return json.loads(frame.to_json(orient='records', force_ascii=False))


def describe(prices):
    s = prices.astype(float)
    return dict(n=len(s), mean=s.mean(), median=s.median(), minimum=s.min(),
                maximum=s.max(), q1=s.quantile(.25), q3=s.quantile(.75),
                variance=s.var(ddof=1), std=s.std(ddof=1))


def complete(row):
    if pd.isna(row.quantity) or pd.isna(row.amount_kopecks):
        return False
    q, p = Decimal(str(row.quantity)), Decimal(str(row.unit_price))
    # Цена единицы и сумма показаны с точностью до копейки. При умножении
    # ошибка округления цены накапливается на каждой купленной единице.
    tolerance_kopecks = (q + 1) / 2
    return q > 0 and row.amount_kopecks >= 0 and abs(q*p*100-Decimal(int(row.amount_kopecks))) <= tolerance_kopecks


def price_stats(frame, groups):
    # A local, manually confirmed grouping is mandatory; the parser's flag alone is insufficient.
    if list(groups.columns) != ['item_id', 'price_group'] or groups.item_id.duplicated().any():
        raise ValueError('Expected unique item_id and price_group columns')
    if groups.price_group.isna().any() or groups.price_group.astype(str).str.strip().eq('').any():
        raise ValueError('Empty price group')
    if not groups.item_id.isin(frame.item_id).all():
        raise ValueError('Unknown or non-target item in price groups')
    joined = frame.merge(groups, on='item_id', validate='one_to_one')
    for _, repeat in frame[frame.unresolved_exact_repeat.eq(1)].groupby(['contract_id','repeat_group_id']):
        selected = groups[groups.item_id.isin(repeat.item_id)]
        if len(selected) and (len(selected) != len(repeat) or selected.price_group.nunique() != 1):
            raise ValueError('All rows of a repeat group must have the same price approval')
    keys = ['mnn_id', 'form_normalized', 'strength_value', 'strength_unit', 'unit_normalized',
            'consumer_pack_size', 'consumer_pack_unit']
    out = []
    for name, g in joined.groupby('price_group'):
        if g[keys].nunique(dropna=False).gt(1).any() or not g.price_attributes_complete.eq(1).all():
            raise ValueError('Incompatible or incomplete price group')
        if g[keys[:5]].isna().any().any() or g.strength_value.le(0).any():
            raise ValueError('Incomplete essential price attributes')
        a = g[g.unit_price.notna() & g.unit_price.gt(0)]
        b = a[a.apply(complete, axis=1).astype(bool)] if len(a) else a
        da, db = describe(a.unit_price), describe(b.unit_price)
        q = sum((Decimal(str(x)) for x in b.quantity), Decimal(0))
        weighted = float(Decimal(sum(int(x) for x in b.amount_kopecks))/100/q) if q else None
        row = dict(price_group=str(name), group_rows=len(g), both_missing_rows=int((g.quantity.isna() & g.amount_kopecks.isna()).sum()),
                   weighted_price_a=weighted, weighted_price_b=weighted)
        for k in da:
            x, y = da[k], db[k]
            row['a_'+k], row['b_'+k] = x, y
            row['delta_'+k] = y-x
            row['relative_pct_'+k] = (y-x)/x*100 if pd.notna(x) and x != 0 else None
        out.append(row)
    return records(pd.DataFrame(out))


def analyze(db, groups=None):
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('Invalid foreign keys')
    if db.execute('SELECT 1 FROM v_invalid_repeat_groups LIMIT 1').fetchone():
        raise ValueError('Invalid repeat groups')
    frame = pd.read_sql_query('SELECT * FROM v_target_items ORDER BY item_id', db)
    if frame.empty:
        raise ValueError('No target items; real database not loaded')
    # Pandas nullable integer preserves exact cents, including missing amounts.
    frame['amount_kopecks'] = pd.Series([r[0] for r in db.execute('SELECT amount_kopecks FROM v_target_items ORDER BY item_id')], dtype='Int64')
    alt = pd.concat([frame[frame.unresolved_exact_repeat.eq(0)], frame[frame.unresolved_exact_repeat.eq(1)].drop_duplicates(['contract_id','repeat_group_id'])])
    def metrics(f):
        amounts = [int(x) for x in f.amount_kopecks.dropna()]
        return len(f), f.contract_id.nunique(), len(amounts), sum(amounts) if amounts else None
    actual = [tuple(r) for r in db.execute('SELECT item_count,contract_count,known_amount_rows,known_amount_kopecks FROM v_repeat_sensitivity ORDER BY scenario')]
    if actual != [metrics(frame), metrics(alt)]:
        raise ValueError('SQL and Pandas repeat metrics differ')
    report = {}
    for name in ('v_procurement_total','v_procurement_mnn','v_procurement_month_region','v_procurement_supplier','v_repeat_sensitivity'):
        cursor = db.execute('SELECT * FROM '+name)
        report[name] = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor]
    for key, expression in [('mnn','mnn_id'),('region','region'),('month','substr(contract_date,1,7)'),('customer','customer_id')]:
        sql = f'''SELECT {expression} AS segment, COUNT(*) AS rows,
            COUNT(CASE WHEN quantity IS NULL AND amount_kopecks IS NULL THEN 1 END) AS both_missing,
            COUNT(CASE WHEN quantity IS NULL OR amount_kopecks IS NULL THEN 1 END) AS any_missing,
            SUM(amount_kopecks) AS known_amount_kopecks
            FROM v_target_items JOIN fact_contracts USING(contract_id)
            LEFT JOIN dim_customer USING(customer_id) GROUP BY {expression}'''
        cursor = db.execute(sql)
        report['missing_'+key] = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor]
    report['price_status'] = 'confirmed_groups_only' if groups is not None else 'not_calculated_without_confirmed_groups'
    if groups is not None:
        report['price_keep_all'] = price_stats(frame, groups)
        report['price_keep_one'] = price_stats(alt, groups[groups.item_id.isin(alt.item_id)])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--price-groups', type=Path)
    args = parser.parse_args()
    path = ROOT/'data/local_db/cardiopharm.sqlite'
    if not path.is_file():
        parser.error('Local database not found; no figures generated')
    groups = pd.read_csv(args.price_groups) if args.price_groups else None
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True) as db:
        report = analyze(db, groups)
    output = ROOT/'data/local_db/procurement_analysis.json'
    with output.open('x',encoding='utf-8') as f:
        json.dump(report,f,ensure_ascii=False,indent=2,allow_nan=False)
    print('Local analytical summary saved')


if __name__ == '__main__':
    main()
