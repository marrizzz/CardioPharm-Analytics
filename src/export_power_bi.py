"""Export procurement items and the two repeat scenarios for Power BI."""

import argparse
import csv
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from src.analyze_procurement import analyze, complete

ROOT = Path(__file__).resolve().parents[1]
QUERY = """
    WITH supplier AS (
        SELECT contract_id,
               CASE WHEN COUNT(*) = 1 THEN MIN(supplier_id) END AS supplier_id,
               COUNT(*) AS supplier_count
        FROM bridge_contract_supplier GROUP BY contract_id
    ), ranked AS (
        SELECT *, ROW_NUMBER() OVER (
            PARTITION BY contract_id, repeat_group_id ORDER BY item_id
        ) AS rn
        FROM v_target_items
    )
    SELECT i.item_id, i.contract_id, i.mnn_id, c.contract_date, c.customer_id,
           d.region, s.supplier_id, COALESCE(s.supplier_count, 0) AS supplier_count,
           i.quantity, i.unit_price, i.amount_kopecks, i.needs_review,
           i.unresolved_exact_repeat, i.repeat_group_id,
           CASE WHEN i.unresolved_exact_repeat = 0 OR i.rn = 1
                THEN 1 ELSE 0 END AS keep_one
    FROM ranked i JOIN fact_contracts c USING(contract_id)
    LEFT JOIN dim_customer d USING(customer_id)
    LEFT JOIN supplier s USING(contract_id) ORDER BY i.item_id
"""
SCENARIOS = ("A_keep_all", "B_keep_one")


def check_scenarios(fact, expected_rows):
    for expected in expected_rows:
        rows = [row for row in fact if row["scenario"] == expected["scenario"]]
        amounts = []
        contracts = set()
        for row in rows:
            contracts.add(row["contract_id"])
            if row["amount_kopecks"] is not None:
                amounts.append(row["amount_kopecks"])
        actual = (
            len(rows), len(contracts), len(amounts),
            sum(amounts) if amounts else None,
        )
        expected_metrics = (
            expected["item_count"], expected["contract_count"],
            expected["known_amount_rows"], expected["known_amount_kopecks"],
        )
        if actual != expected_metrics:
            raise ValueError("Power BI export differs from SQL")


def export_tables(db, groups=None):
    report = analyze(db, groups)
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    rows = [dict(row) for row in cursor.execute(QUERY)]
    approval = {}
    if groups is not None:
        approval = dict(zip(groups.item_id, groups.price_group))

    fact = []
    for row in rows:
        group = approval.get(row["item_id"])
        row["price_group"] = str(group) if group is not None else None
        price = row["unit_price"]
        row["price_a"] = int(group is not None and price is not None and price > 0)
        # Avoid conversion of exact integer kopecks to a floating-point number.
        row["price_b"] = int(row["price_a"] and complete(pd.Series(row, dtype=object)))
        row["both_missing"] = int(
            row["quantity"] is None and row["amount_kopecks"] is None
        )
        fact.append(dict(row, scenario=SCENARIOS[0]))
    for row in rows:
        if row["keep_one"]:
            fact.append(dict(row, scenario=SCENARIOS[1]))
    check_scenarios(fact, report["v_repeat_sensitivity"])
    mnn = [dict(row) for row in cursor.execute("SELECT * FROM dim_mnn ORDER BY mnn_id")]
    return {
        "fact_procurement": fact,
        "dim_mnn": mnn,
        "dim_scenario": [{"scenario": name} for name in SCENARIOS],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--price-groups", type=Path)
    args = parser.parse_args()
    source = ROOT / "data/local_db/cardiopharm.sqlite"
    if not source.is_file():
        parser.error("Local database not found")
    groups = None
    if args.price_groups:
        groups = pd.read_csv(args.price_groups, dtype={"price_group": str})
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        tables = export_tables(db, groups)
    output = ROOT / "data/local_db/power_bi"
    output.mkdir(exist_ok=False)
    try:
        for name, rows in tables.items():
            path = output / f"{name}.csv"
            with path.open("x", encoding="utf-8-sig", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
    except BaseException:
        for name in tables:
            (output / f"{name}.csv").unlink(missing_ok=True)
        output.rmdir()
        raise
    print("Private Power BI inputs saved")


if __name__ == "__main__":
    main()
