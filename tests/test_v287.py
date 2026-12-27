# -*- coding: utf-8 -*-
"""2.8.7: ورقة (كلمات بس، الأرقام منا)، فهرس الخطوط المحفوظ، الضغطتين ما تفتح التحرير."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Merge(unittest.TestCase):
    def test_words_taken_numbers_kept(self):
        import waraqa_reader as w
        text, flag = w.merge("بالإشضارة إلى الموضوع رقم (12345)", "بالإشارة إلى الموضوع رقم (12345)", .99)
        self.assertEqual((text, flag), ("بالإشارة إلى الموضوع رقم (12345)", False))

    def test_wrong_number_never_enters_and_line_is_flagged(self):
        import waraqa_reader as w
        text, flag = w.merge("الرقم المدني 300010512345 لصاحب الطلب", "الرقم المدني 380010512345 لصاحب الطلب", .97)
        self.assertEqual((text, flag), ("الرقم المدني 300010512345 لصاحب الطلب", True))
        text, _ = w.merge("بقيمة إجضمالية 184,620.250 ر.س", "بقيمة إجمالية 184,620250 ر.س", .97)
        self.assertEqual(text, "بقيمة إجمالية 184,620.250 ر.س")

    def test_order_and_punctuation_stay_ours(self):
        import waraqa_reader as w
        ours = "4- الوثيقة رقم (3-2) (الأعمال المطلوبة): المتعلقة بهما ف المنطقة"
        text, _ = w.merge(ours, "٤- الوثيقة رقم (2- 3) (الأعمال المطلوبة) : المتعلقة بهما في المنطقة", .99)
        self.assertEqual(text, ours.replace(" ف ", " في "))
        self.assertEqual(w.merge("السيد / المدير المساعد", "السيد، المدير المساعد", .99)[0], "السيد / المدير المساعد")

    def test_pure_number_and_weak_reading_ignored(self):
        import waraqa_reader as w
        self.assertEqual(w.merge("8,750.500", "8,750 .500", 1.0), ("8,750.500", False))
        self.assertEqual(w.merge("الموضضوع", "الموضوع", .5), ("الموضضوع", False))

    def test_tab_kept(self):
        import waraqa_reader as w
        text, _ = w.merge("السيد / رئيس قسم الششراء\tالمحترم", "السيد / رئيس قسم الشراء المحترم", .99)
        self.assertEqual(text, "السيد / رئيس قسم الشراء\tالمحترم")

    def test_on_by_default_and_missing_model_is_harmless(self):
        import app
        import waraqa_reader as w
        self.assertTrue(app.DEFAULT_SETTINGS["waraqaOn"])
        with mock.patch.object(w, "MODEL", Path("nope.onnx")), mock.patch.object(w, "ENABLED", True):
            self.assertFalse(w.active())
            self.assertFalse(w.available())


class FontIndex(unittest.TestCase):
    def test_second_start_does_not_open_fonts(self):
        import font_detect as f
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
            f.ps_index.cache_clear()
            first = f.ps_index()
            f.ps_index.cache_clear()
            with mock.patch.object(f, "_font_names", side_effect=AssertionError("opened")):
                self.assertEqual(f.ps_index(), first)
        f.ps_index.cache_clear()


class DoubleClick(unittest.TestCase):
    def test_reading_never_opens_the_editor(self):
        js = (ROOT / "ui2" / "editor.js").read_text(encoding="utf-8")
        body = js[js.index('addEventListener("dblclick"'):]
        self.assertLess(body.index('if (S.mode === "read") return selectWordAt'), body.index("editSourceLine("))


if __name__ == "__main__":
    unittest.main()
