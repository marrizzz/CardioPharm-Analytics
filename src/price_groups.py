"""Build candidate price groups for comparable pharmaceutical items."""

import re
from pathlib import Path

import pandas as pd

from src.normalize_drug_names import clean

DATA = Path(__file__).resolve().parents[1] / "data"
TABLET = re.compile(
    r"[а-я -]+, таблетки(?:,? (?:с пролонгированным высвобождением,? )?"
    r"покрытые (?:пленочной )?оболочкой)? [\d.,]+ мг, "
    r"единица измерения товара: штука \(шт\)"
)


def groups_for_snapshot(frame):
    rows = []
    packages = {}
    for item_id, row in enumerate(frame.itertuples(index=False), 1):
        if str(row.price_attributes_complete).lower() != "true":
            continue
        description = clean(row.mnn_original)
        label = (
            f"{row.mnn_normalized} · {row.form_normalized} · "
            f"{row.strength_value} {row.strength_unit_normalized} · "
            f"{row.unit_normalized}"
        )
        if row.consumer_pack_size and row.consumer_pack_unit:
            if description not in packages:
                packages[description] = len(packages) + 1
            code = packages[description]
            label += (
                f" · упаковка {row.consumer_pack_size} "
                f"{row.consumer_pack_unit} (вариант {code})"
            )
        elif row.unit_normalized == "шт" and TABLET.fullmatch(description):
            form_and_strength = description.split(", ", 1)[1].split(" мг,", 1)[0]
            dosage_form = form_and_strength.rsplit(" ", 1)[0]
            label = (
                f"{row.mnn_normalized} · {dosage_form} · "
                f"{row.strength_value} мг · за таблетку, фасовка неизвестна"
            )
        else:
            continue
        rows.append((item_id, label))
    return pd.DataFrame(rows, columns=["item_id", "price_group"])


def main():
    source = DATA / "private/eis/normalized_items.csv.gz"
    frame = pd.read_csv(source, dtype=str, keep_default_na=False)
    groups = groups_for_snapshot(frame)
    output = DATA / "mapping/price_groups.csv"
    output.parent.mkdir(exist_ok=True, parents=True)
    groups.to_csv(output, index=False, mode="x")
    print(len(groups), "строк,", groups.price_group.nunique(), "групп")


if __name__ == "__main__":
    main()
