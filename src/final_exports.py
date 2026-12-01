"""Публичные агрегаты Excel и отдельные локальные таблицы для Power BI."""
from contextlib import closing
import sqlite3

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from src.build_snapshot import DATA, ROOT


def export():
    local = DATA / "local_db"
    source = local / "portfolio"
    bi = local / "power_bi_portfolio"
    def read(name):
        return pd.read_csv(source / (name+".csv"))
    matrix = read("matrix")
    workbook = ROOT / "reports/portfolio.xlsx"
    # Справочник содержит по одной строке на МНН. Для пятой страницы период фиксирован.
    extra = {"portfolio_matrix": matrix}
    with closing(sqlite3.connect((local/"cardiopharm.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
        extra["grls_snapshot"] = pd.read_sql_query("""SELECT r.*,d.status,d.composition_type,d.substance
            FROM fact_drug_registry r JOIN grls_detail d USING(registry_row_id)""",db)
        extra["price_makers"] = pd.read_sql_query("""SELECT p.price_row_id,p.mnn_id,p.record_status,
            p.registered_price,b.manufacturer_id FROM fact_price_registry p
            LEFT JOIN bridge_price_manufacturer b USING(price_row_id)""",db)
        registry_counts = pd.read_sql_query("""SELECT mnn_name МНН,status Статус,
            COUNT(*) Записей,COUNT(DISTINCT registration_id) РУ FROM fact_drug_registry
            JOIN grls_detail USING(registry_row_id) JOIN dim_mnn USING(mnn_id) GROUP BY 1,2""",db)
        ceilings = pd.read_sql_query("""SELECT m.mnn_name МНН,p.record_status Статус,COUNT(*) Записей
            FROM fact_price_registry p JOIN dim_mnn m USING(mnn_id) GROUP BY 1,2""",db)
        # Полное покрытие идентификаторов и отсутствие дополнительной строки в основном факте.
        if len(extra["grls_snapshot"])!=db.execute("SELECT COUNT(*) FROM fact_drug_registry").fetchone()[0]:
            raise ValueError("Размножение строк ГРЛС")
    extra["price_sensitivity"] = read("price_keep_all").assign(scenario="A_keep_all")
    extra["price_sensitivity"] = pd.concat([extra["price_sensitivity"],read("price_keep_one").assign(scenario="B_keep_one")],ignore_index=True)
    mr = pd.read_csv(local/"power_bi/dim_mnn.csv").set_index("mnn_name").mnn_id
    extra["price_sensitivity"]["mnn_id"] = extra["price_sensitivity"].price_group.str.split(" · ").str[0].map(mr)
    if extra["price_sensitivity"].mnn_id.isna().any() or matrix.mnn_id.duplicated().any():
        raise ValueError("Нарушена связь вспомогательных таблиц Power BI")
    bi.mkdir(exist_ok=False)
    for name,frame in extra.items():
        frame.to_csv(bi/(name+".csv"),index=False,encoding="utf-8-sig")
    public = matrix.assign(**{"Известная сумма, ₽":matrix.cents/100})
    labels = {"mnn_name":"МНН","pharmacological_class":"Класс","rows":"Позиций","contracts":"Контрактов",
              "customers":"Заказчиков","suppliers":"Поставщиков","share_pct":"Доля, %","change_pct":"Изменение, %",
              "supplier_hhi":"HHI поставщиков","registration_ids":"РУ все статусы","active_mono_ru":"РУ действующие моно ЛП",
              "cv_pct":"CV цены, %","price_n":"Цен в группе","completeness_pct":"Полнота суммы, %",
              "price_group":"Ценовая группа"}
    public = public.rename(columns=labels)[["МНН","Известная сумма, ₽",*list(labels.values())[1:]]]
    public = public.sort_values("Известная сумма, ₽",ascending=False)
    months = read("month").rename(columns={"month":"Месяц","rows":"Позиций","contracts":"Контрактов"})
    months["Известная сумма, ₽"] = months.pop("cents")/100
    concentration = read("concentration").rename(columns={"role":"Участники","participants":"Количество","coverage_pct":"Атрибуция, %",
        "top5_pct":"TOP-5, %","top10_pct":"TOP-10, %","hhi":"HHI"})
    stat = read("price_keep_all").merge(read("price_variation"),on="price_group",validate="one_to_one")
    # Публикуем группы с пятью и более ценами, полные расчёты остаются локально.
    stat = stat[stat.a_n.ge(5)].rename(columns={"price_group":"Ценовая группа","a_n":"Цен A","b_n":"Цен B",
        "a_mean":"Средняя, ₽","a_median":"Медиана, ₽","weighted_price_b":"Средневзвешенная, ₽","a_minimum":"Мин, ₽",
        "a_maximum":"Макс, ₽","a_q1":"Q1","a_q3":"Q3","a_variance":"Дисперсия","a_std":"СКО",
        "cv_pct":"CV, %","iqr":"IQR","flagged":"За границами IQR","delta_mean_x":"Средняя B − A, ₽",
        "delta_mean_y":"Эффект исключения по IQR, ₽"})
    stat=stat[["Ценовая группа","Цен A","Цен B","Средняя, ₽","Медиана, ₽","Средневзвешенная, ₽","Мин, ₽",
               "Макс, ₽","Q1","Q3","Дисперсия","СКО","CV, %","IQR","За границами IQR","Средняя B − A, ₽","Эффект исключения по IQR, ₽"]]
    scenarios = read("scenarios").rename(columns={"scenario":"Сценарий","item_count":"Позиций","contract_count":"Контрактов","known_amount_rows":"С известной суммой"})
    scenarios["Известная сумма, ₽"]=scenarios.pop("known_amount_kopecks")/100
    scenarios["Сценарий"]=scenarios["Сценарий"].map({"A_keep_all":"Все строки","B_keep_one":"Условно одна строка"})
    note=pd.DataFrame({"Показатель":["Охват","Стоимость","Динамика","Ценовая вариативность","РУ","География","Кратность"],
        "Как читать":["44-ФЗ, дата заключения январь–октябрь 2026 года, исполнение завершено к выгрузке.",
        "Известные стоимости однокомпонентных товарных строк. У 71 строки сумма отсутствует.",
        "Июнь–октябрь относительно января–мая. Поздние контракты имели меньше времени на завершение.",
        "CV наиболее многочисленной сопоставимой группы МНН при n ≥ 5. Цена относится к указанной единице.",
        "Все статусы и действующие однокомпонентные готовые препараты показаны отдельно.",
        "Субъект установлен по согласующимся сведениям о заказчике и бюджете. Охват частичный.",
        "Денежная доля рассчитана с сохранением всех спорных строк. Альтернативный сценарий вынесен на отдельный лист."]})
    tables={"Как читать":note,"Матрица МНН":public,"Динамика":months,"Концентрация":concentration,
            "Цены групп":stat,"Кратность":scenarios.drop(columns="calculation_status"),
            "Ассортимент ГРЛС":registry_counts,"ЖНВЛП":ceilings}
    with pd.ExcelWriter(workbook,engine="openpyxl") as writer:
        for name,frame in tables.items():
            frame.to_excel(writer,sheet_name=name,index=False)
            sheet=writer.sheets[name];sheet.freeze_panes="B2";sheet.auto_filter.ref=sheet.dimensions
            for cell in sheet[1]:
                cell.font=Font(name="Calibri",bold=True,color="FFFFFF")
                cell.fill=PatternFill("solid",fgColor="105C61")
            for i,column in enumerate(frame,1):
                width=min(85,max(len(column)+3,frame[column].astype(str).str.len().max()+2))
                sheet.column_dimensions[get_column_letter(i)].width=width
                for cell in list(sheet.columns)[i-1][1:]:
                    if isinstance(cell.value,float):
                        cell.number_format="#,##0.00"
                    elif isinstance(cell.value,str):
                        cell.alignment=Alignment(wrap_text=True,vertical="center")
            sheet.sheet_view.showGridLines=False
            for row in range(2,sheet.max_row+1):
                sheet.row_dimensions[row].height=34 if name in ("Как читать","Матрица МНН","Цены групп") else 18
    check=pd.read_excel(workbook,"Матрица МНН")
    if len(check)!=9 or round(check["Известная сумма, ₽"].sum()*100)!=int(matrix.cents.sum()):
        raise ValueError("Проверка суммы после экспорта Excel")


if __name__=="__main__":
    export()
