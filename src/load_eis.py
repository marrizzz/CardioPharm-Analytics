"""Import normalized EIS rows into the local SQLite database."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
TARGET = "Целевое МНН"
NAMES = (
    "Амиодарон", "Соталол", "Пропафенон", "Лаппаконитина гидробромид",
    "Бисопролол", "Метопролол", "Пропранолол", "Верапамил", "Дилтиазем",
)
REQUIRED = ("contract", "amount", "quantity", "unit_price")
OPTIONAL = ("date", "customer", "region", "supplier")
NORMALIZED = (
    "match_status", "mnn_normalized", "needs_review", "price_attributes_complete",
    "unresolved_exact_repeat", "form_normalized", "strength_value",
    "strength_unit_normalized", "unit_normalized", "consumer_pack_size",
    "consumer_pack_unit",
)


def val(value):
    if pd.isna(value):
        return None
    return str(value).strip() or None


def num(value):
    text = val(value)
    if text is None:
        return None
    for space in (" ", "\u00a0", "\u202f"):
        text = text.replace(space, "")
    try:
        number = Decimal(text.replace(",", "."))
    except InvalidOperation:
        raise ValueError("Некорректное число") from None
    if not number.is_finite():
        raise ValueError("Неконечное число")
    return number


def cents(value):
    number = num(value)
    if number is None:
        return None
    # Integer arithmetic avoids rounding the source amount.
    numerator, denominator = number.as_integer_ratio()
    result, remainder = divmod(numerator * 100, denominator)
    if remainder or not -(2**63) <= result < 2**63:
        raise ValueError("Сумма не представима целым числом копеек")
    return result


def flag(value):
    text = (val(value) or "").casefold()
    if text not in ("true", "false"):
        raise ValueError("Неизвестный логический признак")
    return int(text == "true")


def numeric(value):
    number = num(value)
    return str(number) if number is not None else None


def lookup(pool, key):
    if key is None:
        return None
    if key not in pool:
        pool[key] = len(pool) + 1
    return pool[key]


def reconcile(pool, key, values):
    old = pool.get(key, (None,) * len(values))
    result = []
    for previous, current in zip(old, values):
        if previous is not None and current is not None and previous != current:
            raise ValueError("Противоречивые реквизиты одного идентификатора")
        result.append(previous if previous is not None else current)
    pool[key] = tuple(result)


def validate_config(frame, cfg):
    columns = cfg["columns"]
    groups = cfg["repeat_fields"]
    if set(columns) - set(REQUIRED + OPTIONAL) or not set(REQUIRED) <= set(columns):
        raise ValueError("Проверьте карту полей")
    if not isinstance(groups, list) or not groups or len(set(groups)) != len(groups):
        raise ValueError("Проверьте полный ключ повторов")
    if len(set(columns.values())) != len(columns):
        raise ValueError("Повтор полей в карте")
    required = set(columns.values()) | set(groups) | set(NORMALIZED)
    if not required <= set(frame.columns):
        raise ValueError("В CSV отсутствуют поля из карты или нормализации")
    if "region" in columns and "customer" not in columns:
        raise ValueError("Для региона нужен идентификатор заказчика")


def read_field(row, columns, name):
    return val(row[columns[name]]) if name in columns else None


def prepare_rows(frame, cfg, mnn):
    columns = cfg["columns"]
    groups = cfg["repeat_fields"]
    contracts, customers, suppliers, repeat_ids = {}, {}, {}, {}
    contract_meta, customer_meta = {}, {}
    links, items = set(), []
    for item_id, row in enumerate(frame.to_dict("records"), 1):
        contract = lookup(contracts, read_field(row, columns, "contract"))
        if contract is None:
            raise ValueError("Пустой идентификатор контракта")
        customer = lookup(customers, read_field(row, columns, "customer"))
        supplier = lookup(suppliers, read_field(row, columns, "supplier"))
        region = read_field(row, columns, "region")
        if customer is not None:
            reconcile(customer_meta, customer, (region,))
        elif region is not None:
            raise ValueError("Регион без заказчика")
        day = read_field(row, columns, "date")
        if day is not None:
            date_format = cfg.get("date_format", "%Y-%m-%d")
            day = datetime.strptime(day, date_format).date().isoformat()
        reconcile(contract_meta, contract, (customer, day))
        if supplier is not None:
            links.add((contract, supplier))

        status = row["match_status"]
        composition = val(row["mnn_normalized"])
        mnn_id = mnn.get(composition) if status == TARGET else None
        if status == TARGET and mnn_id is None:
            raise ValueError("Неизвестное целевое МНН")
        repeat = flag(row["unresolved_exact_repeat"])
        key = tuple(str(row[field]) for field in groups)
        if repeat and not any(val(value) for value in key):
            raise ValueError("Пустой ключ спорной группы")
        repeat_id = lookup(repeat_ids, (contract, key)) if repeat else None
        items.append((
            item_id, contract, mnn_id, status, composition,
            val(row["form_normalized"]), numeric(row["strength_value"]),
            val(row["strength_unit_normalized"]), val(row["unit_normalized"]),
            numeric(row["consumer_pack_size"]), val(row["consumer_pack_unit"]),
            numeric(read_field(row, columns, "quantity")),
            numeric(read_field(row, columns, "unit_price")),
            cents(read_field(row, columns, "amount")),
            flag(row["needs_review"]), flag(row["price_attributes_complete"]),
            repeat, repeat_id,
        ))
    days = sorted({value[1] for value in contract_meta.values() if value[1]})
    return {
        "dim_customer": [(key, value[0]) for key, value in customer_meta.items()],
        "dim_supplier": [(key,) for key in suppliers.values()],
        "dim_date": [(day,) for day in days],
        "fact_contracts": [(key, *value) for key, value in contract_meta.items()],
        "bridge_contract_supplier": sorted(links),
        "fact_procurement_items": items,
    }


def sum_known(series):
    values = [int(value) for value in series if pd.notna(value)]
    return sum(values) if values else None


def metrics(frame, contract_column):
    return (
        len(frame), frame[contract_column].map(val).nunique(),
        int(frame["_cents"].notna().sum()), sum_known(frame["_cents"]),
    )


def check_totals(db, frame, cfg):
    columns = cfg["columns"]
    contract_column = columns["contract"]
    raw = frame[frame.match_status.eq(TARGET)].copy()
    raw["_cents"] = pd.Series(
        [cents(value) for value in raw[columns["amount"]]],
        index=raw.index, dtype=object,
    )
    both_missing = 0
    for quantity, amount in zip(raw[columns["quantity"]], raw["_cents"]):
        if num(quantity) is None and pd.isna(amount):
            both_missing += 1
    expected = (*metrics(raw, contract_column), both_missing)
    if db.execute("SELECT * FROM v_procurement_total").fetchone() != expected:
        raise ValueError("Расхождение итогов SQL и Pandas")

    by_mnn = {}
    for name, group in raw.groupby("mnn_normalized"):
        count, contracts, _, amount = metrics(group, contract_column)
        by_mnn[name] = (count, contracts, amount)
    actual = db.execute("""
        SELECT mnn_name, item_count, contract_count, known_amount_kopecks
        FROM v_procurement_mnn
    """)
    if by_mnn != {row[0]: row[1:] for row in actual}:
        raise ValueError("Расхождение групп МНН SQL и Pandas")

    repeat = raw.unresolved_exact_repeat.map(flag).astype(bool)
    fields = list(dict.fromkeys([contract_column, *cfg["repeat_fields"]]))
    alternative = pd.concat([raw[~repeat], raw[repeat].drop_duplicates(fields)])
    alternate_metrics = metrics(alternative, contract_column)
    actual = db.execute("""
        SELECT item_count, contract_count, known_amount_rows, known_amount_kopecks
        FROM v_repeat_sensitivity WHERE scenario = 'B_keep_one'
    """).fetchone()
    if actual != alternate_metrics:
        raise ValueError("Расхождение сценария кратности SQL и Pandas")
    if db.execute("SELECT COUNT(*) FROM fact_procurement_items").fetchone()[0] != len(frame):
        raise ValueError("Потеря товарных строк")
    return {
        "rows": len(frame), "target_rows": expected[0],
        "target_contracts": expected[1], "known_amount_rows": expected[2],
        "known_amount_kopecks": expected[3], "both_missing_rows": expected[4],
        "alternative_amount_kopecks": alternate_metrics[3],
    }


def load(db, df, cfg):
    validate_config(df, cfg)
    mnn = {name: index for index, name in enumerate(NAMES, 1)}
    tables = prepare_rows(df, cfg, mnn)
    for name in ("schema.sql", "procurement_views.sql"):
        db.executescript((ROOT / "sql" / name).read_text(encoding="utf-8"))
    db.executemany("INSERT INTO dim_mnn(mnn_id,mnn_name) VALUES (?,?)",
                   [(index, name) for name, index in mnn.items()])
    for table, rows in tables.items():
        if rows:
            placeholders = ",".join(["?"] * len(rows[0]))
            db.executemany(f"INSERT INTO {table} VALUES ({placeholders})", rows)
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Не пройдена проверка связей")
    if db.execute("SELECT 1 FROM v_invalid_repeat_groups LIMIT 1").fetchone():
        raise ValueError("Не пройдена проверка групп повторов")
    return check_totals(db, df, cfg)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--list-columns", action="store_true")
    args = parser.parse_args()
    source = ROOT / "data/private/eis/normalized_items.csv.gz"
    frame = pd.read_csv(source, dtype=str, keep_default_na=False)
    if args.list_columns:
        print(json.dumps(frame.columns.tolist(), ensure_ascii=False))
        return
    if args.config is None:
        parser.error("Укажите --config с проверенной локальной картой полей")
    cfg = json.loads(args.config.read_text(encoding="utf-8-sig"))
    output = ROOT / "data/local_db/cardiopharm.sqlite"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.touch(exist_ok=False)
    try:
        with closing(sqlite3.connect(output)) as db:
            with db:
                report = load(db, frame, cfg)
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
