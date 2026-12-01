import unittest
from decimal import Decimal

import pandas as pd

from src.normalize_drug_names import normalize


# Искусственные входы для тестирования правил, не результаты закупок.
PAIRS = [
    ("Амиодарон", "Амиодарон"),
    ("Бисопролол", "Бисопролол"),
    ("Беталок® ЗОК", "Метопролол"),
    ("Амлодипин+Бисопролол", "Амлодипин+Бисопролол"),
    ("Лозартан-Тева", "Лозартан"),
    ("Лаппаконитина гидробромид", "Лаппаконитина гидробромид"),
    ("Тест неоднозначный", "Бисопролол"),
    ("Тест неоднозначный", "Метопролол"),
    ("Тест неполный", "Бисопролол"),
    ("Тест неполный", None),
]
COMPLETE = "Амиодарон, таблетки 200 мг, единица измерения товара: Штука (шт)"


def run(descriptions, **columns):
    frame = pd.DataFrame({"description": descriptions, **columns})
    return normalize(frame, "description", PAIRS)


class NormalizationTests(unittest.TestCase):
    def test_explicit_mnn_and_attributes(self):
        row = run([COMPLETE]).iloc[0]
        self.assertEqual(row.match_status, "Целевое МНН")
        self.assertEqual(row.mnn_normalized, "Амиодарон")
        self.assertEqual(row.strength_value, Decimal(200))
        self.assertEqual(row.form_normalized, "таблетки")
        self.assertEqual(row.unit_normalized, "шт")
        self.assertTrue(row.price_attributes_complete)
        self.assertFalse(row.needs_review)

    def test_trade_name(self):
        row = run(["БЕТАЛОК ЗОК"]).iloc[0]
        self.assertEqual(row.mnn_normalized, "Метопролол")
        self.assertEqual(row.match_method, "Торговое название по ГРЛС")
        self.assertTrue(row.needs_review)
        self.assertFalse(row.price_attributes_complete)

    def test_salt_not_inferred(self):
        rows = run(["Бисопролола гемифумарат", "Лаппаконитина гидробромид"])
        self.assertEqual(rows.match_status.tolist(), ["На проверку", "Целевое МНН"])
        self.assertTrue(pd.isna(rows.is_target_mnn.iloc[0]))

    def test_combination_separate(self):
        row = run(["Амлодипин+бисопролол, таблетки 5 мг+5 мг, единица измерения товара: штука (шт)"]).iloc[0]
        self.assertEqual(row.match_status, "Комбинация с целевым МНН")
        self.assertEqual(row.target_component, "Бисопролол")
        self.assertTrue(row.is_target_mnn)
        self.assertFalse(row.price_attributes_complete)

    def test_ambiguous_and_unknown(self):
        rows = run(["Тест неоднозначный", "Препараты лекарственные", None, pd.NA])
        self.assertEqual(rows.match_status.tolist(), ["На проверку"] * 4)
        self.assertTrue(rows.needs_review.all())

    def test_non_target(self):
        row = run(["ЛОЗАРТАН"]).iloc[0]
        self.assertEqual(row.match_status, "Вне девяти МНН")
        self.assertFalse(row.is_target_mnn)
        self.assertFalse(row.price_attributes_complete)

    def test_repeat_flag(self):
        rows = run([COMPLETE] * 6, unresolved_exact_repeat=[True, "True", " true ", False, "False", pd.NA])
        self.assertEqual(rows.needs_review.tolist(), [True, True, True, False, False, False])
        self.assertEqual(len(rows), 6)

    def test_registry_gap(self):
        row = run(["Тест неполный, таблетки 5 мг, единица измерения товара: штука (шт)"]).iloc[0]
        self.assertTrue(row.registry_has_blank_inn)
        self.assertTrue(row.needs_review)
        self.assertFalse(row.price_attributes_complete)

    def test_conflicting_strength(self):
        row = run(["Амиодарон, таблетки 100 мг и 200 мг, единица измерения товара: штука (шт)"]).iloc[0]
        self.assertTrue(row.attributes_ambiguous)
        self.assertTrue(row.needs_review)
        self.assertFalse(row.price_attributes_complete)

    def test_preserve_rows_and_index(self):
        frame = pd.DataFrame({"description": [COMPLETE, COMPLETE], "amount": [100, None]}, index=[4, 9])
        rows = normalize(frame, "description", PAIRS)
        pd.testing.assert_frame_equal(rows[frame.columns], frame)

    def test_empty_input(self):
        rows = run([])
        self.assertTrue(rows.empty)
        self.assertIn("needs_review", rows.columns)


if __name__ == "__main__":
    unittest.main()
