import sqlite3
import unittest
from pathlib import Path
import pandas as pd
from src.export_power_bi import export_tables

ROOT = Path(__file__).resolve().parents[1]


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        for name in ('schema.sql','procurement_views.sql'):
            self.db.executescript((ROOT/'sql'/name).read_text(encoding='utf-8'))
        self.db.executescript('''INSERT INTO dim_mnn VALUES(1,'Амиодарон',NULL);
        INSERT INTO fact_contracts VALUES(1,NULL,NULL);
        INSERT INTO dim_supplier VALUES(1),(2);
        INSERT INTO bridge_contract_supplier VALUES(1,1),(1,2);''')

    def item(self, i, q=2, amount=200, repeat=None):
        self.db.execute('''INSERT INTO fact_procurement_items(item_id,contract_id,mnn_id,match_status,
            form_normalized,strength_value,strength_unit,unit_normalized,quantity,unit_price,amount_kopecks,
            needs_review,price_attributes_complete,unresolved_exact_repeat,repeat_group_id)
            VALUES(?,1,1,'Целевое МНН','таблетки',200,'мг','шт',?,1,?,1,1,?,?)''',
            (i,q,amount,int(repeat is not None),repeat))

    def test_scenarios_and_supplier(self):
        self.item(1,repeat=7); self.item(2,repeat=7)
        fact = export_tables(self.db)['fact_procurement']
        self.assertEqual(len(fact),3)
        self.assertEqual(sum(r['amount_kopecks'] for r in fact if r['scenario']=='B_keep_one'),200)
        self.assertTrue(all(r['supplier_id'] is None and r['supplier_count']==2 for r in fact))

    def test_missing_and_price_approval(self):
        self.item(1); self.item(2,q=None,amount=None)
        groups = pd.DataFrame({'item_id':[1,2],'price_group':['verified']*2})
        fact = export_tables(self.db,groups)['fact_procurement'][:2]
        self.assertEqual([(r['price_a'],r['price_b'],r['both_missing']) for r in fact],[(1,1,0),(1,0,1)])
        self.assertIsNone(fact[1]['amount_kopecks'])

    def test_without_approval(self):
        self.item(1)
        self.assertEqual(export_tables(self.db)['fact_procurement'][0]['price_a'],0)

    def test_no_data(self):
        with self.assertRaises(ValueError):
            export_tables(self.db)
