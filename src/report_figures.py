"""Create aggregated charts without publishing contract or participant IDs."""

import sqlite3
from contextlib import closing
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
COLORS = ("#066568", "#34789a")
EXAMPLE = "Амиодарон · таблетки · 200 мг · за таблетку, фасовка неизвестна"


def procurement_chart(directory, output):
    matrix = pd.read_csv(directory / "matrix.csv").sort_values("cents")
    months = pd.read_csv(directory / "month.csv").dropna(subset=["month"])
    months = months.sort_values("month")
    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 5.3), layout="constrained")
    left.barh(matrix.mnn_name, matrix.cents / 1e8, color=COLORS[0])
    left.set(xlabel="Известная стоимость, млн ₽", title="Целевые закупки по МНН")
    right.plot(months.month.str[-2:], months.cents / 1e8, color=COLORS[0], marker="o")
    right.set(xlabel="Месяц заключения контракта, 2026", ylabel="Млн ₽",
              title="Завершённые к выгрузке контракты")
    right.set_ylim(bottom=0)
    left.grid(axis="x", alpha=0.17)
    right.grid(axis="y", alpha=0.17)
    for axis in (left, right):
        axis.set_axisbelow(True)
    fig.savefig(output / "procurement.png", dpi=145, bbox_inches="tight")
    plt.close(fig)


def unit_price_chart(sample, output):
    fig, panels = plt.subplots(1, 3, figsize=(12, 3.8), layout="constrained",
                               width_ratios=[1, 0.72, 1.35])
    fig.suptitle(f"Амиодарон, таблетки 200 мг · {len(sample)} указанных цен за таблетку",
                 fontsize=14)
    panels[0].hist(sample.unit_price, bins=14, color=COLORS[0], edgecolor="white")
    panels[0].set(xlabel="₽ за таблетку", ylabel="Товарных строк", title="Распределение")
    panels[1].boxplot(sample.unit_price, showfliers=False, patch_artist=True,
                      boxprops={"facecolor": "#90c5b9"})
    panels[1].set(xticks=[], ylabel="₽ за таблетку", title="Квартили и усы (выбросы скрыты)")
    monthly = sample.groupby("month").unit_price.median()
    panels[2].plot(monthly.index.str[-2:], monthly, color=COLORS[1], marker="o")
    panels[2].set(xlabel="Месяц, 2026", ylabel="Медиана, ₽", title="Помесячная цена")
    for axis in panels:
        axis.grid(axis="y", alpha=0.17)
        axis.set_axisbelow(True)
    fig.savefig(output / "unit_prices.png", dpi=145, bbox_inches="tight")
    plt.close(fig)


def figures():
    directory = DATA / "local_db/portfolio"
    output = ROOT / "reports/figures"
    groups = pd.read_csv(DATA / "mapping/price_groups.csv")
    source = DATA / "local_db/cardiopharm.sqlite"
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
        prices = pd.read_sql_query("""
            SELECT item_id, unit_price, substr(contract_date,1,7) month
            FROM v_target_items JOIN fact_contracts USING(contract_id)
        """, db)
    prices = prices.merge(groups, on="item_id", validate="one_to_one")
    sample = prices[prices.price_group.eq(EXAMPLE) & prices.unit_price.gt(0)]
    if sample.empty:
        raise ValueError("No positive prices for the selected group")
    output.mkdir(exist_ok=True, parents=True)
    plt.rcParams.update({"axes.spines.top": False, "axes.spines.right": False,
                         "axes.labelcolor": "#293f46", "text.color": "#19343d",
                         "font.size": 10})
    procurement_chart(directory, output)
    unit_price_chart(sample, output)


if __name__ == "__main__":
    figures()
