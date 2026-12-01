"""Проверка отбора по исходным книгам без записи исходных полей на диск."""
from collections import Counter
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
from contextlib import closing

import pandas as pd
from openpyxl import load_workbook
from src.build_snapshot import DATA
from src.load_eis import NAMES


def verify_grls(data):
    lookup = {name.casefold() for name in NAMES}
    tokens, counts = set(), Counter()
    salts = set()
    for path in sorted((data / "processed/grls/по_статусам").glob("*.xlsx")):
        selected = pd.read_excel(path,"Записи",keep_default_na=False).set_index("Строка Excel",verify_integrity=True)
        sources = list((data / "raw/grls").glob("*-"+path.stem+".xlsx"))
        if len(sources) != 1:
            raise ValueError(f"Проверьте исходную книгу статуса {path.stem}")
        seen = set()
        with closing(load_workbook(sources[0],read_only=True,data_only=True)) as book:
            for n,row in enumerate(book.active.iter_rows(min_row=7,min_col=3,max_col=11,values_only=True),7):
                registration, trade, inn, forms = row[0],row[6],row[7],row[8]
                if not lookup.intersection(v.strip().casefold() for v in str(inn).split("+")):
                    continue
                item = selected.loc[n]
                for field,value in [("Номер РУ",registration),("Торговое наименование",trade),
                                    ("МНН источника",inn),("Формы выпуска",forms)]:
                    if item[field] != (value or ""):
                        raise ValueError("Различаются значения исходной и проверенной записи ГРЛС")
                seen.add(n)
                if registration:
                    tokens.add(registration.strip())
                if registration=="ЛП-000903":
                    salts.add(inn)
        if seen != set(selected.index):
            raise ValueError("Расхождение координат записей ГРЛС")
        counts[path.stem] = len(seen)
    if len(counts)!=8 or salts!={"Бисопролол"}:
        raise ValueError("Не подтверждены комплект книг или правило для соли бисопролола")
    return sum(counts.values()), len(tokens)


def verify_prices(data):
    selected = pd.read_excel(data/"processed/prices/Справочник_предельных_цен.xlsx",
                             keep_default_na=False).set_index(["Лист","Строка Excel"],verify_integrity=True)
    names = {name.casefold():name for name in NAMES}
    seen, counts = set(), Counter()
    with ZipFile(data/"raw/prices/lp2026-11-27-1.zip") as archive:
        books=[n for n in archive.namelist() if n.endswith(".xlsx")]
        if len(books)!=1:
            raise ValueError("Ожидалась одна книга реестра цен")
        with closing(load_workbook(BytesIO(archive.read(books[0])),read_only=True,data_only=True)) as book:
            for sheet in book:
                for n,row in enumerate(sheet.iter_rows(min_row=4,values_only=True),4):
                    mnn = names.get(str(row[0]).strip().casefold())
                    if row[0]=="Бисопролола гемифумарат" and row[8]=="ЛП-000903":
                        mnn="Бисопролол"
                    if mnn is None:
                        continue
                    key = (sheet.title,n)
                    actual = selected.loc[key]
                    if (actual["МНН нормализованное"] != mnn or actual["Статус цены"] != sheet.title
                            or Decimal(str(actual["Предел руб. без НДС"]))!=Decimal(str(row[6]))
                            or actual["Организации источника"]!=(row[3] or "")):
                        raise ValueError("Расхождение с исходной книгой реестра цен")
                    seen.add(key)
                    counts[sheet.title] += 1
    if seen!=set(selected.index):
        raise ValueError("Расхождение состава исторической выборки")
    return dict(counts)


if __name__=="__main__":
    print("ГРЛС, записи и уникальные РУ",verify_grls(DATA))
    print("Цены по статусам",verify_prices(DATA))
