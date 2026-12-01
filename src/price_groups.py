"""Карта цен сравнивает только одну явно указанную единицу лекарственной формы."""
import re
import pandas as pd
from src.build_snapshot import DATA
from src.normalize_drug_names import clean


def groups_for_snapshot(frame):
    # Берём только стандартные описания одной таблетки, без выбора вариантов изделия.
    tablet = re.compile(r"[а-я -]+, таблетки(?:,? (?:с пролонгированным высвобождением,? )?покрытые (?:пленочной )?оболочкой)? [\d.,]+ мг, единица измерения товара: штука \(шт\)")
    rows = []
    packages = {}
    for item_id, row in enumerate(frame.itertuples(index=False), 1):
        if str(row.price_attributes_complete).lower() != "true":
            continue
        description = clean(row.mnn_original)
        label = f"{row.mnn_normalized} · {row.form_normalized} · {row.strength_value} {row.strength_unit_normalized} · {row.unit_normalized}"
        if row.consumer_pack_size and row.consumer_pack_unit:
            # Различия первичной упаковки или текста описания разделяют группы.
            code = packages.setdefault(description, len(packages) + 1)
            label += f" · упаковка {row.consumer_pack_size} {row.consumer_pack_unit} (вариант {code})"
        elif row.unit_normalized == "шт" and tablet.fullmatch(description):
            dosage_form = description.split(", ", 1)[1].split(" мг,", 1)[0].rsplit(" ", 1)[0]
            label = f"{row.mnn_normalized} · {dosage_form} · {row.strength_value} мг · за таблетку, фасовка неизвестна"
        else:
            continue
        rows.append((item_id, label))
    return pd.DataFrame(rows, columns=["item_id","price_group"])


if __name__ == "__main__":
    data = pd.read_csv(DATA / "private/eis/normalized_items.csv.gz", dtype=str, keep_default_na=False)
    groups = groups_for_snapshot(data)
    path = DATA / "mapping/price_groups.csv"
    path.parent.mkdir(exist_ok=True, parents=True)
    groups.to_csv(path, index=False, mode="x")
    print(len(groups), "строк,", groups.price_group.nunique(), "групп")
