import json
import unittest
from src.build_snapshot import role_keys


class ManufacturerTests(unittest.TestCase):
    def test_explicit_combined_roles(self):
        value = "Вл.Держатель; Вып.к.Перв.Уп.Втор.Уп.Пр.Завод; Пр. - Другой завод;"
        self.assertEqual(json.loads(role_keys(value)), ["price:Другой завод", "price:Завод"])

    def test_unnamed_role(self):
        self.assertEqual(json.loads(role_keys("Организация; Вл.Держатель; Перв.Уп.Фасовщик")), [])
