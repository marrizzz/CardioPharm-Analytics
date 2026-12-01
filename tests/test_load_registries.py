import sqlite3
import unittest
from pathlib import Path
import pandas as pd
from src.load_eis import NAMES
from src.load_registries import load_registries

ROOT = Path(__file__).resolve().parents[1]


def grls(**kw):
    return dict(dict(mnn='Амиодарон',form='таблетки',strength='200',strength_unit='мг',
                     manufacturer_keys='["test:A","test:B"]',registration_key='test:RU'), **kw)


def price(**kw):
    return dict(dict(mnn='Амиодарон',form='таблетки',strength='200',strength_unit='мг',
                     manufacturer_keys='["test:A"]',pack_size='30',pack_unit='шт',registered_price='12,50',
                     effective_from='2026-01-01',effective_to='',status='Действующая'), **kw)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        for f in ('schema.sql','procurement_views.sql','registry_summary.sql'):
            self.db.executescript((ROOT/'sql'/f).read_text(encoding='utf-8'))
        self.db.executemany('INSERT INTO dim_mnn(mnn_id,mnn_name) VALUES(?,?)', enumerate(NAMES,1))
        self.db.execute('INSERT INTO fact_contracts VALUES(1,NULL,NULL)')
        self.db.execute("""INSERT INTO fact_procurement_items(item_id,contract_id,mnn_id,match_status,amount_kopecks,needs_review,price_attributes_complete,unresolved_exact_repeat) VALUES(1,1,1,'Целевое МНН',101,0,0,0)""")
        self.db.commit()

    def load(self, g=None, p=None):
        return load_registries(self.db,pd.DataFrame(g if g is not None else [grls()]),pd.DataFrame(p if p is not None else [price()]))

    def test_counts_and_unchanged_eis(self):
        before=self.db.execute('SELECT * FROM v_procurement_total').fetchone()
        report=self.load([grls(),grls()],[price(),price(status='Изменённая')])
        self.assertEqual((report['grls_rows'],report['known_registration_ids'],report['price_rows']),(2,1,2))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM v_price_registry_active_snapshot').fetchone(),(1,))
        self.assertEqual(self.db.execute('SELECT * FROM v_procurement_total').fetchone(),before)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM dim_manufacturer').fetchone(),(2,))
        self.assertNotIn('test:', '\n'.join(self.db.iterdump()))

    def test_multiple_manufacturers_do_not_duplicate_assortment(self):
        self.load()
        self.assertEqual(self.db.execute('SELECT registry_rows FROM v_grls_assortment').fetchone(),(1,))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM v_grls_manufacturer').fetchone(),(2,))

    def test_unknown_status_rolls_back(self):
        with self.assertRaises(ValueError):
            self.load(p=[price(status='?')])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM fact_drug_registry').fetchone(),(0,))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM dim_manufacturer').fetchone(),(0,))

    def test_unknown_mnn_rejected(self):
        with self.assertRaises(ValueError): self.load(g=[grls(mnn='Неизвестно')])

    def test_existing_data_not_replaced(self):
        self.load()
        with self.assertRaises(ValueError): self.load()
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM fact_price_registry').fetchone(),(1,))

    def test_missing_values_remain_null(self):
        self.load([grls(registration_key='',manufacturer_keys='')],[price(registered_price='',effective_from='')])
        self.assertEqual(self.db.execute('SELECT registration_id FROM fact_drug_registry').fetchone(),(None,))
        self.assertEqual(self.db.execute('SELECT registered_price,effective_from FROM fact_price_registry').fetchone(),(None,None))

    def test_invalid_date_interval(self):
        with self.assertRaises(ValueError): self.load(p=[price(effective_to='2025-01-01')])

    def test_invalid_manufacturers(self):
        with self.assertRaises(ValueError): self.load(g=[grls(manufacturer_keys='["x","x"]')])
