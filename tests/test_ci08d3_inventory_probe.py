import unittest


class InventoryProbeTests(unittest.TestCase):
    def test_new_suite_discovered_by_legacy_engine(self):
        self.assertEqual(1 + 1, 2)
