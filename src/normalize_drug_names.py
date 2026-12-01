"""Нормализация описаний ЕИС. Запуск из корня проекта; см. docs/run_normalization.md."""
import argparse
from decimal import Decimal
from pathlib import Path
import pandas as pd
from openpyxl import load_workbook
import re
import unicodedata
from collections import defaultdict

def clean(value):
    if pd.isna(value):
        return ""
    text = unicodedata.normalize("NFKC", str(value)).casefold().replace("ё", "е")
    text = re.sub("[‐‑‒–—−]", "-", text).replace("®", "").replace("™", "")
    text = re.sub(r"\s*\+\s*", "+", text)
    return " ".join(text.split()).strip(' ."«»')

def product_text(description):
    text = clean(description)
    text = re.sub(r"^\d+\.\s+|^поставка лекарственного препарата для медицинского применения\s+", "", text)
    text = re.sub(r"^21\.20\.10\.\d+: [^:]+? 21\.20\.10\.\d+-\d+\s+", "", text)
    text = re.sub(r"^таб\.\s+", "", text)
    return re.sub(r"^гемангиол(?=раствор\b)", "гемангиол ", text)

def composition_key(value):
    if "[" in value or "]" in value:
        return clean(value)
    return "+".join(sorted(clean(part) for part in value.split("+")))

def first_name(text, names):
    # A full dictionary entry must end on a token boundary.
    for end in reversed([m.end() for m in re.finditer(r"[\w)\]]+(?=$|[^\w])", text)]):
        term = text[:end]
        if term in names:
            return term
    return ""

def classify(raw, inns, brands, spelling, target, names_lookup):
    text = product_text(raw)
    # Соль, явно названная вместо изучаемого МНН, требует собственного основания.
    if re.match(r"^(?:бисопролол[а]? (?:геми)?фумарат|метопролол[а]? (?:тартрат|сукцинат)|(?:пропранолол|соталол|верапамил|дилтиазем|амиодарон|пропафенон)[а]? гидрохлорид|лаппаконитин)(?:\b|$)", text):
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
    if tail and not allowed_tail.match(tail):
        return ("На проверку", "", "", "Неоднозначное продолжение", term)
    if re.search(r"\+\s*[а-яa-z]",tail):
        return ("На проверку", "", "", "Проверить компоненты", term)
    if term in inns:
        options = {composition_key(term)}
        method = "МНН и ТН согласуются" if agreement else "МНН в описании"
    else:
        options = {composition_key(v) for v in brands[term]}
        method = "Торговое название по ГРЛС"
    if len(options) != 1:
        return ("На проверку", "", "", "Несколько составов ГРЛС", term)
    key = next(iter(options))
    components = key.split("+") if "[" not in key and "]" not in key else [key]
    matched = [pretty for key,pretty in target.items() if key in components]
    if matched and len(components) == 1:
        status = "Целевое МНН"
    elif matched:
        status = "Комбинация с целевым МНН"
    else:
        status = "Вне девяти МНН"
    composition = " + ".join(target.get(c, spelling.get(c,c)) for c in components)
    return (status, composition, " + ".join(matched), method, term)

allowed_tail = re.compile(
    r"^(?:\d|[№%]|no\s*\d|жнвлп\b|грлс\b|"
    r"таб\b|тб\b|табл\b|таблет|капсул|раствор|концентр|порош|лиофилизат|"
    r"аэрозоль|спрей|мазь|гель\b|крем|капли|сироп|масло|суспенз|"
    r"гранул|настой|эмульси|суппозитор|шприц|пластырь|драже|"
    r"р-р|ампул|дозировк|лекарственн|единица измерения|глазные|для\b|"
    r"пленка|жидкость|тбл|флакон|паста\b|субстанция)"
)


def attributes(raw):
    """Извлекаем только явные признаки; несколько вариантов остаются на проверку."""
    text = clean(raw)
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    forms = set()
    for match in re.finditer(r"таблет(?:ки|ок|ка|ку|ках)?\b|\bтабл?\.|\bтб\.", text):
        fragment = text[match.end():].lstrip(" ,;:")
        if re.match(r"(?:с )?(?:пролонг|модифицир|замедлен)", fragment):
            forms.add("таблетки пролонгированного/модифицированного высвобождения" if not fragment.startswith(("с пролонг","пролонг")) else "таблетки пролонгированного высвобождения")
        elif re.match(r"покрыт\w* пленочн", fragment):
            forms.add("таблетки с пленочной оболочкой")
        elif re.match(r"покрыт\w* оболоч", fragment):
            forms.add("таблетки с оболочкой")
        elif not text[max(0,match.start()-2):match.start()].endswith("("):
            forms.add("таблетки")
    if "концентрат для приготовления раствора" in text:
        forms.add("концентрат для приготовления раствора для внутривенного введения" if "концентрат для приготовления раствора для внутривенного введения" in text else "концентрат для приготовления раствора")
    for pattern,label in [(r"\bраствор для внутривенного введения","раствор для внутривенного введения"),
                          (r"\bраствор для приема внутрь","раствор для приема внутрь"),
                          (r"\bраствор для инъекций","раствор для инъекций"),(r"\bкапсул(?:а|ы|ах)\b","капсулы")]:
        if re.search(pattern,text): forms.add(label)
    strengths=set()
    for value,unit,den,base in re.findall(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(мкг|мг|г)\b(?:\s*/\s*(\d+(?:\.\d+)?)?\s*(мл|л|дозу|доза))?",text):
        amount=Decimal(value)
        if base:
            divisor=Decimal(den or "1")
            if divisor<=0:continue
            amount=amount/divisor
            if base=="л":amount/=1000;base="мл"
            if base=="дозу":base="доза"
        amount*= {"мкг":Decimal("0.001"),"мг":Decimal(1),"г":Decimal(1000)}[unit]
        strengths.add((amount,"мг/"+base if base else "мг"))
    units=set()
    for pattern,label in [(r"единица измерения (?:товара|группы)[:\s]*(?:штука|шт\b)|штука\s*\(шт\)|[,;]\s*шт\.?$","шт"),
                          (r"кубический сантиметр[^,]{0,20}миллилитр|единица измерения (?:товара|группы)[:\s]*(?:мл\b|миллилитр)","мл"),
                          (r"единица измерения (?:товара|группы)[:\s]*миллиграмм","мг")]:
        if re.search(pattern,text): units.add(label)
    packs=set()
    for value in re.findall(r"потреб(?:\.|ительских)\s+единиц в потребительской упаковке[:\s]+(\d+(?:\.\d+)?)",text):
        if len(units)==1:packs.add((Decimal(value),next(iter(units))))
    if forms and all(f.startswith("таблетки") or f=="капсулы" for f in forms):
        for value in re.findall(r"(?:\bno|№)\s*(\d+)\b",text):
            packs.add((Decimal(value),"шт"))
    volumes=set(Decimal(v) for v in re.findall(r"(\d+(?:\.\d+)?)\s*мл\s*(?:[-,]\s*)?флакон",text))
    form=next(iter(forms)) if len(forms)==1 else ""
    if len(strengths)==1:strength,str_unit=next(iter(strengths))
    else:strength,str_unit=None,""
    if len(packs)==1:pack,pack_unit=next(iter(packs))
    else:pack,pack_unit=None,""
    return (form,strength,str_unit,next(iter(units)) if len(units)==1 else "",
            pack,pack_unit,next(iter(volumes)) if len(volumes)==1 else None,
            len(forms)>1 or len(strengths)>1 or len(units)>1 or len(packs)>1)

def item_attributes(raw, status):
    if status == "Целевое МНН":
        return (*attributes(raw), "")
    if status == "Комбинация с целевым МНН":
        form, _, _, unit, size, size_unit, volume, _ = attributes(raw)
        text = re.sub(r"(?<=\d),(?=\d)", ".", clean(raw))
        match = re.fullmatch(r"амлодипин\+бисопролол,\s*таблетки\s+(\d+(?:\.\d+)?)\s*мг\+(\d+(?:\.\d+)?)\s*мг,\s*единица измерения товара:\s*штука \(шт\)", text)
        components = f"Амлодипин {match[1]} мг + Бисопролол {match[2]} мг" if match else ""
        return (form, None, "", unit, size, size_unit, volume, not bool(components), components)
    return ("", None, "", "", None, "", None, False, "")


TARGET = {clean(v): v for v in ["Амиодарон","Соталол","Пропафенон","Лаппаконитина гидробромид",
                                "Бисопролол","Метопролол","Пропранолол","Верапамил","Дилтиазем"]}
RESULT_FIELDS = ["match_status", "mnn_normalized", "target_component", "match_method", "matched_name"]
ATTR_FIELDS = ["form_normalized","strength_value","strength_unit_normalized","unit_normalized",
               "consumer_pack_size","consumer_pack_unit","vial_volume_ml","attributes_ambiguous","strength_components"]

def registry_pairs(folder):
    files = sorted(folder.glob("*.xlsx"))
    if len(files) != 8:
        raise ValueError("Ожидались восемь проверенных книг ГРЛС")
    for path in files:
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            yield from book.active.iter_rows(min_row=7, min_col=9, max_col=10, values_only=True)
        finally:
            book.close()

def normalize(frame, description_column, pairs):
    inns, brands, spelling, missing_inn = set(), defaultdict(set), {}, set()
    for trade, inn in pairs:
        t, i = clean(trade), clean(inn)
        if i in {"", "~", "-"}:
            if t: missing_inn.add(t)
            continue
        inns.add(i)
        spelling.setdefault(i, str(inn).strip())
        if t not in {"", "~", "-"}:
            brands[t].add(i)
    names = inns | set(brands)
    decisions = []
    descriptions = frame[description_column]
    unique = descriptions.dropna().unique().tolist()
    if descriptions.isna().any():
        unique.append(descriptions[descriptions.isna()].iloc[0])
    for raw in unique:
        status, normalized, component, method, term = classify(raw, inns, brands, spelling, TARGET, names)
        props = item_attributes(raw, status)
        unknown_version = method == "Торговое название по ГРЛС" and term in missing_inn
        decisions.append((raw, status, normalized, component, method, term, *props, unknown_version))
    mapping = pd.DataFrame(decisions, columns=[description_column] + RESULT_FIELDS + ATTR_FIELDS + ["registry_has_blank_inn"])
    mapping[description_column] = mapping[description_column].astype(frame[description_column].dtype)
    out = frame.merge(mapping, on=description_column, how="left", validate="many_to_one", sort=False)
    out.index = frame.index.copy()
    assert out[frame.columns].equals(frame)
    out["mnn_original"] = out[description_column]
    out["is_target_mnn"] = out["match_status"].isin(["Целевое МНН", "Комбинация с целевым МНН"]).astype("boolean")
    out.loc[out["match_status"].eq("На проверку"), "is_target_mnn"] = pd.NA
    target_single = out["match_status"].eq("Целевое МНН")
    target_combo = out["match_status"].eq("Комбинация с целевым МНН")
    ambiguous = out["attributes_ambiguous"].astype(bool)
    registry_gap = out["registry_has_blank_inn"].astype(bool)
    common = out["form_normalized"].ne("") & out["unit_normalized"].ne("")
    strength_known = out["strength_value"].map(
        lambda value: pd.notna(value) and value > 0
    ).astype(bool) & out["strength_unit_normalized"].ne("")
    # Минимальные признаки для группировки цен; это не подтверждение сопоставимости упаковок.
    out["price_attributes_complete"] = (
        target_single & common & strength_known & ~ambiguous & ~registry_gap
    )
    combo_incomplete = target_combo & (~common | out["strength_components"].eq(""))
    out["needs_review"] = (
        out["match_status"].eq("На проверку") | ambiguous | registry_gap
        | (target_single & ~out["price_attributes_complete"]) | combo_incomplete
    )
    if "unresolved_exact_repeat" in frame:
        repeat = out["unresolved_exact_repeat"].astype("string").str.strip().str.casefold()
        out["needs_review"] |= repeat.eq("true").fillna(False).astype(bool)
    return out

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["demo", "local"], default="demo")
    args = parser.parse_args()
    base = Path(__file__).resolve().parents[1]
    if args.mode == "demo":
        folder = base / "data/sample"
        frame = pd.read_csv(folder/"eis_descriptions.csv", dtype="string", keep_default_na=False)
        glossary = pd.read_csv(folder/"grls_names.csv", dtype="string", keep_default_na=False)
        result = normalize(frame, "mnn_original", glossary.itertuples(index=False, name=None))
        print(result[["mnn_original", "mnn_normalized", "match_status"]].to_string(index=False))
    else:
        folder = base / "data/private/eis"
        frame = pd.read_csv(folder/"working_rows.csv.gz", dtype="string", keep_default_na=False)
        pairs = registry_pairs(base/"data/raw/grls")
        result = normalize(frame, "Объект закупки: наименование товаров, работ, услуг", pairs)
        result.to_csv(folder/"normalized_items.csv.gz", index=False, encoding="utf-8-sig", compression="gzip")
        print(result["match_status"].value_counts().to_string())

if __name__ == "__main__":
    main()
