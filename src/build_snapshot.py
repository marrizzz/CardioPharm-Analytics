"""Build the local SQLite database from verified November 2026 inputs."""

import json
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import pandas as pd

from src.load_eis import NAMES, load
from src.load_registries import load_registries
from src.normalize_drug_names import attributes

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CUSTOMER = "Заказчик: ИНН"
SUPPLIER = "Информация о поставщиках (исполнителях, подрядчиках) по контракту: ИНН"
COLUMNS = {
    "contract": "Номер реестровой записи контракта",
    "date": "Контракт: дата",
    "customer": CUSTOMER,
    "supplier": SUPPLIER,
    "amount": "Объект закупки: сумма, рублей",
    "quantity": "Объект закупки: количество поставленных товаров, выполненных работ, оказанных услуг",
    "unit_price": "Объект закупки: цена за единицу, рублей",
    "region": "verified_region",
}
CLASSES = ["III", "III", "I", "I", "II", "II", "II", "IV", "IV"]
STATUSES = {
    "Действующие": "Действующая",
    "Измененные": "Изменённая",
    "Исключенные": "Исключённая",
}


def named_region(customer, budget):
    """Use a region only if it is explicitly named in both source fields."""
    customer = customer.casefold()
    budget = budget.casefold()
    if "еврейской автономной области" in budget and "еврейской автономной области" in customer:
        return "Еврейская автономная область"
    pattern = r"\b([а-яё-]+ (?:области|края)|республики [а-яё-]+|города москвы|санкт-петербурга)\b"
    excluded = (
        "ской ", "еврейской ", "автономной области", "республики северная",
        "республики марий", "республики саха",
    )
    for name in re.findall(pattern, budget):
        if name.startswith(excluded) or name == "бюджет республики":
            continue
        if not re.search(r"\b" + re.escape(name) + r"\b", customer):
            continue
        if name == "города москвы":
            return "Москва"
        if name == "санкт-петербурга":
            return "Санкт-Петербург"
        if name.startswith("республики "):
            return "Республика " + name.split(" ", 1)[1].title()
        if name.endswith("ой области"):
            return name[:-len("ой области")].capitalize() + "ая область"
        if name.endswith("ого края"):
            if name.endswith("ского края"):
                return name[:-len("ого края")].capitalize() + "ий край"
            return None
    return None


def load_procurement(db, data):
    source = data / "private/eis/normalized_items.csv.gz"
    frame = pd.read_csv(source, dtype=str, keep_default_na=False)
    if frame.duplicated(["source_file", "source_record"]).any():
        raise ValueError("Повтор исходных координат")
    for field in ("amount", "unit_price", "quantity", "contract", "customer", "supplier"):
        column = COLUMNS[field]
        frame[column] = frame[column].str.strip(" '")
    for column in (CUSTOMER, SUPPLIER):
        if not frame[column].str.fullmatch(r"(?:\d{10}|\d{12})").all():
            raise ValueError("Составной или неизвестный ключ участника требует отдельной проверки")
    budget = "Источник финансирования контракта: наименование бюджета"
    regions = []
    for customer, budget_name in zip(frame["Заказчик: наименование"], frame[budget]):
        regions.append(named_region(customer, budget_name))
    frame["verified_region"] = regions
    config = {
        "columns": COLUMNS,
        "repeat_fields": ["source_file", "first_working_record"],
        "date_format": "%d.%m.%Y",
    }
    report = load(db, frame, config)
    db.executemany("UPDATE dim_mnn SET pharmacological_class=? WHERE mnn_name=?", zip(CLASSES, NAMES))
    return report


def role_keys(text):
    """Take only organizations explicitly identified as manufacturers."""
    labels = re.findall(r"(?:^|;)\s*Пр\.\s*[-–]\s*([^;]+)", str(text), re.I)
    keys = sorted({"price:" + label.strip() for label in labels if label.strip()})
    return json.dumps(keys, ensure_ascii=False)


def read_grls(data):
    records, stages = [], []
    books = sorted((data / "processed/grls/по_статусам").glob("*.xlsx"))
    if len(books) != 8:
        raise ValueError("Ожидались восемь книг по статусам ГРЛС")
    for path in books:
        with pd.ExcelFile(path) as book:
            records.append(pd.read_excel(book, "Записи", keep_default_na=False))
            stages.append(pd.read_excel(book, "Все стадии", keep_default_na=False))
    registry = pd.concat(records, ignore_index=True)
    stage = pd.concat(stages, ignore_index=True)
    production = stage["Производственная стадия"].eq(True)
    has_organization = stage["Организация стадии"].ne("")
    stage = stage[production & has_organization].copy()
    stage["key"] = "grls:" + stage["Организация стадии"].str.strip()
    keys = ["Статус", "Строка Excel"]
    makers = stage.groupby(keys).key.agg(
        lambda values: json.dumps(sorted(set(values)), ensure_ascii=False)
    )
    registry = registry.join(makers.rename("manufacturer_keys"), on=keys, validate="one_to_one")
    # Extract a scalar form or strength only when the text is unambiguous.
    parsed = {text: attributes(text) for text in registry["Формы выпуска"].unique()}
    properties = [parsed[text] for text in registry["Формы выпуска"]]
    grls = pd.DataFrame({
        "mnn": registry["МНН исследования"],
        "registration_key": registry["Номер РУ"],
        "form": [row[0] for row in properties],
        "strength": [row[1] for row in properties],
        "strength_unit": [row[2] for row in properties],
        "manufacturer_keys": registry.manufacturer_keys,
    })
    mono = registry["Тип состава"].eq("Моно") & ~registry["Признак субстанции"].astype(bool)
    grls.loc[~mono, ["strength", "strength_unit"]] = None
    return grls, registry


def read_prices(data):
    source = data / "processed/prices/Справочник_предельных_цен.xlsx"
    prices = pd.read_excel(source, "История цен")
    price = pd.DataFrame({
        "mnn": prices["МНН нормализованное"],
        "form": prices["Форма стандарт"],
        "strength": prices["Дозировка"],
        "strength_unit": prices["Единица дозировки"],
        "manufacturer_keys": prices["Организации источника"].map(role_keys),
        "pack_size": prices["Проверенное количество единиц"],
        "pack_unit": prices["Единица упаковки"],
        "registered_price": prices["Предел руб. без НДС"],
        "status": prices["Статус цены"].map(STATUSES),
        "effective_from": pd.to_datetime(prices["Действует с"]).dt.strftime("%Y-%m-%d"),
        "effective_to": pd.to_datetime(prices["Исключена с (дата источника)"]).dt.strftime("%Y-%m-%d"),
    })
    price.loc[price.pack_size.isna(), "pack_unit"] = None
    return price, prices


def registry_inputs(data):
    grls, registry = read_grls(data)
    price, prices = read_prices(data)
    return grls, price, registry, prices


def add_registry_details(db, registry, prices):
    for name in ("registry_summary.sql", "snapshot.sql"):
        db.executescript((ROOT / "sql" / name).read_text(encoding="utf-8"))
    with db:
        for index, row in registry.iterrows():
            db.execute("INSERT INTO grls_detail VALUES(?,?,?,?,?)", (
                index + 1, row["Статус"], row["Тип состава"],
                int(row["Признак субстанции"]), row["Торговое наименование"],
            ))
            db.execute("UPDATE fact_drug_registry SET composition=? WHERE registry_row_id=?",
                       (row["МНН источника"], index + 1))
        for index, row in prices.iterrows():
            coating = row["Покрытие"] if pd.notna(row["Покрытие"]) else None
            release = row["Высвобождение"] if pd.notna(row["Высвобождение"]) else None
            db.execute("INSERT INTO price_detail VALUES(?,?,?,?,?)", (
                index + 1, row["Торговое наименование"], coating, release,
                int(row["Есть повод проверить"]),
            ))


def build(data=DATA):
    folder = data / "local_db"
    folder.mkdir(exist_ok=True, parents=True)
    output = folder / "cardiopharm.sqlite"
    if output.exists():
        raise FileExistsError("Для новой сборки используйте чистый каталог вывода")
    # A failed build never replaces the existing database.
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        path = Path(temp) / "snapshot.sqlite"
        with closing(sqlite3.connect(path)) as db:
            with db:
                eis = load_procurement(db, data)
            grls, price, registry, prices = registry_inputs(data)
            registers = load_registries(db, grls, price)
            add_registry_details(db, registry, prices)
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("Нарушена целостность базы")
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Нарушены связи в базе")
        output.hardlink_to(path)
    print(eis, registers)


if __name__ == "__main__":
    build()
