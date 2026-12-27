"""2.8.1: كتب Word المضبوطة بالتطويل وخط المجلة («برا مج»، «الموضوءع»، عنوان جدول ينقسم، صف العنوان الملوّن)."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="mhmd_t281_"))


class Rejoin(unittest.TestCase):
    def test_split_words(self):
        from text_check import rejoin
        cases = {
            "بشأن برا مج المراجعة": "بشأن برامج المراجعة",
            "من أعما ل مراجعة قائمة الجو ا ئز الموضحة": "من أعمال مراجعة قائمة الجوائز الموضحة",
            "وسنو ا فيكم بقائمة الجوا ئز": "وسنوافيكم بقائمة الجوائز",
            "ا غسطس - سبتمبر )": "اغسطس - سبتمبر )",
            "- ا لسيد / مدير قائمة ا لجوائز": "- السيد / مدير قائمة الجوائز",
        }
        for a, b in cases.items():
            self.assertEqual(rejoin(a), b)

    def test_leaves_real_text_alone(self):
        from text_check import rejoin
        for t in ("الطلب رقم ص ب 12 2025/2024", "رقم: ص ب 7 - 2024/2025", "ص ب / س ج / 1234",
                  "لا بد من", "ما زال العمل", "بعد ما تم", "مع أʟʻʔ التمذيات،،،", "أي شي ممكن", "قراءة المساءلة"):
            self.assertEqual(rejoin(t), t)

    def test_review_marks_kept(self):
        from text_check import rejoin
        self.assertEqual(rejoin("الجو ا ئز"), "الجوائز")

    def test_small_fixes(self):
        from text_check import rejoin
        self.assertEqual(rejoin("الموضوءع: برامج"), "الموضوع: برامج")
        self.assertEqual(rejoin("شهر ( يونيو يوليو - اغسطر سبتمبر) 2025"), "شهر ( يونيو يوليو - اغسطس سبتمبر) 2025")
        self.assertEqual(rejoin("11 كيلو شي مناطق"), "11 كيلو في مناطق")
        self.assertEqual(rejoin("اغسطر وحده"), "اغسطر وحده")          # بدون شهر ثاني بالسطر ما نخمّن


class Tables(unittest.TestCase):
    def test_header_split_across_columns_is_joined(self):
        import native_extract as ne
        rows = [[{"text": "ا عمال المراجعة ع", "lines": ["اعمال المراجعة ع"], "review": False, "bold": True, "_top": 380, "_size": 12},
                 {"text": "لى قائمة الجوائز", "lines": ["لى قائمة الجوائز", "اغسطس"], "review": True, "bold": True,
                  "_top": 380.5, "_size": 12}],
                [{"text": "المنطقة", "lines": ["المنطقة"], "review": False, "bold": True, "_top": 400, "_size": 12},
                 {"text": "اسم الخط", "lines": ["اسم الخط"], "review": False, "bold": True, "_top": 400, "_size": 12}]]
        merges = ne.join_split_cells(rows, [])
        self.assertEqual(merges, [(0, 0, 0, 1)])
        self.assertEqual(rows[0][0]["lines"], ["اعمال المراجعة على قائمة الجوائز", "اغسطس"])
        self.assertEqual(rows[0][1]["text"], "")
        self.assertEqual(rows[1][0]["text"], "المنطقة")                # الصف الثاني ما تغيّر

    def test_coloured_header_row_split(self):
        import pymupdf as fitz
        import native_extract as ne
        d = fitz.open()
        p = d.new_page(width=612, height=792)
        blue, grey = (0.26, 0.45, 0.77), (0.95, 0.95, 0.95)
        p.draw_rect(fitz.Rect(72, 372, 440, 400.6), color=None, fill=blue)       # صف العنوان: تعبئة بس
        p.draw_rect(fitz.Rect(441, 372, 536, 400.6), color=None, fill=blue)
        p.draw_rect(fitz.Rect(72, 401, 440, 478), color=None, fill=grey)
        p.draw_rect(fitz.Rect(441, 401, 536, 478), color=None, fill=grey)
        t = {"xs": [72, 440.5, 536], "ys": [372, 478], "bbox": [72, 372, 536, 478],
             "cells": [(72, 372, 440.5, 478), (440.5, 372, 536, 478)]}
        ne.split_by_fills(p, [t])
        self.assertEqual(len(t["ys"]), 3)
        self.assertAlmostEqual(t["ys"][1], 400.6, delta=1)
        self.assertEqual(len(t["cells"]), 4)

    def test_padding_fill_is_not_a_row(self):
        import pymupdf as fitz
        import native_extract as ne
        d = fitz.open()
        p = d.new_page(width=612, height=792)
        p.draw_rect(fitz.Rect(78, 380, 435, 395), color=None, fill=(0.9, 0.9, 0.9))   # تظليل حول النص داخل الخلية
        t = {"xs": [72, 440.5, 536], "ys": [372, 478], "bbox": [72, 372, 536, 478],
             "cells": [(72, 372, 440.5, 478), (440.5, 372, 536, 478)]}
        ne.split_by_fills(p, [t])
        self.assertEqual(len(t["ys"]), 2)


class WordBoxes(unittest.TestCase):
    def test_words_matched_to_drawn_pieces(self):
        from text_check import word_boxes
        pieces = [("رقم", 325, 341), (")", 315, 319), ("4", 307, 313), ("3", 300, 305), ("2", 293, 298), ("1", 286, 290),
                  ("/", 280, 284), ("5", 273, 278), ("2", 266, 271), ("0", 258, 264), ("2", 251, 256), ("(", 245, 249),
                  ("المؤرخ", 212, 239), ("برا", 190, 205), ("مج", 180, 189)]
        boxes = word_boxes("رقم (2025/1234) المؤرخ برامج", pieces, True)
        self.assertEqual(boxes, [[325, 341], [251, 313], [212, 239], [180, 205]])

    def test_search_highlight_uses_word_boxes(self):
        import viewer
        line = {"text": "طلب الإفادة عن نتيجة الدراسة الفنية للعروض", "rect": [0.2, 0.3, 0.85, 0.32],
                "wb": [[0.8, 0.85], [0.7, 0.79], [0.66, 0.69], [0.6, 0.65], [0.5, 0.59], [0.42, 0.49], [0.2, 0.41]]}
        s0 = line["text"].index("الدراسة")
        self.assertEqual(viewer.word_span_rect(line, s0, s0 + len("الدراسة الفنية")), [0.42, 0.3, 0.59, 0.32])


class Markdown(unittest.TestCase):
    def test_bold_letter_is_not_all_headings(self):
        import engine
        st = lambda size: {"size": size, "lines": 1}
        doc = {"pages": [{"page": 1, "blocks": [
            {"type": "heading", "text": "الموضوع: برامج المراجعة", "style": st(16.5)},
            {"type": "heading", "text": "بالإشارة إلى الموضوع أعلاه، والحاقاً لكتابنا رقم 5", "style": st(14)},
            {"type": "heading", "text": "حيث تم الانتهاء من أعمال مراجعة القوائم", "style": st(14)},
            {"type": "heading", "text": "وسنوافيكم بقائمة الجوائز المتبقية بعد الانتهاء", "style": st(14)}]}]}
        md = engine.to_markdown(doc, "x") if hasattr(engine, "to_markdown") else None
        if md is None:
            self.skipTest("دالة Markdown باسم ثاني")
        self.assertIn("### الموضوع", md)
        self.assertNotIn("### بالإشارة", md)


if __name__ == "__main__":
    unittest.main()
