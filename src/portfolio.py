"""Сводки рынка, статистика и таблицы для пятой страницы Power BI."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
import numpy as np
import pandas as pd
from src.build_snapshot import ROOT, DATA
from src.analyze_procurement import complete


def price_metrics(prices):
    x = prices.unit_price.dropna().astype(float)
    q1, q3 = x.quantile([.25,.75])
    iqr = q3-q1
    unusual = (x < q1-1.5*iqr) | (x > q3+1.5*iqr)
    trimmed = x[~unusual]
    return pd.Series(dict(n=len(x), median=x.median(), mean=x.mean(), std=x.std(),
                          cv_pct=100*x.std()/x.mean() if len(x) and x.mean() else np.nan,
                          iqr=iqr, flagged=int(unusual.sum()), mean_without_flags=trimmed.mean(),
                          delta_mean=trimmed.mean()-x.mean(),
                          relative_mean_pct=100*(trimmed.mean()/x.mean()-1) if len(x) and x.mean() else np.nan))


def portfolio(db, approvals):
    db.executescript((ROOT / "sql/market.sql").read_text())
    def query(text):
        return pd.read_sql_query(text, db)
    items = query("SELECT * FROM market_items ORDER BY item_id")
    by_mnn = query("""SELECT mnn_id, mnn_name, pharmacological_class, COUNT(*) rows,
        COUNT(DISTINCT contract_id) contracts, COUNT(DISTINCT customer_id) customers,
        COUNT(DISTINCT supplier_id) suppliers, SUM(amount_kopecks) cents,
        COUNT(amount_kopecks) known_rows, SUM(needs_review) review_rows
        FROM market_items GROUP BY mnn_id""").set_index("mnn_name")
    by_mnn["share_pct"] = 100 * by_mnn.cents / by_mnn.cents.sum()
    by_mnn["completeness_pct"] = 100 * by_mnn.known_rows / by_mnn.rows
    month_mnn = query("""SELECT month,mnn_name,COUNT(*) rows,COUNT(amount_kopecks) known_rows,
        SUM(amount_kopecks) cents FROM market_items GROUP BY month,mnn_name""")
    # Две равные части десятимесячного окна. В последней остаются лишь уже завершённые контракты.
    halves = items.assign(half=np.where(items.month <= "2026-05", "jan_may", "jun_oct"))
    amounts = halves.groupby(["mnn_name","half"]).amount_kopecks.sum(min_count=1).unstack()
    by_mnn = by_mnn.join(amounts)
    by_mnn["change_pct"] = 100*(by_mnn.jun_oct/by_mnn.jan_may-1)
    stocks = query("""SELECT m.mnn_name, COUNT(*) AS registry_rows,
        COUNT(DISTINCT r.registration_id) AS registration_ids,
        COUNT(DISTINCT CASE WHEN d.status='Действующий' AND d.substance=0
        AND d.composition_type='Моно' THEN r.registration_id END) AS active_mono_ru
        FROM fact_drug_registry r JOIN grls_detail d USING(registry_row_id)
        JOIN dim_mnn m USING(mnn_id) GROUP BY m.mnn_name""")
    by_mnn = by_mnn.join(stocks.set_index("mnn_name"))
    mix = items.groupby(["mnn_name","supplier_id"],dropna=False).amount_kopecks.sum(min_count=1)
    shares = 100 * mix / mix.groupby(level=0).transform("sum")
    by_mnn["supplier_hhi"] = shares.pow(2).groupby(level=0).sum().where(
        items.groupby("mnn_name").supplier_id.apply(lambda x: x.notna().all()))
    pr = items.merge(approvals,on="item_id",validate="one_to_one")
    pr = pr[pr.unit_price.gt(0)].copy()
    pr["complete"] = pr.apply(complete,axis=1)
    by_price = pd.DataFrame({name: price_metrics(g) for name,g in pr.groupby("price_group")}).T
    by_price.index.name = "price_group"
    monthly_prices = pr.groupby(["price_group","month"]).unit_price.agg(n="count",median="median",mean="mean").reset_index()
    # Для матрицы выбираем самую многочисленную группу каждого МНН при n>=5.
    groups = pr.groupby(["mnn_name","price_group"]).size().rename("price_n").reset_index()
    topo = groups[groups.price_n.ge(5)].sort_values(["price_n","price_group"],ascending=[False,True]).drop_duplicates("mnn_name")
    by_mnn = by_mnn.join(topo.join(by_price.cv_pct,on="price_group").set_index("mnn_name")[["price_group","price_n","cv_pct"]])
    ranks = query("SELECT * FROM ranked_participants ORDER BY role,position")
    conc = query("SELECT * FROM market_concentration")
    for role, col in [("Поставщик","supplier_id"),("Заказчик","customer_id")]:
        expected = items.groupby(col,dropna=False).amount_kopecks.sum(min_count=1).sort_index()
        got = ranks[ranks.role.eq(role)].set_index("participant").cents.sort_index()
        np.testing.assert_array_equal(expected.to_numpy(),got.to_numpy())
        pct = 100*expected.dropna().sort_values(ascending=False)/items.amount_kopecks.sum()
        if items[col].notna().all():
            row = conc[conc.role.eq(role)].iloc[0]
            np.testing.assert_allclose([row.top5_pct,row.top10_pct,row.hhi],
                                       [pct.head(5).sum(),pct.head(10).sum(),pct.pow(2).sum()])
    segments = {}
    for name in ["pharmacological_class","month","region"]:
        segments[name] = query(f"""SELECT {name},COUNT(*) rows,COUNT(DISTINCT contract_id) contracts,
                    SUM(amount_kopecks) cents FROM market_items GROUP BY {name}""")
        expected = items.groupby(name,dropna=False).amount_kopecks.sum(min_count=1)
        np.testing.assert_array_equal(segments[name].set_index(name).cents.sort_index(),expected.sort_index())
    scenario = query("SELECT * FROM v_repeat_sensitivity")
    keep_one = items[~items.unresolved_exact_repeat.eq(1) | ~items.duplicated(["contract_id","repeat_group_id"])]
    repeat_shares = []
    for field in ("mnn_name","supplier_id"):
        columns = {}
        for label, frame in [("all",items),("one",keep_one)]:
            cash = frame.groupby(field,dropna=False).amount_kopecks.sum(min_count=1)
            columns[label] = 100*cash/frame.amount_kopecks.sum()
        delta = pd.DataFrame(columns)
        delta["delta_pp"] = delta.one-delta["all"]
        repeat_shares.append(delta.rename_axis("segment").reset_index().assign(dimension=field))
    grls = query("""SELECT mnn_name,status,composition_type,substance,form_normalized,strength_value,strength_unit,
        COUNT(*) records,COUNT(DISTINCT registration_id) registrations FROM fact_drug_registry
        JOIN dim_mnn USING(mnn_id) JOIN grls_detail USING(registry_row_id) GROUP BY 1,2,3,4,5,6,7""")
    manufacturers = query("""SELECT mnn_name,status,COUNT(DISTINCT manufacturer_id) known_manufacturers,
        COUNT(DISTINCT CASE WHEN manufacturer_id IS NULL THEN registry_row_id END) without_manufacturer
        FROM fact_drug_registry JOIN grls_detail USING(registry_row_id) JOIN dim_mnn USING(mnn_id)
        LEFT JOIN bridge_registry_manufacturer USING(registry_row_id) GROUP BY 1,2""")
    prices = query("""SELECT mnn_name,record_status,form_normalized,coating,release,strength_value,strength_unit,
        consumer_pack_size,consumer_pack_unit,COUNT(*) records,MIN(registered_price) min_rub,
        MAX(registered_price) max_rub FROM fact_price_registry JOIN dim_mnn USING(mnn_id)
        JOIN price_detail USING(price_row_id) GROUP BY 1,2,3,4,5,6,7,8,9""")
    maker_prices = query("""SELECT mnn_name,record_status,manufacturer_id,form_normalized,strength_value,strength_unit,
        consumer_pack_size,consumer_pack_unit,coating,release,COUNT(*) records,MIN(registered_price) min_rub,MAX(registered_price) max_rub
        FROM fact_price_registry JOIN price_detail USING(price_row_id) JOIN dim_mnn USING(mnn_id) LEFT JOIN bridge_price_manufacturer USING(price_row_id)
        GROUP BY 1,2,3,4,5,6,7,8,9,10""")
    return {"matrix":by_mnn.reset_index(), "month_mnn":month_mnn, "ranks":ranks, "concentration":conc,
            "price_variation":by_price.reset_index(), "monthly_prices":monthly_prices,
            "scenarios":scenario, "repeat_shares":pd.concat(repeat_shares,ignore_index=True),
            "grls":grls,"grls_manufacturers":manufacturers,"ceiling_prices":prices,
            "ceiling_manufacturers":maker_prices, **segments}


if __name__ == "__main__":
    with closing(sqlite3.connect((DATA / "local_db/cardiopharm.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
        frames = portfolio(db,pd.read_csv(DATA / "mapping/price_groups.csv"))
    dest = DATA / "local_db/portfolio"
    dest.mkdir(exist_ok=False)
    for name,frame in frames.items():
        frame.to_csv(dest / (name+".csv"), index=False, encoding="utf-8-sig")
    analysis = json.loads((DATA / "local_db/procurement_analysis.json").read_text())
    for name in ["price_keep_all","price_keep_one"]:
        pd.DataFrame(analysis[name]).to_csv(dest / (name+".csv"),index=False,encoding="utf-8-sig")
