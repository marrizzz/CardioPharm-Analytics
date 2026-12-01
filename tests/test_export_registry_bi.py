import sqlite3
import unittest
from pathlib import Path
from src.export_registry_bi import export_registry_tables

ROOT = Path(__file__).resolve().parents[1]


class RegistryExportTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript((ROOT/'sql/schema.sql').read_text(encoding='utf-8'))
        self.db.executescript('''INSERT INTO dim_mnn VALUES(1,'Амиодарон',NULL);
        INSERT INTO dim_manufacturer VALUES(1),(2);
        INSERT INTO fact_drug_registry VALUES(1,1,'Амиодарон',10,'таблетки',200,'мг'),
          (2,1,'Амиодарон',10,'таблетки',200,'мг'),(3,1,'Амиодарон',NULL,NULL,NULL,NULL);
        INSERT INTO bridge_registry_manufacturer VALUES(1,1),(1,2),(2,1);
        INSERT INTO fact_price_registry VALUES(1,1,'Амиодарон','таблетки',200,'мг',30,'шт',12.5,'2026-01-01',NULL,'Действующая'),
          (2,1,'Амиодарон','таблетки',200,'мг',30,'шт',NULL,NULL,NULL,'Изменённая');''')

    def test_independent_grains(self):
        t = export_registry_tables(self.db)
        self.assertEqual(len(t['fact_drug_registry'][1]),3)
        self.assertEqual(len(t['fact_price_registry'][1]),2)
        self.assertEqual(len(t['grls_manufacturer_links'][1]),4)
        self.assertEqual({r[0] for r in t['grls_manufacturer_links'][1]}, {1,2,3})

    def test_unknowns_preserved(self):
        t = export_registry_tables(self.db)
        self.assertEqual(t['grls_manufacturer_links'][1][-1],(3,1,None,None))
        self.assertIsNone(t['fact_price_registry'][1][-1][7])

    def test_no_registry_fails(self):
        self.db.execute('DELETE FROM fact_price_registry')
        with self.assertRaises(ValueError):
            export_registry_tables(self.db)

    def test_bad_foreign_key_fails(self):
        self.db.commit()
        self.db.execute('PRAGMA foreign_keys=OFF')
        self.db.execute('UPDATE fact_price_registry SET mnn_id=99')
        with self.assertRaises(ValueError):
            export_registry_tables(self.db)

    def test_no_eis_dependency(self):
        self.db.execute('INSERT INTO fact_contracts VALUES(1,NULL,NULL)')
        before = export_registry_tables(self.db)
        self.db.execute("INSERT INTO fact_procurement_items(item_id,contract_id,mnn_id,match_status,amount_kopecks,needs_review,price_attributes_complete,unresolved_exact_repeat) VALUES(1,1,1,'Целевое МНН',100,0,0,0)")
        self.assertEqual(export_registry_tables(self.db),before)
