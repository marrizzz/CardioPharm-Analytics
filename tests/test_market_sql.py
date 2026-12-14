import sqlite3
import unittest
from contextlib import closing

from src.load_eis import ROOT


class ConcentrationTests(unittest.TestCase):
    def test_partial_attribution(self):
        with closing(sqlite3.connect(":memory:")) as db:
            for name in ("schema.sql", "procurement_views.sql", "market.sql"):
                db.executescript((ROOT / "sql" / name).read_text(encoding="utf-8"))
            db.executescript("""
                INSERT INTO dim_mnn VALUES(1, 'Тест', 'I');
                INSERT INTO dim_supplier VALUES(1);
                INSERT INTO fact_contracts VALUES(1,NULL,NULL),(2,NULL,NULL);
                INSERT INTO bridge_contract_supplier VALUES(1,1);
                INSERT INTO fact_procurement_items (
                    item_id, contract_id, mnn_id, match_status, amount_kopecks,
                    needs_review, price_attributes_complete, unresolved_exact_repeat
                ) VALUES (1,1,1,'Целевое МНН',100,0,0,0),
                         (2,2,1,'Целевое МНН',300,0,0,0);
            """)
            row = db.execute("""
                SELECT coverage_pct, top5_pct, hhi FROM market_concentration
                WHERE role = 'supplier'
            """).fetchone()
            self.assertEqual(row, (25.0, 25.0, None))
