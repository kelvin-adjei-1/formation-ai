import unittest
from app import route

class RouteTests(unittest.TestCase):
    def test_root(self):
        self.assertEqual(route("/"), (200, {"name": "FormationAI fixture"}))

    def test_unknown(self):
        self.assertEqual(route("/missing")[0], 404)
