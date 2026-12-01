import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class SqlModelTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        for name in ('schema.sql', 'procurement_views.sql'):
            self.db.executescript((ROOT / 'sql' / name).read_text(encoding='utf-8'))
        self.addCleanup(self.db.close)
        self.db.executescript('''
            INSERT INTO dim_mnn VALUES (1,'Амиодарон',NULL),(2,'Бисопролол',NULL);
            INSERT INTO dim_customer VALUES (1,'Тестовый регион');
            INSERT INTO dim_supplier VALUES (1),(2);
            INSERT INTO dim_date VALUES ('2026-01-01');
            INSERT INTO fact_contracts VALUES (1,1,'2026-01-01'),(2,NULL,NULL);
            INSERT INTO bridge_contract_supplier VALUES (1,1),(1,2),(2,2);
        ''')

    def item(self, i, c=1, m=1, amount=100, qty=1, repeat=None, status='Целевое МНН'):
        self.db.execute('''INSERT INTO fact_procurement_items
            (item_id,contract_id,mnn_id,amount_kopecks,quantity,unresolved_exact_repeat,
            repeat_group_id,needs_review,price_attributes_complete,match_status)
            VALUES (?,?,?,?,?,?,?,?,0,?)''',
            (i,c,m,amount,qty,int(repeat is not None),repeat,1,status))

    def query(self, sql):
        return self.db.execute(sql).fetchall()

    def test_exact_cents_and_unique_contracts(self):
        self.item(1); self.item(2,m=2,amount=201); self.item(3,c=2,amount=None,qty=None)
        self.item(4,m=None,status='Комбинация с целевым МНН',amount=99)
        self.assertEqual(self.query('SELECT * FROM v_procurement_total'),[(3,2,2,301,1)])
        self.assertEqual(sum(r[0] for r in self.query('SELECT contract_count FROM v_procurement_mnn')),3)

    def test_no_amount_is_not_zero(self):
        self.item(1,amount=None,qty=None)
        self.assertEqual(self.query('SELECT known_amount_kopecks FROM v_procurement_total'),[(None,)])

    def test_multi_supplier_does_not_duplicate_amount(self):
        self.item(1); self.item(2,c=2,amount=300)
        self.assertEqual(self.query('SELECT supplier_id,known_amount_kopecks FROM v_procurement_supplier ORDER BY supplier_id'),[(None,100),(2,300)])

    def test_repeat_and_missing_are_separate(self):
        self.item(1,repeat=7); self.item(2,repeat=7); self.item(3,repeat=8,amount=None,qty=None)
        self.item(4,repeat=8,amount=None,qty=None); self.item(5,c=2,amount=300)
        self.assertEqual(self.query('SELECT * FROM v_repeat_sensitivity ORDER BY scenario'),
                         [('A_keep_all',5,2,3,500,'ok'),('B_keep_one',3,2,2,400,'ok')])
        self.assertEqual(self.query('SELECT COUNT(*) FROM fact_procurement_items'),[(5,)])

    def test_inconsistent_repeat_rejected(self):
        self.item(1,repeat=7); self.item(2,repeat=7,amount=200)
        self.assertEqual(self.query("SELECT calculation_status,known_amount_kopecks FROM v_repeat_sensitivity WHERE scenario='B_keep_one'"),[('invalid_repeat_groups',None)])

    def test_singleton_repeat_rejected(self):
        self.item(1,repeat=7)
        self.assertEqual(self.query('SELECT COUNT(*) FROM v_invalid_repeat_groups'),[(1,)])

    def test_foreign_keys(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.item(1,c=999)

    def test_registry_does_not_inflate_eis(self):
        self.item(1)
        self.db.executemany('INSERT INTO fact_drug_registry(registry_row_id,mnn_id) VALUES (?,1)',[(1,),(2,)])
        self.assertEqual(self.query('SELECT item_count,known_amount_kopecks FROM v_procurement_total'),[(1,100)])

    def test_unknown_region_is_preserved(self):
        self.item(1,c=2)
        self.assertEqual(self.query('SELECT contract_month,region,known_amount_kopecks FROM v_procurement_month_region'),[(None,None,100)])


if __name__ == '__main__':
    unittest.main()
