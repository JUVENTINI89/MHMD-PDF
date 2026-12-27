"""خلايا بعرض أو ارتفاع صفر (صف جدول ضيق جداً) لا تكسر التحويل."""
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scan_page  # noqa: E402
import table_ocr  # noqa: E402


class EmptyCropsTests(unittest.TestCase):
    def test_cc_stats_empty(self):
        for mod in (table_ocr, scan_page):
            count, labels, stats, _cents = mod.cc_stats(np.zeros((0, 7), np.uint8))
            self.assertEqual(count, 1)
            self.assertEqual(stats.shape, (1, 5))
            self.assertEqual(labels.shape, (0, 7))

    def test_cc_stats_normal(self):
        img = np.zeros((20, 20), np.uint8)
        img[2:5, 2:5] = 1
        img[10:15, 10:12] = 1
        self.assertEqual(table_ocr.cc_stats(img)[0], 3)

    def test_empty_cells(self):
        with tempfile.TemporaryDirectory() as tmp:
            for shape in ((0, 40), (40, 0), (2, 50), (0, 0)):
                crop = np.full(shape, 255, np.uint8)
                self.assertFalse(table_ocr.isolated_dash(crop))
                r = table_ocr.ocr_cell(crop, Path(tmp))
                self.assertEqual(r["text"], "")


if __name__ == "__main__":
    unittest.main()
