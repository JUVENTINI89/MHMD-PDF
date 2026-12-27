# -*- coding: utf-8 -*-
"""اختبارات ترتيب النص العربي. التشغيل:  python -m unittest discover -s tests -v"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bidi_text as bt
import engine
import office_export


def logical(visual_units):
    marked, rtl, _ = bt.visual_to_logical(visual_units)
    return bt.balance_brackets(bt.finish(marked, bt.bracket_vote(marked) > 0))


class Order(unittest.TestCase):
    def test_number_and_date_keep_their_digits_order(self):
        # على الصفحة من اليسار: «بشأن 15/03/2025 المؤرخ (2025/1234) رقم»
        units = ["بشأن", " ", *"15/03/2025", " ", "المؤرخ", " ", "(", *"2025/1234", ")", " ", "رقم"]
        self.assertEqual(logical(units), "رقم (2025/1234) المؤرخ 15/03/2025 بشأن")

    def test_amount_is_not_reversed(self):
        units = ["ر.س", " ", *"125,480.500", " ", "قدره"]
        self.assertEqual(logical(units), "قدره 125,480.500 ر.س")

    def test_unit_after_number(self):
        self.assertEqual(logical([*"cm", " ", *"25", " ", "طول"]), "طول 25 cm")

    def test_standard_name_keeps_its_number(self):
        self.assertEqual(logical([*"ISO", " ", *"12345-1", " ", "وفق"]), "وفق ISO 12345-1")

    def test_brackets_around_latin(self):
        units = ["مطابق", " ", "(", *"XYZ", " ", *"Trading", " ", "شركة", ")", " ", "الأول"]
        self.assertEqual(logical(units), "الأول (شركة XYZ Trading) مطابق")

    def test_number_before_bracketed_latin(self):
        units = ["(", *"Type", " ", *"Test", ")", " ", "7", " ", "رقم"]
        self.assertEqual(logical(units), "رقم 7 (Type Test)")

    def test_percent_drawn_left_of_number(self):
        self.assertEqual(logical([".", "%", *"98.5", " ", "بنسبة"]), "بنسبة 98.5%.")

    def test_slash_reference(self):
        self.assertEqual(logical([*"12/2024", "/", "م", " ", "صب"]), "صب م/12/2024")

    def test_english_line_untouched(self):
        self.assertEqual(logical(list("Paper size is 21/29.7 cm.")), "Paper size is 21/29.7 cm.")

    def test_brackets_stored_by_meaning(self):
        # Word يخزّن القوس بمعناه: الأيمن «(» والأيسر «)»
        units = [")", "س", ".", "ر", " ", *"33,000.000", "(", " ", "المورد"]
        self.assertEqual(logical(units), "المورد (33,000.000 ر.س)")

    def test_mixed_bracket_storage_is_balanced(self):
        self.assertEqual(bt.balance_brackets("الأول (شركة XYZ( مطابق (1) و(2)"), "الأول (شركة XYZ) مطابق (1) و(2)")
        self.assertEqual(bt.balance_brackets("سليمة (كما هي) و(هذه)"), "سليمة (كما هي) و(هذه)")

    def test_presentation_forms(self):
        self.assertEqual(bt.normalize("ﻻ"), "لا")


class Runs(unittest.TestCase):
    def test_word_runs_split_by_direction(self):
        runs = office_export.split_runs("رقم (2025/1234) المؤرخ 15/03/2025")
        self.assertEqual("".join(t for t, _ in runs), "رقم (2025/1234) المؤرخ 15/03/2025")
        self.assertEqual([t for t, ltr in runs if ltr], ["2025/1234", "15/03/2025"])

    def test_pages(self):
        self.assertEqual(engine.parse_pages("2-4,8", 10), [2, 3, 4, 8])
        self.assertEqual(engine.parse_pages("٢-٣", 10), [2, 3])
        self.assertEqual(engine.parse_pages("", 3), [1, 2, 3])
        with self.assertRaises(ValueError):
            engine.parse_pages("50", 3)


if __name__ == "__main__":
    unittest.main()
