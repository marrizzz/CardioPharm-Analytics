import argparse
import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data/local_db/cardiopharm.sqlite"


def describe(prices):
    prices = prices.astype(float)
    return {
        "n": len(prices), "mean": prices.mean(), "median": prices.median(),
        "minimum": prices.min(), "maximum": prices.max(),
        "q1": prices.quantile(0.25), "q3": prices.quantile(0.75),
        "variance": prices.var(ddof=1), "std": prices.std(ddof=1),
    }


def complete(row):
    """Check whether quantity and price agree with the total amount."""
    if pd.isna(row.quantity) or pd.isna(row.unit_price):
        return False
    if pd.isna(row.amount_kopecks):
        return False
    quantity = Decimal(str(row.quantity))
    price = Decimal(str(row.unit_price))
    amount = int(row.amount_kopecks)
    # Allow for rounding of the unit price and total to kopecks.
    tolerance = (quantity + 1) / 2
    difference = abs(quantity * price * 100 - amount)
    return quantity > 0 and amount >= 0 and difference <= tolerance


def validate_groups(items, groups):
    if list(groups.columns) != ["item_id", "price_group"]:
        raise ValueError("Expected item_id and price_group columns")
    if groups.item_id.duplicated().any():
        raise ValueError("Duplicate item_id in price groups")
    if groups.price_group.isna().any():
        raise ValueError("Missing price group")
    if groups.price_group.astype(str).str.strip().eq("").any():
        raise ValueError("Empty price group")
    if not groups.item_id.isin(items.item_id).all():
        raise ValueError("Unknown item in price groups")

    repeats = items[items.unresolved_exact_repeat == 1]
    for _, repeat in repeats.groupby(["contract_id", "repeat_group_id"]):
        selected = groups[groups.item_id.isin(repeat.item_id)]
        if selected.empty:
            continue
        if len(selected) != len(repeat) or selected.price_group.nunique() != 1:
            raise ValueError("Repeat group has inconsistent price approval")


def price_stats(items, groups):
    validate_groups(items, groups)
    joined = items.merge(groups, on="item_id", validate="one_to_one")
    keys = [
        "mnn_id", "form_normalized", "strength_value", "strength_unit",
        "unit_normalized", "consumer_pack_size", "consumer_pack_unit",
    ]
    results = []
    for name, group in joined.groupby("price_group"):
        if group[keys].nunique(dropna=False).gt(1).any():
            raise ValueError("Incompatible price group")
        if not group.price_attributes_complete.eq(1).all():
            raise ValueError("Incomplete price attributes")
        if group[keys[:5]].isna().any().any():
            raise ValueError("Missing essential price attributes")
        if group.strength_value.le(0).any():
            raise ValueError("Non-positive strength")

        prices = group[group.unit_price > 0]
        checked = prices
        if not prices.empty:
            checked = prices[prices.apply(complete, axis=1).astype(bool)]

        stats_a = describe(prices.unit_price)
        stats_b = describe(checked.unit_price)
        quantity = Decimal(0)
        amount = 0
        for row in checked.itertuples():
            quantity += Decimal(str(row.quantity))
            amount += int(row.amount_kopecks)
        weighted = float(Decimal(amount) / 100 / quantity) if quantity else None
        missing = group.quantity.isna() & group.amount_kopecks.isna()
        result = {
            "price_group": str(name), "group_rows": len(group),
            "both_missing_rows": int(missing.sum()),
            "weighted_price_a": weighted, "weighted_price_b": weighted,
        }
        for metric in stats_a:
            before = stats_a[metric]
            after = stats_b[metric]
            result["a_" + metric] = before
            result["b_" + metric] = after
            result["delta_" + metric] = after - before
            relative = None
            if pd.notna(before) and before != 0:
                relative = (after - before) / before * 100
            result["relative_pct_" + metric] = relative
        results.append(result)
    # Convert missing statistics (NaN) to JSON null.
    return json.loads(pd.DataFrame(results).to_json(orient="records"))


def query_records(db, query):
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    return [dict(row) for row in cursor.execute(query)]


def scenario_metrics(items):
    amounts = items.amount_kopecks.dropna().tolist()
    return (
        len(items), items.contract_id.nunique(), len(amounts),
        sum(amounts) if amounts else None,
    )


def analyze(db, groups=None):
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Invalid foreign keys")
    if db.execute("SELECT 1 FROM v_invalid_repeat_groups LIMIT 1").fetchone():
        raise ValueError("Invalid repeat groups")
    items = pd.read_sql_query("SELECT * FROM v_target_items ORDER BY item_id", db)
    if items.empty:
        raise ValueError("No target items; real database not loaded")
    # Keep integer kopecks exact even if some amounts are missing.
    amounts = db.execute("SELECT amount_kopecks FROM v_target_items ORDER BY item_id")
    items["amount_kopecks"] = pd.Series([row[0] for row in amounts], dtype="Int64")
    repeats = items.unresolved_exact_repeat == 1
    unique_repeats = items[repeats].drop_duplicates(["contract_id", "repeat_group_id"])
    alternative = pd.concat([items[~repeats], unique_repeats])
    query = """
        SELECT item_count, contract_count, known_amount_rows, known_amount_kopecks
        FROM v_repeat_sensitivity ORDER BY scenario
    """
    actual = [tuple(row) for row in db.execute(query)]
    expected = [scenario_metrics(items), scenario_metrics(alternative)]
    if actual != expected:
        raise ValueError("SQL and Pandas repeat metrics differ")

    report = {}
    views = [
        "v_procurement_total", "v_procurement_mnn", "v_procurement_month_region",
        "v_procurement_supplier", "v_repeat_sensitivity",
    ]
    for view in views:
        report[view] = query_records(db, f"SELECT * FROM {view}")
    segments = {
        "mnn": "mnn_id", "region": "region",
        "month": "substr(contract_date,1,7)", "customer": "customer_id",
    }
    for name, column in segments.items():
        query = f"""
            SELECT {column} AS segment, COUNT(*) AS rows,
                COUNT(CASE WHEN quantity IS NULL AND amount_kopecks IS NULL
                           THEN 1 END) AS both_missing,
                COUNT(CASE WHEN quantity IS NULL OR amount_kopecks IS NULL
                           THEN 1 END) AS any_missing,
                SUM(amount_kopecks) AS known_amount_kopecks
            FROM v_target_items JOIN fact_contracts USING(contract_id)
            LEFT JOIN dim_customer USING(customer_id)
            GROUP BY {column}
        """
        report["missing_" + name] = query_records(db, query)
    if groups is None:
        report["price_status"] = "not_calculated_without_confirmed_groups"
    else:
        report["price_status"] = "confirmed_groups_only"
        report["price_keep_all"] = price_stats(items, groups)
        kept_groups = groups[groups.item_id.isin(alternative.item_id)]
        report["price_keep_one"] = price_stats(alternative, kept_groups)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--price-groups", type=Path)
    args = parser.parse_args()
    if not DB_PATH.is_file():
        parser.error("Local database not found")
    groups = None
    if args.price_groups:
        groups = pd.read_csv(args.price_groups, dtype={"price_group": str})
    with closing(sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True)) as db:
        report = analyze(db, groups)
    output = DB_PATH.parent / "procurement_analysis.json"
    with output.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2, allow_nan=False)
    print("Local analytical summary saved")


if __name__ == "__main__":
    main()
