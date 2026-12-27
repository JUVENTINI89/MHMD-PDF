# -*- coding: utf-8 -*-
"""2.8.4: تصحيح جدول الحروف من الخط نفسه (glyph_fix) + المسافات اللي يحذفها pdfium."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DEJAVU = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
if os.name == "nt":
    DEJAVU = str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf")


def arabic_pdf():
    import pymupdf as fitz
    doc = fitz.open()
    page = doc.new_page()
    page.insert_font(fontname="dv", fontfile=DEJAVU)
    page.insert_text((50, 100), "مرحبا بكم", fontname="dv", fontsize=14)
    doc.subset_fonts()
    return doc.tobytes()


def broken(data, wrong):
    """يخرب جدول الحروف مثل ملفات وورد: {حرف: البديل الغلط}."""
    import pymupdf as fitz
    import glyph_fix
    doc = fitz.open("pdf", data)
    for x in range(1, doc.xref_length()):
        if doc.xref_get_key(x, "Subtype")[1] == "/Type0":
            tu = glyph_fix._ref(doc, x, "ToUnicode")
            m = glyph_fix.parse_cmap(doc.xref_stream(tu))
            m = {c: wrong.get(t, t) for c, t in m.items()}
            doc.update_stream(tu, glyph_fix.write_cmap(m))
    return doc.tobytes()


@unittest.skipUnless(Path(DEJAVU).is_file(), "خط عربي للاختبار")
class GlyphFix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import font_detect
        cls.old_dirs = os.environ.get("MHMD_FONT_DIRS")
        os.environ["MHMD_FONT_DIRS"] = str(Path(DEJAVU).parent)
        font_detect.font_files.cache_clear()
        font_detect.ps_index.cache_clear()

    @classmethod
    def tearDownClass(cls):
        import font_detect
        if cls.old_dirs is None:
            os.environ.pop("MHMD_FONT_DIRS", None)
        else:
            os.environ["MHMD_FONT_DIRS"] = cls.old_dirs
        font_detect.font_files.cache_clear()
        font_detect.ps_index.cache_clear()

    def test_cmap_roundtrip_with_ranges(self):
        import glyph_fix
        raw = (b"1 beginbfchar\n<0003> <0020>\nendbfchar\n2 beginbfrange\n<0010> <0011> <002D>\n"
               b"<01F4> <01F5> [<0020> <0622>]\nendbfrange\n")
        m = glyph_fix.parse_cmap(raw)
        self.assertEqual(m, {3: " ", 0x10: "-", 0x11: ".", 0x1F4: " ", 0x1F5: "آ"})
        self.assertEqual(glyph_fix.parse_cmap(glyph_fix.write_cmap(m)), m)

    def test_wrong_letters_restored_from_embedded_font(self):
        import pymupdf as fitz
        import glyph_fix
        bad = broken(arabic_pdf(), {"ر": " ", "ب": "ا"})
        with fitz.open("pdf", bad) as d:
            self.assertNotIn("ر", d[0].get_text())
        good = glyph_fix.fixed_bytes(bad)
        self.assertIsNotNone(good)
        with fitz.open("pdf", good) as d:
            text = d[0].get_text()
        self.assertEqual(text.count("ر"), 1)
        self.assertEqual(text.count("ب"), 2)

    def test_clean_file_untouched(self):
        import glyph_fix
        self.assertIsNone(glyph_fix.fixed_bytes(arabic_pdf()))

    def test_full_font_maps_positional_forms_and_ligatures(self):
        from fontTools.ttLib import TTFont
        import glyph_fix
        by_key = glyph_fix.full_font(DEJAVU)
        f = TTFont(DEJAVU)
        cmap = f.getBestCmap()
        for cp, want in ((0xFEEC, "ه"), (0xFE8E, "ا"), (0xFEFB, "لا")):
            if cp in cmap:
                self.assertEqual(by_key.get(glyph_fix.outline_key(f["glyf"], cmap[cp])), want)


class RestoredSpaces(unittest.TestCase):
    @staticmethod
    def ch(c, x0, x1, obj, y=100):
        return {"c": c, "x0": x0, "x1": x1, "y0": y, "y1": y + 10, "obj": obj, "generated": False}

    def test_space_goes_between_its_neighbours_in_rtl_order(self):
        import native_extract as ne
        # «هو مذكور»: pdfium يعطي الحروف من اليمين، والمسافة (كائن 3) انحذفت
        chars = [self.ch("ه", 40, 45, 1), self.ch("و", 35, 40, 2), self.ch("م", 25, 33, 4), self.ch("ذ", 20, 25, 5)]
        out = ne._put_spaces(chars, [(3, 33.5, 102, 12)])
        self.assertEqual("".join(c["c"] for c in out), "هو مذ")
        self.assertTrue(out[2]["restored"])

    def test_space_next_to_period_not_restored(self):
        import native_extract as ne
        chars = [self.ch("ة", 40, 45, 1), self.ch(".", 30, 32, 3)]
        self.assertEqual(len(ne._put_spaces(chars, [(2, 35, 102, 12)])), 2)


if __name__ == "__main__":
    unittest.main()


class V285(unittest.TestCase):
    def test_percent_and_comma_back_in_reading_order(self):
        import bidi_text as bt
        self.assertEqual(bt.tidy("البالغة ،%15 وتبين"), "البالغة 15%، وتبين")
        self.assertEqual(bt.tidy("نسبته %6.5 في"), "نسبته 6.5% في")
        self.assertEqual(bt.tidy("أعلاه، 15 بنداً"), "أعلاه، 15 بنداً")

    def test_title_row_merged_when_no_line_is_drawn(self):
        import native_extract as ne
        xs, ys = [0, 100, 200, 300], [0, 20, 40, 60]
        # عنوان: الصورة قسمته عند 200؛ الرسم فيه خطوط الأعمدة للصفين الثاني والثالث بس
        spans = [(0, 0, 0, 1), (0, 2, 0, 2)] + [(r, c, r, c) for r in (1, 2) for c in range(3)]
        verticals = [(x, 20, 60) for x in (100, 200)]
        out = ne.merge_by_vectors(spans, xs, ys, verticals)
        self.assertIn((0, 0, 0, 2), out)
        self.assertIn((1, 1, 1, 1), out)

    def test_no_drawing_keeps_image_cells(self):
        import native_extract as ne
        spans = [(0, 0, 0, 0), (0, 1, 0, 1)]
        self.assertEqual(ne.merge_by_vectors(spans, [0, 1, 2], [0, 1], []), spans)
