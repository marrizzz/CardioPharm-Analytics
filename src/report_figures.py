"""Агрегированные иллюстрации для отчёта. Номера контрактов и участники не выводятся."""
import sqlite3
from contextlib import closing

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from src.build_snapshot import DATA, ROOT


def figures():
    directory = DATA / "local_db/portfolio"
    out = ROOT / "reports/figures"
    out.mkdir(exist_ok=True, parents=True)
    colors = ["#066568", "#34789a", "#ba6935"]
    plt.rcParams.update({"axes.spines.top": False, "axes.spines.right": False,
                         "axes.labelcolor":"#293f46","text.color":"#19343d","font.size":10})
    matrix = pd.read_csv(directory / "matrix.csv").sort_values("cents")
    months = pd.read_csv(directory / "month.csv")
    fig, (a,b) = plt.subplots(1,2,figsize=(12,5.3),layout="constrained")
    a.barh(matrix.mnn_name, matrix.cents/1e8,color=colors[0])
    a.set(xlabel="Известная стоимость, млн ₽",title="Целевые закупки по МНН")
    b.plot(months.month.str[-2:], months.cents/1e8,color=colors[0],marker="o")
    b.set(xlabel="Месяц заключения контракта, 2026",ylabel="Млн ₽",title="Завершённые к выгрузке контракты")
    b.set_ylim(bottom=0)
    for ax in (a,b): ax.grid(axis="x" if ax is a else "y",alpha=.17); ax.set_axisbelow(True)
    fig.savefig(out / "procurement.png",dpi=145,bbox_inches="tight")
    plt.close(fig)
    groups = pd.read_csv(DATA / "mapping/price_groups.csv")
    with closing(sqlite3.connect((DATA / "local_db/cardiopharm.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
        prices = pd.read_sql_query("""SELECT item_id,unit_price,substr(contract_date,1,7) month
            FROM v_target_items JOIN fact_contracts USING(contract_id)""",db).merge(groups,validate="one_to_one")
    # Пример одной дозировки и формы с достаточным числом наблюдений.
    example = "Амиодарон · таблетки · 200 мг · за таблетку, фасовка неизвестна"
    sample = prices[prices.price_group.eq(example)]
    fig, panels = plt.subplots(1,3,figsize=(12,3.8),layout="constrained",width_ratios=[1,.72,1.35])
    fig.suptitle(f"Амиодарон, таблетки 200 мг · {len(sample)} указанных цен за таблетку",fontsize=14)
    panels[0].hist(sample.unit_price,bins=np.linspace(sample.unit_price.min(),sample.unit_price.max(),15),color=colors[0],edgecolor="white")
    panels[0].set(xlabel="₽ за таблетку",ylabel="Товарных строк",title="Распределение")
    panels[1].boxplot(sample.unit_price,showfliers=False,patch_artist=True,boxprops={"facecolor":"#90c5b9"})
    panels[1].set(xticks=[],ylabel="₽ за таблетку",title="Квартили и усы¹")
    monthly = sample.groupby("month").unit_price.median()
    panels[2].plot(monthly.index.str[-2:],monthly,color=colors[1],marker="o")
    panels[2].set(xlabel="Месяц, 2026",ylabel="Медиана, ₽",title="Помесячная цена")
    for ax in panels: ax.grid(axis="y",alpha=.17); ax.set_axisbelow(True)
    fig.savefig(out / "unit_prices.png",dpi=145,bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    figures()
