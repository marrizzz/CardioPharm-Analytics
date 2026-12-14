"""Market summaries, price statistics and portfolio tables."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
import pandas as pd

from src.analyze_procurement import price_stats

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def price_metrics(prices):
    values = prices.unit_price.dropna().astype(float)
    q1 = values.quantile(0.25)
    q3 = values.quantile(0.75)
    iqr = q3 - q1
    flagged = (values < q1 - 1.5 * iqr) | (values > q3 + 1.5 * iqr)
    trimmed = values[~flagged]
    mean = values.mean()
    std = values.std()
    cv = np.nan
    relative_change = np.nan
    if pd.notna(mean) and mean != 0:
        cv = 100 * std / mean
        relative_change = 100 * (trimmed.mean() / mean - 1)
    return pd.Series({
        "n": len(values), "median": values.median(), "mean": mean, "std": std,
        "cv_pct": cv, "iqr": iqr, "flagged": int(flagged.sum()),
        "mean_without_flags": trimmed.mean(), "delta_mean": trimmed.mean() - mean,
        "relative_mean_pct": relative_change,
    })


def market_matrix(db, items):
    matrix = pd.read_sql_query("""
        SELECT mnn_id, mnn_name, pharmacological_class, COUNT(*) rows,
               COUNT(DISTINCT contract_id) contracts,
               COUNT(DISTINCT customer_id) customers,
               COUNT(DISTINCT supplier_id) suppliers, SUM(amount_kopecks) cents,
               COUNT(amount_kopecks) known_rows, SUM(needs_review) review_rows
        FROM market_items GROUP BY mnn_id
    """, db).set_index("mnn_name")
    total = matrix.cents.sum(min_count=1)
    matrix["share_pct"] = np.nan
    if pd.notna(total) and total != 0:
        matrix["share_pct"] = matrix.cents / total * 100
    matrix["completeness_pct"] = 100 * matrix.known_rows / matrix.rows

    # Compare January-May with June-October of the same snapshot.
    first = items[items.month.between("2026-01", "2026-05")]
    second = items[items.month.between("2026-06", "2026-10")]
    matrix["jan_may"] = first.groupby("mnn_name").amount_kopecks.sum(min_count=1)
    matrix["jun_oct"] = second.groupby("mnn_name").amount_kopecks.sum(min_count=1)
    base = matrix.jan_may.replace(0, np.nan)
    matrix["change_pct"] = 100 * (matrix.jun_oct / base - 1)
    stocks = pd.read_sql_query("""
        SELECT m.mnn_name, COUNT(*) AS registry_rows,
               COUNT(DISTINCT r.registration_id) AS registration_ids,
               COUNT(DISTINCT CASE WHEN d.status = 'Действующий'
                   AND d.substance = 0 AND d.composition_type = 'Моно'
                   THEN r.registration_id END) AS active_mono_ru
        FROM fact_drug_registry r JOIN grls_detail d USING(registry_row_id)
        JOIN dim_mnn m USING(mnn_id) GROUP BY m.mnn_name
    """, db).set_index("mnn_name")
    matrix = matrix.join(stocks)

    matrix["supplier_hhi"] = np.nan
    for name, group in items.groupby("mnn_name"):
        total = group.amount_kopecks.sum(min_count=1)
        if pd.isna(total) or total <= 0 or group.supplier_id.isna().any():
            continue
        amounts = group.groupby("supplier_id").amount_kopecks.sum(min_count=1)
        shares = amounts / total * 100
        matrix.loc[name, "supplier_hhi"] = shares.pow(2).sum(min_count=1)
    return matrix


def price_tables(items, approvals):
    # Validate manually approved groups using the same rules as the main analysis.
    price_stats(items, approvals)
    prices = items.merge(approvals, on="item_id", validate="one_to_one")
    prices = prices[prices.unit_price.gt(0)].copy()
    by_price = []
    for name, group in prices.groupby("price_group"):
        row = price_metrics(group).to_dict()
        row["price_group"] = name
        by_price.append(row)
    fields = ["price_group", "n", "median", "mean", "std", "cv_pct", "iqr",
              "flagged", "mean_without_flags", "delta_mean", "relative_mean_pct"]
    summary = pd.DataFrame(by_price, columns=fields).set_index("price_group")
    monthly = prices.groupby(["price_group", "month"]).unit_price.agg(
        n="count", median="median", mean="mean"
    ).reset_index()
    groups = prices.groupby(["mnn_name", "price_group"]).size()
    groups = groups.rename("price_n").reset_index()
    selected = groups[groups.price_n.ge(5)].sort_values(
        ["price_n", "price_group"], ascending=[False, True]
    ).drop_duplicates("mnn_name")
    selected = selected.join(summary.cv_pct, on="price_group").set_index("mnn_name")
    return summary.reset_index(), monthly, selected[["price_group", "price_n", "cv_pct"]]


def participant_tables(db, items):
    ranks = pd.read_sql_query(
        "SELECT * FROM ranked_participants ORDER BY role, position", db
    )
    concentration = pd.read_sql_query("SELECT * FROM market_concentration", db)
    total = items.amount_kopecks.sum(min_count=1)
    for role, column in [("supplier", "supplier_id"), ("customer", "customer_id")]:
        expected = items.groupby(column, dropna=False).amount_kopecks.sum(min_count=1)
        # Compare grouped amounts as integers, not floating-point rubles.
        expected_amounts = {}
        for key, amount in expected.items():
            expected_amounts[None if pd.isna(key) else key] = (
                None if pd.isna(amount) else int(amount)
            )
        actual_amounts = dict(db.execute(
            "SELECT participant, cents FROM ranked_participants WHERE role = ?", (role,)
        ))
        if actual_amounts != expected_amounts:
            raise ValueError("SQL and Pandas participant totals differ")
        if items[column].notna().all() and pd.notna(total) and total > 0:
            shares = expected.dropna().sort_values(ascending=False) / total * 100
            row = concentration[concentration.role.eq(role)].iloc[0]
            np.testing.assert_allclose(
                [row.top5_pct, row.top10_pct, row.hhi],
                [shares.head(5).sum(), shares.head(10).sum(), shares.pow(2).sum()],
            )
    return ranks, concentration


def segment_tables(db, items):
    tables = {}
    for name in ("pharmacological_class", "month", "region"):
        table = pd.read_sql_query(f"""
            SELECT {name}, COUNT(*) rows, COUNT(DISTINCT contract_id) contracts,
                   SUM(amount_kopecks) cents
            FROM market_items GROUP BY {name}
        """, db)
        expected = items.groupby(name, dropna=False).amount_kopecks.sum(min_count=1)
        expected_amounts = {}
        for key, amount in expected.items():
            expected_amounts[None if pd.isna(key) else key] = (
                None if pd.isna(amount) else int(amount)
            )
        actual_amounts = dict(db.execute(f"""
            SELECT {name}, SUM(amount_kopecks) FROM market_items GROUP BY {name}
        """))
        if actual_amounts != expected_amounts:
            raise ValueError(f"SQL and Pandas totals differ: {name}")
        tables[name] = table
    return tables


def repeat_share_table(items):
    repeats = items.unresolved_exact_repeat.eq(1)
    first = ~items.duplicated(["contract_id", "repeat_group_id"])
    keep_one = items[~repeats | first]
    tables = []
    for field in ("mnn_name", "supplier_id"):
        columns = {}
        for label, frame in [("all", items), ("one", keep_one)]:
            amounts = frame.groupby(field, dropna=False).amount_kopecks.sum(min_count=1)
            total = frame.amount_kopecks.sum(min_count=1)
            if pd.notna(total) and total != 0:
                columns[label] = amounts / total * 100
            else:
                columns[label] = pd.Series(np.nan, index=amounts.index)
        delta = pd.DataFrame(columns)
        delta["delta_pp"] = delta.one - delta["all"]
        tables.append(delta.rename_axis("segment").reset_index().assign(dimension=field))
    return pd.concat(tables, ignore_index=True)


def registry_tables(db):
    queries = {
        "grls": """
            SELECT mnn_name, status, composition_type, substance, form_normalized,
                   strength_value, strength_unit, COUNT(*) records,
                   COUNT(DISTINCT registration_id) registrations
            FROM fact_drug_registry JOIN dim_mnn USING(mnn_id)
            JOIN grls_detail USING(registry_row_id) GROUP BY 1,2,3,4,5,6,7
        """,
        "grls_manufacturers": """
            SELECT mnn_name, status, COUNT(DISTINCT manufacturer_id) known_manufacturers,
                   COUNT(DISTINCT CASE WHEN manufacturer_id IS NULL
                       THEN registry_row_id END) without_manufacturer
            FROM fact_drug_registry JOIN grls_detail USING(registry_row_id)
            JOIN dim_mnn USING(mnn_id)
            LEFT JOIN bridge_registry_manufacturer USING(registry_row_id) GROUP BY 1,2
        """,
        "ceiling_prices": """
            SELECT mnn_name, record_status, form_normalized, coating, release,
                   strength_value, strength_unit, consumer_pack_size, consumer_pack_unit,
                   COUNT(*) records, MIN(registered_price) min_rub, MAX(registered_price) max_rub
            FROM fact_price_registry JOIN dim_mnn USING(mnn_id)
            JOIN price_detail USING(price_row_id) GROUP BY 1,2,3,4,5,6,7,8,9
        """,
        "ceiling_manufacturers": """
            SELECT mnn_name, record_status, manufacturer_id, form_normalized,
                   strength_value, strength_unit, consumer_pack_size, consumer_pack_unit,
                   coating, release, COUNT(*) records,
                   MIN(registered_price) min_rub, MAX(registered_price) max_rub
            FROM fact_price_registry JOIN price_detail USING(price_row_id)
            JOIN dim_mnn USING(mnn_id)
            LEFT JOIN bridge_price_manufacturer USING(price_row_id)
            GROUP BY 1,2,3,4,5,6,7,8,9,10
        """,
    }
    tables = {}
    for name, query in queries.items():
        tables[name] = pd.read_sql_query(query, db)
    return tables


def portfolio(db, approvals):
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Invalid foreign keys")
    if db.execute("SELECT 1 FROM v_invalid_repeat_groups LIMIT 1").fetchone():
        raise ValueError("Invalid repeat groups")
    # Temporary views can be recreated if the same connection is reused.
    for name in ("market_concentration", "ranked_participants", "market_items"):
        db.execute(f"DROP VIEW IF EXISTS temp.{name}")
    db.executescript((ROOT / "sql/market.sql").read_text(encoding="utf-8"))
    items = pd.read_sql_query("SELECT * FROM market_items ORDER BY item_id", db)
    if items.empty:
        raise ValueError("No target items")
    amounts = db.execute("SELECT amount_kopecks FROM market_items ORDER BY item_id")
    items["amount_kopecks"] = pd.Series([row[0] for row in amounts], dtype="Int64")
    matrix = market_matrix(db, items)
    prices, monthly_prices, selected = price_tables(items, approvals)
    matrix = matrix.join(selected)
    ranks, concentration = participant_tables(db, items)
    tables = {
        "matrix": matrix.reset_index(),
        "month_mnn": pd.read_sql_query("""
            SELECT month, mnn_name, COUNT(*) rows, COUNT(amount_kopecks) known_rows,
                   SUM(amount_kopecks) cents FROM market_items GROUP BY month, mnn_name
        """, db),
        "ranks": ranks,
        "concentration": concentration,
        "price_variation": prices,
        "monthly_prices": monthly_prices,
        "scenarios": pd.read_sql_query("SELECT * FROM v_repeat_sensitivity", db),
        "repeat_shares": repeat_share_table(items),
    }
    tables.update(registry_tables(db))
    tables.update(segment_tables(db, items))
    return tables


def main():
    source = DATA / "local_db/cardiopharm.sqlite"
    approvals = pd.read_csv(DATA / "mapping/price_groups.csv")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
        tables = portfolio(db, approvals)
    analysis = json.loads((DATA / "local_db/procurement_analysis.json").read_text(encoding="utf-8"))
    for name in ("price_keep_all", "price_keep_one"):
        tables[name] = pd.DataFrame(analysis[name])
    output = DATA / "local_db/portfolio"
    output.mkdir(exist_ok=False)
    try:
        for name, frame in tables.items():
            frame.to_csv(output / f"{name}.csv", index=False, encoding="utf-8-sig")
    except BaseException:
        for name in tables:
            (output / f"{name}.csv").unlink(missing_ok=True)
        output.rmdir()
        raise


if __name__ == "__main__":
    main()
