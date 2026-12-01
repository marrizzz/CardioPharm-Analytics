"""Импорт проверенных выборок ноября 2026 года в существующую модель SQLite."""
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
COLUMNS = dict(contract="Номер реестровой записи контракта", date="Контракт: дата",
               customer=CUSTOMER, supplier=SUPPLIER, amount="Объект закупки: сумма, рублей",
               quantity="Объект закупки: количество поставленных товаров, выполненных работ, оказанных услуг",
               unit_price="Объект закупки: цена за единицу, рублей", region="verified_region")
CLASSES = ["III", "III", "I", "I", "II", "II", "II", "IV", "IV"]
STATUSES = {"Действующие": "Действующая", "Измененные": "Изменённая", "Исключенные": "Исключённая"}


def named_region(customer, budget):
    """Только совпадающее явное название субъекта в названии заказчика и бюджете."""
    customer, budget = customer.casefold(), budget.casefold()
    if "еврейской автономной области" in budget and "еврейской автономной области" in customer:
        return "Еврейская автономная область"
    names = re.findall(r"\b([а-яё-]+ (?:области|края)|республики [а-яё-]+|города москвы|санкт-петербурга)\b", budget)
    for name in names:
        if name.startswith(("ской ", "еврейской ", "автономной области", "республики северная", "республики марий",
                            "республики саха")):
            continue
        if re.search(r"\b" + re.escape(name) + r"\b", customer) and name != "бюджет республики":
            if name in ("города москвы", "санкт-петербурга"):
                return {"города москвы": "Москва", "санкт-петербурга": "Санкт-Петербург"}[name]
            if name.startswith("республики "):
                return "Республика " + name.split(" ", 1)[1].title()
            if name.endswith("ой области"):
                return name[:-len("ой области")].capitalize() + "ая область"
            if name.endswith("ого края"):
                return name[:-len("ого края")].capitalize() + "ий край" if name.endswith("ского края") else None
    return None


def load_procurement(db, data):
    frame = pd.read_csv(data / "private/eis/normalized_items.csv.gz", dtype=str, keep_default_na=False)
    if frame.duplicated(["source_file","source_record"]).any():
        raise ValueError("Повтор исходных координат")
    for field in ("amount", "unit_price", "quantity", "contract", "customer", "supplier"):
        col = COLUMNS[field]
        frame[col] = frame[col].str.strip(" '")
    for col in (CUSTOMER, SUPPLIER):
        if not frame[col].str.fullmatch(r"(?:\d{10}|\d{12})").all():
            raise ValueError("Составной или неизвестный ключ участника требует отдельной проверки")
    budget = "Источник финансирования контракта: наименование бюджета"
    frame["verified_region"] = [named_region(n, b) for n, b in zip(frame["Заказчик: наименование"], frame[budget])]
    cfg = {"columns": COLUMNS, "repeat_fields": ["source_file","first_working_record"], "date_format": "%d.%m.%Y"}
    report = load(db, frame, cfg)
    db.executemany("UPDATE dim_mnn SET pharmacological_class=? WHERE mnn_name=?", zip(CLASSES, NAMES))
    return report


def role_keys(text):
    """В реестре цен берём только организацию с явной меткой производителя."""
    keys = set()
    marker = re.compile(r"((?:(?:Вл|Вып\.к|Перв\.Уп|Втор\.Уп|Пр)\.\s*)+)\s*[-–]?\s*(.+)", re.I)
    for part in str(text).split(";"):
        match = marker.fullmatch(part.strip())
        if match and "пр." in match[1].casefold():
            keys.add("price:" + match[2].strip())
    return json.dumps(sorted(keys), ensure_ascii=False)


def registry_inputs(data):
    records, stages = [], []
    books = sorted((data / "processed/grls/по_статусам").glob("*.xlsx"))
    if len(books) != 8:
        raise ValueError("Ожидались восемь книг по статусам ГРЛС")
    for path in books:
        with pd.ExcelFile(path) as book:
            records.append(pd.read_excel(book, "Записи", keep_default_na=False))
            stages.append(pd.read_excel(book, "Все стадии", keep_default_na=False))
    reg = pd.concat(records, ignore_index=True)
    stage = pd.concat(stages, ignore_index=True)
    stage = stage[stage["Производственная стадия"].eq(True) & stage["Организация стадии"].ne("")].copy()
    stage["key"] = "grls:" + stage["Организация стадии"].str.strip()
    keys = ["Статус", "Строка Excel"]
    makers = stage.groupby(keys).key.agg(lambda x: json.dumps(sorted(set(x)), ensure_ascii=False))
    reg = reg.join(makers.rename("manufacturer_keys"), on=keys, validate="one_to_one")
    # Одно РУ может иметь несколько дозировок. Скаляр заполняется лишь при однозначном разборе.
    parsed = {s: attributes(s) for s in reg["Формы выпуска"].unique()}
    props = [parsed[s] for s in reg["Формы выпуска"]]
    mono = reg["Тип состава"].eq("Моно") & ~reg["Признак субстанции"].astype(bool)
    grls = pd.DataFrame({"mnn": reg["МНН исследования"], "registration_key": reg["Номер РУ"],
                         "form": [p[0] for p in props], "strength": [p[1] for p in props],
                         "strength_unit": [p[2] for p in props], "manufacturer_keys": reg.manufacturer_keys})
    grls.loc[~mono, ["strength","strength_unit"]] = None
    prices = pd.read_excel(data / "processed/prices/Справочник_предельных_цен.xlsx", "История цен")
    price = pd.DataFrame({
        "mnn": prices["МНН нормализованное"], "form": prices["Форма стандарт"],
        "strength": prices["Дозировка"], "strength_unit": prices["Единица дозировки"],
        "manufacturer_keys": prices["Организации источника"].map(role_keys),
        "pack_size": prices["Проверенное количество единиц"], "pack_unit": prices["Единица упаковки"],
        "registered_price": prices["Предел руб. без НДС"], "status": prices["Статус цены"].map(STATUSES),
        "effective_from": pd.to_datetime(prices["Действует с"]).dt.strftime("%Y-%m-%d"),
        "effective_to": pd.to_datetime(prices["Исключена с (дата источника)"]).dt.strftime("%Y-%m-%d"),
    })
    price.loc[price.pack_size.isna(), "pack_unit"] = None
    return grls, price, reg, prices


def build(data=DATA):
    folder = data / "local_db"
    folder.mkdir(exist_ok=True, parents=True)
    output = folder / "cardiopharm.sqlite"
    if output.exists():
        raise FileExistsError("Для новой сборки используйте чистый каталог вывода")
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        path = Path(temp) / "snapshot.sqlite"
        with closing(sqlite3.connect(path)) as db:
            with db:
                eis = load_procurement(db, data)
            grls, price, reg, prices = registry_inputs(data)
            registers = load_registries(db, grls, price)
            db.executescript((ROOT / "sql/registry_summary.sql").read_text())
            db.executescript((ROOT / "sql/snapshot.sql").read_text())
            with db:
                for i, row in reg.iterrows():
                    db.execute("INSERT INTO grls_detail VALUES(?,?,?,?,?)", (
                        i + 1, row["Статус"], row["Тип состава"], int(row["Признак субстанции"]), row["Торговое наименование"]))
                    db.execute("UPDATE fact_drug_registry SET composition=? WHERE registry_row_id=?",
                               (row["МНН источника"], i + 1))
                for i, row in prices.iterrows():
                    db.execute("INSERT INTO price_detail VALUES(?,?,?,?,?)", (
                        i + 1, row["Торговое наименование"], row["Покрытие"] if pd.notna(row["Покрытие"]) else None,
                        row["Высвобождение"] if pd.notna(row["Высвобождение"]) else None, int(row["Есть повод проверить"])))
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",) or db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Нарушена целостность базы")
        # Атомарная публикация готовой базы, существующий файл защищён от перезаписи.
        output.hardlink_to(path)
    print(eis, registers)


if __name__ == "__main__":
    build()
