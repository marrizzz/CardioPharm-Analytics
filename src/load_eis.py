"""Local import of normalized EIS rows; never exports source identifiers."""
import argparse
import json
import sqlite3
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
TARGET = 'Целевое МНН'
NAMES = ('Амиодарон', 'Соталол', 'Пропафенон', 'Лаппаконитина гидробромид',
         'Бисопролол', 'Метопролол', 'Пропранолол', 'Верапамил', 'Дилтиазем')
REQUIRED = ('contract', 'amount', 'quantity', 'unit_price')
OPTIONAL = ('date', 'customer', 'region', 'supplier')
NORMALIZED = ('match_status', 'mnn_normalized', 'needs_review', 'price_attributes_complete',
              'unresolved_exact_repeat', 'form_normalized', 'strength_value',
              'strength_unit_normalized', 'unit_normalized', 'consumer_pack_size', 'consumer_pack_unit')


def val(s):
    return str(s).strip() if pd.notna(s) and str(s).strip() else None


def num(s):
    if val(s) is None:
        return None
    try:
        d = Decimal(val(s).replace(' ', '').replace('\u00a0', '').replace('\u202f', '').replace(',', '.'))
    except InvalidOperation:
        raise ValueError('Некорректное число') from None
    if not d.is_finite():
        raise ValueError('Неконечное число')
    return d


def cents(s):
    d = num(s)
    if d is None:
        return None
    numerator, denominator = d.as_integer_ratio()
    c, remainder = divmod(numerator * 100, denominator)
    if remainder or not -(2**63) <= c < 2**63:
        raise ValueError('Сумма не представима целым числом копеек')
    return int(c)


def flag(s):
    f = (val(s) or '').casefold()
    if f not in ('true', 'false'):
        raise ValueError('Неизвестный логический признак')
    return int(f == 'true')


def load(db, df, cfg):
    columns = cfg['columns']
    groups = cfg['repeat_fields']
    if (set(columns) - set(REQUIRED + OPTIONAL) or not set(REQUIRED) <= set(columns)
            or not groups or not isinstance(groups, list) or len(set(groups)) != len(groups)
            or len(set(columns.values())) != len(columns)):
        raise ValueError('Проверьте карту полей и полный ключ повторов')
    if not set([*columns.values(), *groups, *NORMALIZED]) <= set(df.columns):
        raise ValueError('В CSV отсутствуют поля из карты или нормализации')
    if 'region' in columns and 'customer' not in columns:
        raise ValueError('Для региона нужен идентификатор заказчика')
    for name in ('schema.sql', 'procurement_views.sql'):
        db.executescript((ROOT / 'sql' / name).read_text(encoding='utf-8'))
    mnn = {n: i for i, n in enumerate(NAMES, 1)}
    db.executemany('INSERT INTO dim_mnn(mnn_id,mnn_name) VALUES (?,?)', [(i,n) for n,i in mnn.items()])
    contracts, customers, suppliers, repeat_ids = {}, {}, {}, {}
    def lookup(pool, key):
        return pool.setdefault(key, len(pool)+1) if key is not None else None
    def read(row, name):
        return val(row[columns[name]]) if name in columns else None
    def reconcile(pool, key, new):
        old = pool.get(key, (None,) * len(new))
        if any(a is not None and b is not None and a != b for a,b in zip(old,new)):
            raise ValueError('Противоречивые реквизиты одного идентификатора')
        pool[key] = tuple(a if a is not None else b for a,b in zip(old,new))
    contract_meta, customer_meta, links, items = {}, {}, set(), []
    for i, row in enumerate(df.to_dict('records'), 1):
        c = lookup(contracts, read(row, 'contract'))
        if c is None:
            raise ValueError('Пустой идентификатор контракта')
        cust = lookup(customers, read(row, 'customer'))
        supplier = lookup(suppliers, read(row, 'supplier'))
        region = read(row, 'region')
        if cust is not None:
            reconcile(customer_meta, cust, (region,))
        elif region is not None:
            raise ValueError('Регион без заказчика')
        day = read(row, 'date')
        if day is not None:
            day = datetime.strptime(day, cfg.get('date_format', '%Y-%m-%d')).date().isoformat()
        reconcile(contract_meta, c, (cust, day))
        if supplier is not None:
            links.add((c,supplier))
        status, composition = row['match_status'], val(row['mnn_normalized'])
        mid = mnn[composition] if status == TARGET and composition in mnn else None
        if status == TARGET and mid is None:
            raise ValueError('Неизвестное целевое МНН')
        repeat = flag(row['unresolved_exact_repeat'])
        key = tuple(str(row[k]) for k in groups)
        if repeat and not any(val(x) for x in key):
            raise ValueError('Пустой ключ спорной группы')
        rid = lookup(repeat_ids, (c, key)) if repeat else None
        def numeric(s):
            n = num(s)
            return str(n) if n is not None else None
        items.append((i,c,mid,status,composition,val(row['form_normalized']),numeric(row['strength_value']),
                      val(row['strength_unit_normalized']),val(row['unit_normalized']),numeric(row['consumer_pack_size']),
                      val(row['consumer_pack_unit']),numeric(read(row,'quantity')),numeric(read(row,'unit_price')),
                      cents(read(row,'amount')),flag(row['needs_review']),flag(row['price_attributes_complete']),repeat,rid))
    db.executemany('INSERT INTO dim_customer VALUES (?,?)', [(k,v[0]) for k,v in customer_meta.items()])
    db.executemany('INSERT INTO dim_supplier VALUES (?)', [(i,) for i in suppliers.values()])
    db.executemany('INSERT INTO dim_date VALUES (?)', [(d,) for d in sorted({v[1] for v in contract_meta.values() if v[1]})])
    db.executemany('INSERT INTO fact_contracts VALUES (?,?,?)', [(k,*v) for k,v in contract_meta.items()])
    db.executemany('INSERT INTO bridge_contract_supplier VALUES (?,?)', sorted(links))
    db.executemany('INSERT INTO fact_procurement_items VALUES ('+','.join(['?']*18)+')', items)
    if db.execute('PRAGMA foreign_key_check').fetchone() or db.execute('SELECT 1 FROM v_invalid_repeat_groups LIMIT 1').fetchone():
        raise ValueError('Не пройдена проверка связей или групп повторов')
    # Independent Pandas aggregation from the source, preserving missing amounts.
    raw = df[df['match_status'].eq(TARGET)].copy()
    raw['_cents'] = pd.Series([cents(s) for s in raw[columns['amount']]], index=raw.index, dtype=object)
    def sum_known(series):
        values = [int(x) for x in series if pd.notna(x)]
        return sum(values) if values else None
    def metrics(frame):
        return (len(frame), frame[columns['contract']].map(val).nunique(), int(frame['_cents'].notna().sum()), sum_known(frame['_cents']))
    expected = (*metrics(raw), int(sum(num(q) is None and pd.isna(a) for q,a in zip(raw[columns['quantity']],raw['_cents']))))
    if db.execute('SELECT * FROM v_procurement_total').fetchone() != expected:
        raise ValueError('Расхождение итогов SQL и Pandas')
    by_mnn = {k: (len(g),g[columns['contract']].map(val).nunique(),sum_known(g['_cents'])) for k,g in raw.groupby('mnn_normalized')}
    if by_mnn != {r[0]:r[1:] for r in db.execute('SELECT mnn_name,item_count,contract_count,known_amount_kopecks FROM v_procurement_mnn')}:
        raise ValueError('Расхождение групп МНН SQL и Pandas')
    mask = raw['unresolved_exact_repeat'].map(flag).astype(bool)
    kept = raw[mask].drop_duplicates(subset=list(dict.fromkeys([columns['contract'], *groups])))
    alternative = pd.concat([raw[~mask], kept])
    if db.execute("SELECT item_count,contract_count,known_amount_rows,known_amount_kopecks FROM v_repeat_sensitivity WHERE scenario='B_keep_one'").fetchone() != metrics(alternative):
        raise ValueError('Расхождение сценария кратности SQL и Pandas')
    if db.execute('SELECT COUNT(*) FROM fact_procurement_items').fetchone()[0] != len(df):
        raise ValueError('Потеря товарных строк')
    return dict(rows=len(df), target_rows=expected[0], target_contracts=expected[1], known_amount_rows=expected[2],
                known_amount_kopecks=expected[3], both_missing_rows=expected[4], alternative_amount_kopecks=metrics(alternative)[3])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', type=Path)
    p.add_argument('--list-columns', action='store_true')
    args = p.parse_args()
    source = ROOT / 'data/private/eis/normalized_items.csv.gz'
    df = pd.read_csv(source, dtype=str, keep_default_na=False)
    if args.list_columns:
        print(json.dumps(df.columns.tolist(), ensure_ascii=False))
        return
    if args.config is None:
        p.error('Укажите --config с проверенной локальной картой полей')
    cfg = json.loads(args.config.read_text(encoding='utf-8-sig'))
    folder = ROOT / 'data/local_db'
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / 'cardiopharm.sqlite'
    # Exclusive creation; never replaces a previous local database.
    output.touch(exist_ok=False)
    try:
        with sqlite3.connect(output) as db:
            report = load(db, df, cfg)
        db.close()
    except BaseException:
        if 'db' in locals():
            db.close()
        output.unlink(missing_ok=True)
        raise
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
