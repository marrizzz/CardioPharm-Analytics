import sqlite3
import unittest
from pathlib import Path
import pandas as pd
from src.analyze_procurement import analyze

ROOT = Path(__file__).resolve().parents[1]


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        for name in ('schema.sql','procurement_views.sql'):
            self.db.executescript((ROOT/'sql'/name).read_text(encoding='utf-8'))
        self.db.executescript("INSERT INTO dim_mnn VALUES(1,'Амиодарон',NULL); INSERT INTO fact_contracts VALUES(1,NULL,NULL);")

    def item(self, i, q=2, amount=200, price=1, repeat=None):
        self.db.execute('''INSERT INTO fact_procurement_items(item_id,contract_id,mnn_id,match_status,
            form_normalized,strength_value,strength_unit,unit_normalized,quantity,unit_price,amount_kopecks,
            needs_review,price_attributes_complete,unresolved_exact_repeat,repeat_group_id)
            VALUES(?,1,1,'Целевое МНН','таблетки',200,'мг','шт',?,?,?,1,1,?,?)''',
            (i,q,price,amount,int(repeat is not None),repeat))

    def groups(self, ids):
        return pd.DataFrame({'item_id':ids,'price_group':['verified']*len(ids)})

    def test_no_data(self):
        with self.assertRaises(ValueError):
            analyze(self.db)

    def test_no_price_group(self):
        self.item(1)
        self.assertNotIn('price_keep_all',analyze(self.db))

    def test_missing_and_repeat_separate(self):
        self.item(1,repeat=7); self.item(2,repeat=7); self.item(3,q=None,amount=None,price=3)
        r = analyze(self.db,self.groups([1,2,3]))
        a,b = r['price_keep_all'][0],r['price_keep_one'][0]
        self.assertEqual((a['a_n'],a['b_n'],b['a_n'],b['b_n']),(3,2,2,1))
        self.assertAlmostEqual(a['a_mean'],5/3)
        self.assertEqual((a['weighted_price_a'],a['weighted_price_b']),(1,1))
        self.assertIsNone(b['b_variance'])
        self.assertEqual(r['missing_mnn'][0]['both_missing'],1)

    def test_inconsistent_price_excluded_from_complete(self):
        self.item(1,amount=500)
        a = analyze(self.db,self.groups([1]))['price_keep_all'][0]
        self.assertEqual((a['a_n'],a['b_n']),(1,0))
        self.assertIsNone(a['weighted_price_b'])

    def test_accumulated_rounding(self):
        self.item(1, q=100, price=1.01, amount=10060)
        result = analyze(self.db, self.groups([1]))['price_keep_all'][0]
        self.assertEqual(result['b_n'], 1)
        self.assertAlmostEqual(result['weighted_price_b'], 1.006)

    def test_unknown_item(self):
        self.item(1)
        with self.assertRaises(ValueError):
            analyze(self.db,self.groups([99]))

    def test_incompatible_group(self):
        self.item(1); self.item(2)
        self.db.execute('UPDATE fact_procurement_items SET strength_value=100 WHERE item_id=2')
        with self.assertRaises(ValueError):
            analyze(self.db,self.groups([1,2]))

    def test_invalid_repeat(self):
        self.item(1,repeat=7)
        with self.assertRaises(ValueError):
            analyze(self.db)

    def test_partial_repeat_approval_rejected(self):
        self.item(1,repeat=7); self.item(2,repeat=7)
        with self.assertRaises(ValueError):
            analyze(self.db,self.groups([1]))
