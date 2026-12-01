"""Сверка локального набора Power BI и публичной книги после записи."""
import sqlite3
import unittest
from contextlib import closing

import pandas as pd
from src.build_snapshot import DATA, ROOT


@unittest.skipUnless((DATA / "local_db/power_bi_portfolio/portfolio_matrix.csv").exists(),
                     "требуются проверенные локальные экспорты")
class ExportSnapshotTests(unittest.TestCase):
    def test_scenarios_and_keys(self):
        local = DATA / "local_db"
        read = lambda path: pd.read_csv(local / path)
        facts = read("power_bi/fact_procurement.csv")
        keys = read("power_bi/dim_mnn.csv").mnn_id
        self.assertTrue(keys.is_unique)
        self.assertFalse(facts.duplicated(["scenario","item_id"]).any())
        with closing(sqlite3.connect((local/"cardiopharm.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
            expected = pd.read_sql("SELECT * FROM v_repeat_sensitivity",db).set_index("scenario")
            for scenario,rows in facts.groupby("scenario"):
                sql = expected.loc[scenario]
                self.assertEqual(len(rows),sql.item_count)
                self.assertEqual(rows.contract_id.nunique(),sql.contract_count)
                self.assertEqual(int(rows.amount_kopecks.sum()),sql.known_amount_kopecks)
        for directory in ["power_bi","power_bi_registries","power_bi_portfolio"]:
            for path in (local/directory).glob("*.csv"):
                table = pd.read_csv(path)
                if "mnn_id" in table:
                    self.assertTrue(table.mnn_id.isin(keys).all(),path.name)
        regs = read("power_bi_portfolio/grls_snapshot.csv")
        self.assertEqual(regs.registry_row_id.nunique(),1507)
        self.assertEqual(regs.registration_id.nunique(),393)
        limits = read("power_bi_registries/fact_price_registry.csv")
        self.assertEqual(limits.record_status.eq("Действующая").sum(),1041)
        self.assertTrue(pd.to_numeric(facts.unit_price,errors="raise").gt(0).all())
        dates = pd.to_datetime(facts.contract_date,format="%Y-%m-%d",errors="raise")
        self.assertTrue(dates.between("2026-01-01","2026-10-31").all())

    def test_aggregate_workbook(self):
        matrix = pd.read_excel(ROOT/"reports/portfolio.xlsx","Матрица МНН")
        self.assertEqual(matrix["МНН"].nunique(),9)
        self.assertEqual(round(matrix["Известная сумма, ₽"].sum()*100),49426374339)
        self.assertEqual(matrix["Позиций"].sum(),4321)
