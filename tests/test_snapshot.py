"""Проверка локального среза ноября 2026 года после запуска нормализации."""
from pathlib import Path
import unittest

import pandas as pd

DATA = Path(__file__).resolve().parents[1] / "data/private/eis"


@unittest.skipUnless((DATA / "normalized_items.csv.gz").is_file(), "требуется локальная выборка")
class SnapshotTests(unittest.TestCase):
    def test_snapshot(self):
        def read(name):
            return pd.read_csv(DATA / name, dtype="string", keep_default_na=False)

        original = read("working_rows.csv.gz")
        result = read("normalized_items.csv.gz")
        pd.testing.assert_frame_equal(original, result[original.columns])
        self.assertEqual(len(result), 16816)
        self.assertFalse(result.duplicated(["source_file", "source_record"]).any())
        self.assertEqual(result.match_status.value_counts().to_dict(), {
            "Целевое МНН": 4321, "Комбинация с целевым МНН": 15,
            "Вне девяти МНН": 12057, "На проверку": 423,
        })
        mono = result[result.match_status.eq("Целевое МНН")]
        self.assertEqual(mono["Номер реестровой записи контракта"].nunique(), 2873)
        incomplete = mono.unit_price_only.eq("True")
        self.assertEqual(incomplete.sum(), 71)
        self.assertTrue(mono.loc[incomplete, ["cost_kop", "qty_milli"]].eq("").all().all())
        self.assertEqual(pd.to_numeric(mono.cost_kop).sum(), 49426374339)
        disputed = mono[mono.unresolved_exact_repeat.eq("True")]
        self.assertEqual(len(disputed), 49)
        self.assertEqual(disputed.groupby(["source_file", "first_working_record"]).ngroups, 21)
        self.assertTrue(disputed.needs_review.eq("True").all())
