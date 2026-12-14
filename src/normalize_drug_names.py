"""Normalize EIS descriptions using the GRLS drug-name dictionary."""

import argparse
import re
import unicodedata
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook


# Recognized words after a drug name. Other words require manual review.
ALLOWED_TAIL = re.compile(
    r"^(?:\d|[№%]|no\s*\d|жнвлп\b|грлс\b|"
    r"таб\b|тб\b|табл\b|таблет|капсул|раствор|концентр|порош|лиофилизат|"
    r"аэрозоль|спрей|мазь|гель\b|крем|капли|сироп|масло|суспенз|"
    r"гранул|настой|эмульси|суппозитор|шприц|пластырь|драже|"
    r"р-р|ампул|дозировк|лекарственн|единица измерения|глазные|для\b|"
    r"пленка|жидкость|тбл|флакон|паста\b|субстанция)"
)
SALT_PATTERN = re.compile(
    r"^(?:бисопролол[а]? (?:геми)?фумарат|"
    r"метопролол[а]? (?:тартрат|сукцинат)|"
    r"(?:пропранолол|соталол|верапамил|дилтиазем|амиодарон|пропафенон)"
    r"[а]? гидрохлорид|лаппаконитин)(?:\b|$)"
)
RESULT_FIELDS = [
    "match_status", "mnn_normalized", "target_component", "match_method",
    "matched_name",
]
ATTR_FIELDS = [
    "form_normalized", "strength_value", "strength_unit_normalized",
    "unit_normalized", "consumer_pack_size", "consumer_pack_unit",
    "vial_volume_ml", "attributes_ambiguous", "strength_components",
]


def clean(value):
    if pd.isna(value):
        return ""
    text = unicodedata.normalize("NFKC", str(value)).casefold()
    text = text.replace("ё", "е")
    text = re.sub("[‐‑‒–—−]", "-", text)
    text = text.replace("®", "").replace("™", "")
    text = re.sub(r"\s*\+\s*", "+", text)
    return " ".join(text.split()).strip(' ."«»')


TARGET = {clean(name): name for name in (
    "Амиодарон", "Соталол", "Пропафенон", "Лаппаконитина гидробромид",
    "Бисопролол", "Метопролол", "Пропранолол", "Верапамил", "Дилтиазем",
)}


def product_text(description):
    text = clean(description)
    text = re.sub(
        r"^\d+\.\s+|^поставка лекарственного препарата для медицинского применения\s+",
        "", text,
    )
    text = re.sub(
        r"^21\.20\.10\.\d+: [^:]+? 21\.20\.10\.\d+-\d+\s+", "", text,
    )
    text = re.sub(r"^таб\.\s+", "", text)
    return re.sub(r"^гемангиол(?=раствор\b)", "гемангиол ", text)


def composition_key(value):
    if "[" in value or "]" in value:
        return clean(value)
    components = [clean(part) for part in value.split("+")]
    return "+".join(sorted(components))


def first_name(text, names):
    # Prefer the longest complete dictionary name at the start of the description.
    matches = list(re.finditer(r"[\w)\]]+(?=$|[^\w])", text))
    for match in reversed(matches):
        term = text[:match.end()]
        if term in names:
            return term
    return ""


def classify(raw, inns, brands, spelling, target, names_lookup):
    text = product_text(raw)
    if SALT_PATTERN.match(text):
        return ("На проверку", "", "", "Проверить соль или форму вещества", "")
    term = first_name(text, names_lookup)
    if not term:
        return ("На проверку", "", "", "Нет однозначного названия", "")

    tail = text[len(term):].lstrip(" ,;:.()«»")
    agreement = False
    if tail.startswith("/") and term in inns:
        second = tail[1:].lstrip()
        trade = first_name(second, brands)
        if trade and brands[trade] == {term}:
            tail = second[len(trade):].lstrip(" ,;:.()«»")
            agreement = True
    if tail and not ALLOWED_TAIL.match(tail):
        return ("На проверку", "", "", "Неоднозначное продолжение", term)
    if re.search(r"\+\s*[а-яa-z]", tail):
        return ("На проверку", "", "", "Проверить компоненты", term)

    if term in inns:
        options = {composition_key(term)}
        method = "МНН в описании"
        if agreement:
            method = "МНН и ТН согласуются"
    else:
        options = {composition_key(name) for name in brands[term]}
        method = "Торговое название по ГРЛС"
    if len(options) != 1:
        return ("На проверку", "", "", "Несколько составов ГРЛС", term)

    key = next(iter(options))
    components = [key] if "[" in key or "]" in key else key.split("+")
    matched = [name for key, name in target.items() if key in components]
    if matched and len(components) == 1:
        status = "Целевое МНН"
    elif matched:
        status = "Комбинация с целевым МНН"
    else:
        status = "Вне девяти МНН"
    composition = " + ".join(
        target.get(part, spelling.get(part, part)) for part in components
    )
    return (status, composition, " + ".join(matched), method, term)


def drug_forms(text):
    forms = set()
    pattern = r"таблет(?:ки|ок|ка|ку|ках)?\b|\bтабл?\.|\bтб\."
    for match in re.finditer(pattern, text):
        fragment = text[match.end():].lstrip(" ,;:")
        if re.match(r"(?:с )?(?:пролонг|модифицир|замедлен)", fragment):
            if fragment.startswith(("с пролонг", "пролонг")):
                forms.add("таблетки пролонгированного высвобождения")
            else:
                forms.add("таблетки пролонгированного/модифицированного высвобождения")
        elif re.match(r"покрыт\w* пленочн", fragment):
            forms.add("таблетки с пленочной оболочкой")
        elif re.match(r"покрыт\w* оболоч", fragment):
            forms.add("таблетки с оболочкой")
        elif not text[max(0, match.start() - 2):match.start()].endswith("("):
            forms.add("таблетки")
    concentrate = "концентрат для приготовления раствора"
    if concentrate in text:
        if concentrate + " для внутривенного введения" in text:
            forms.add(concentrate + " для внутривенного введения")
        else:
            forms.add(concentrate)
    patterns = [
        (r"\bраствор для внутривенного введения", "раствор для внутривенного введения"),
        (r"\bраствор для приема внутрь", "раствор для приема внутрь"),
        (r"\bраствор для инъекций", "раствор для инъекций"),
        (r"\bкапсул(?:а|ы|ах)\b", "капсулы"),
    ]
    for pattern, label in patterns:
        if re.search(pattern, text):
            forms.add(label)
    return forms


def drug_strengths(text):
    strengths = set()
    pattern = (
        r"(?<![\w.])(\d+(?:\.\d+)?)\s*(мкг|мг|г)\b"
        r"(?:\s*/\s*(\d+(?:\.\d+)?)?\s*(мл|л|дозу|доза))?"
    )
    factors = {"мкг": Decimal("0.001"), "мг": Decimal(1), "г": Decimal(1000)}
    for value, unit, denominator, base in re.findall(pattern, text):
        amount = Decimal(value)
        if base:
            divisor = Decimal(denominator or "1")
            if divisor <= 0:
                continue
            amount /= divisor
            if base == "л":
                amount /= 1000
                base = "мл"
            if base == "дозу":
                base = "доза"
        amount *= factors[unit]
        strengths.add((amount, "мг/" + base if base else "мг"))
    return strengths


def units_and_packs(text, forms):
    units = set()
    patterns = [
        (r"единица измерения (?:товара|группы)[:\s]*(?:штука|шт\b)"
         r"|штука\s*\(шт\)|[,;]\s*шт\.?$", "шт"),
        (r"кубический сантиметр[^,]{0,20}миллилитр"
         r"|единица измерения (?:товара|группы)[:\s]*(?:мл\b|миллилитр)", "мл"),
        (r"единица измерения (?:товара|группы)[:\s]*миллиграмм", "мг"),
    ]
    for pattern, label in patterns:
        if re.search(pattern, text):
            units.add(label)
    packs = set()
    if len(units) == 1:
        pattern = r"потреб(?:\.|ительских)\s+единиц в потребительской упаковке[:\s]+(\d+(?:\.\d+)?)"
        for value in re.findall(pattern, text):
            packs.add((Decimal(value), next(iter(units))))
    if forms and all(form.startswith("таблетки") or form == "капсулы" for form in forms):
        for value in re.findall(r"(?:\bno|№)\s*(\d+)\b", text):
            packs.add((Decimal(value), "шт"))
    return units, packs


def attributes(raw):
    """Keep only unambiguous forms, strengths and measurement units."""
    text = re.sub(r"(?<=\d),(?=\d)", ".", clean(raw))
    forms = drug_forms(text)
    strengths = drug_strengths(text)
    units, packs = units_and_packs(text, forms)
    volumes = {Decimal(value) for value in re.findall(
        r"(\d+(?:\.\d+)?)\s*мл\s*(?:[-,]\s*)?флакон", text,
    )}
    form = next(iter(forms)) if len(forms) == 1 else ""
    strength, strength_unit = (None, "")
    if len(strengths) == 1:
        strength, strength_unit = next(iter(strengths))
    pack, pack_unit = (None, "")
    if len(packs) == 1:
        pack, pack_unit = next(iter(packs))
    unit = next(iter(units)) if len(units) == 1 else ""
    volume = next(iter(volumes)) if len(volumes) == 1 else None
    ambiguous = any(len(values) > 1 for values in (forms, strengths, units, packs))
    return form, strength, strength_unit, unit, pack, pack_unit, volume, ambiguous


def item_attributes(raw, status):
    if status == "Целевое МНН":
        return (*attributes(raw), "")
    if status == "Комбинация с целевым МНН":
        form, _, _, unit, size, size_unit, volume, _ = attributes(raw)
        text = re.sub(r"(?<=\d),(?=\d)", ".", clean(raw))
        pattern = (
            r"амлодипин\+бисопролол,\s*таблетки\s+(\d+(?:\.\d+)?)\s*мг"
            r"\+(\d+(?:\.\d+)?)\s*мг,\s*единица измерения товара:\s*штука \(шт\)"
        )
        match = re.fullmatch(pattern, text)
        components = ""
        if match:
            components = f"Амлодипин {match[1]} мг + Бисопролол {match[2]} мг"
        return (form, None, "", unit, size, size_unit, volume, not bool(components), components)
    return ("", None, "", "", None, "", None, False, "")


def registry_pairs(folder):
    files = sorted(folder.glob("*.xlsx"))
    if len(files) != 8:
        raise ValueError("Ожидались восемь проверенных книг ГРЛС")
    for path in files:
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            for row in book.active.iter_rows(min_row=7, min_col=9, max_col=10, values_only=True):
                yield row
        finally:
            book.close()


def build_dictionary(pairs):
    inns = set()
    brands = defaultdict(set)
    spelling = {}
    missing_inn = set()
    for trade, inn in pairs:
        trade_key, inn_key = clean(trade), clean(inn)
        if inn_key in {"", "~", "-"}:
            if trade_key:
                missing_inn.add(trade_key)
            continue
        inns.add(inn_key)
        spelling.setdefault(inn_key, str(inn).strip())
        if trade_key not in {"", "~", "-"}:
            brands[trade_key].add(inn_key)
    return inns, brands, spelling, missing_inn


def review_flags(out):
    target_single = out.match_status.eq("Целевое МНН")
    target_combo = out.match_status.eq("Комбинация с целевым МНН")
    out["is_target_mnn"] = (target_single | target_combo).astype("boolean")
    out.loc[out.match_status.eq("На проверку"), "is_target_mnn"] = pd.NA
    ambiguous = out.attributes_ambiguous.astype(bool)
    registry_gap = out.registry_has_blank_inn.astype(bool)
    common = out.form_normalized.ne("") & out.unit_normalized.ne("")
    strength_known = out.strength_value.map(
        lambda value: pd.notna(value) and value > 0
    ).astype(bool) & out.strength_unit_normalized.ne("")
    out["price_attributes_complete"] = (
        target_single & common & strength_known & ~ambiguous & ~registry_gap
    )
    combo_incomplete = target_combo & (~common | out.strength_components.eq(""))
    out["needs_review"] = (
        out.match_status.eq("На проверку") | ambiguous | registry_gap
        | (target_single & ~out.price_attributes_complete) | combo_incomplete
    )
    if "unresolved_exact_repeat" in out:
        repeats = out.unresolved_exact_repeat.astype("string").str.strip().str.casefold()
        out["needs_review"] |= repeats.eq("true").fillna(False).astype(bool)
    return out


def normalize(frame, description_column, pairs):
    inns, brands, spelling, missing_inn = build_dictionary(pairs)
    names = inns | set(brands)
    descriptions = frame[description_column]
    unique = descriptions.dropna().unique().tolist()
    if descriptions.isna().any():
        unique.append(descriptions[descriptions.isna()].iloc[0])
    decisions = []
    for raw in unique:
        result = classify(raw, inns, brands, spelling, TARGET, names)
        status, _, _, method, term = result
        props = item_attributes(raw, status)
        registry_gap = method == "Торговое название по ГРЛС" and term in missing_inn
        decisions.append((raw, *result, *props, registry_gap))
    fields = [description_column] + RESULT_FIELDS + ATTR_FIELDS + ["registry_has_blank_inn"]
    mapping = pd.DataFrame(decisions, columns=fields)
    mapping[description_column] = mapping[description_column].astype(descriptions.dtype)
    out = frame.merge(mapping, on=description_column, how="left", validate="many_to_one", sort=False)
    out.index = frame.index.copy()
    if not out[frame.columns].equals(frame):
        raise ValueError("Original rows changed during normalization")
    out["mnn_original"] = out[description_column]
    return review_flags(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["demo", "local"], default="demo")
    args = parser.parse_args()
    base = Path(__file__).resolve().parents[1]
    if args.mode == "demo":
        folder = base / "data/sample"
        frame = pd.read_csv(folder / "eis_descriptions.csv", dtype="string", keep_default_na=False)
        glossary = pd.read_csv(folder / "grls_names.csv", dtype="string", keep_default_na=False)
        result = normalize(frame, "mnn_original", glossary.itertuples(index=False, name=None))
        print(result[["mnn_original", "mnn_normalized", "match_status"]].to_string(index=False))
    else:
        folder = base / "data/private/eis"
        frame = pd.read_csv(folder / "working_rows.csv.gz", dtype="string", keep_default_na=False)
        pairs = registry_pairs(base / "data/raw/grls")
        result = normalize(frame, "Объект закупки: наименование товаров, работ, услуг", pairs)
        result.to_csv(folder / "normalized_items.csv.gz", index=False, encoding="utf-8-sig", compression="gzip")
        print(result.match_status.value_counts().to_string())


if __name__ == "__main__":
    main() 
