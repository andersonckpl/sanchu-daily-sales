"""New retail items get a category only through the approved list, and never override the master."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import daily_sales_rules as rules

HEAD = 'Item Code,Item Name,Generic,KOM,Generic Category\n'


class ItemMasterAdditionsTest(unittest.TestCase):
    def read(self, rows):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'item_master.csv'
            path.write_text(HEAD + rows)
            return rules.read_master(path)

    def test_addition_reuses_the_master_spelling(self):
        self.assertEqual(self.read('1,Tablet,Goods,Medicine,Tablets\n')['7469'], ('', 'Medicine', ''))

    def test_master_entry_wins(self):
        master = self.read('1,Tablet,Goods,Medicine,Tablets\n7469,Item,Goods,Food,Feed\n')
        self.assertEqual(master['7469'], ('Goods', 'Food', 'Feed'))

    def test_item_stays_unmapped_without_a_matching_category(self):
        self.assertNotIn('7469', self.read('1,Bowl,Goods,Food,Feed\n'))


if __name__ == '__main__':
    unittest.main()
