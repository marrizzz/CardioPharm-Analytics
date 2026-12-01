import sqlite3
import unittest
import pandas as pd
from src.load_eis import load

CFG = {'columns': dict(contract='c', amount='a', quantity='q', unit_price='p', date='d', customer='customer', region='region', supplier='supplier'), 'repeat_fields':['repeat_key']}


def row(**kw):
    r = dict(c='private-c', a='1,01', q='2', p='0,505', d='2026-01-01', customer='private-org', region='Test', supplier='private-s', repeat_key='x', match_status='Целевое МНН', mnn_normalized='Амиодарон', needs_review='True', price_attributes_complete='False', unresolved_exact_repeat='False', form_normalized='', strength_value='', strength_unit_normalized='', unit_normalized='', consumer_pack_size='', consumer_pack_unit='')
    return dict(r, **kw)


class LoaderTests(unittest.TestCase):
    def run_load(self, rows, cfg=CFG):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        return db, load(db, pd.DataFrame(rows), cfg)

    def test_import_and_sensitivity(self):
        db, result = self.run_load([row(unresolved_exact_repeat='True'),row(unresolved_exact_repeat='True'),row(a='',q='',p='',c='private-c2')])
        self.assertEqual(result, dict(rows=3,target_rows=3,target_contracts=2,known_amount_rows=2,known_amount_kopecks=202,both_missing_rows=1,alternative_amount_kopecks=101))
        self.assertNotIn('private-', '\n'.join(db.iterdump()))

    def test_unknown_amount(self):
        _, r = self.run_load([row(a='',q='')])
        self.assertIsNone(r['known_amount_kopecks'])

    def test_no_rounding(self):
        with self.assertRaises(ValueError):
            self.run_load([row(a='0,001')])

    def test_missing_mapping(self):
        with self.assertRaises(ValueError):
            self.run_load([row()], dict(CFG, repeat_fields=['absent']))

    def test_conflict(self):
        with self.assertRaises(ValueError):
            self.run_load([row(),row(d='2026-02-01')])

    def test_invalid_repeat(self):
        with self.assertRaises(ValueError):
            self.run_load([row(unresolved_exact_repeat='True')])

    def test_combination_separate(self):
        db, r = self.run_load([row(),row(match_status='Комбинация с целевым МНН',mnn_normalized='Амлодипин + Бисопролол')])
        self.assertEqual((r['rows'], r['target_rows'],r['known_amount_kopecks']), (2,1,101))

    def test_multiple_supplier(self):
        db, r = self.run_load([row(),row(supplier='another')])
        self.assertEqual(db.execute('SELECT supplier_id,known_amount_kopecks FROM v_procurement_supplier').fetchone(),(None,202))

    def test_bad_flag(self):
        with self.assertRaises(ValueError):
            self.run_load([row(needs_review='')])
