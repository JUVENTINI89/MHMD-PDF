"""2.7.2: الضغط ما يخرّب السكانر، والحفظ ما يكتب فوق ملفات ثانية ولا يضيّع الفهرس."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="mhmd_t271_"))
os.environ.setdefault("MHMD_WORK", str(TMP / "work"))
os.environ.setdefault("LOCALAPPDATA", str(TMP / "local"))

import pymupdf as fitz  # noqa: E402
import engine  # noqa: E402
import viewer  # noqa: E402

import selftest_page  # noqa: E402
SCAN = Path(selftest_page.make(TMP / "scan.pdf"))


def render(path, dpi=40):
    with fitz.open(str(path)) as d:
        pix = d[0].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
        return pix.width, pix.height, pix.samples


class Compression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ws = viewer.Workspace()
        cls.ws.open([str(SCAN)])
        cls.out = {}
        for lv in ("light", "medium", "strong", "max"):
            p, _ = cls.ws.write(str(TMP / f"c_{lv}.pdf"), compress=lv)
            cls.out[lv] = Path(p)

    def test_sizes_shrink_in_order(self):
        s = {k: v.stat().st_size for k, v in self.out.items()}
        self.assertGreater(s["light"], s["medium"])
        self.assertGreater(s["medium"], s["strong"])
        self.assertGreater(s["strong"], s["max"])

    def test_page_still_looks_the_same(self):
        """rewrite_images كان يطلّع خطوط مشوّهة على صور السكانر الرمادية."""
        w, h, base = render(SCAN)
        for lv, path in self.out.items():
            w2, h2, img = render(path)
            self.assertEqual((w, h), (w2, h2))
            diff = sum(abs(a - b) for a, b in zip(base, img)) / len(base)
            self.assertLess(diff, 8, f"{lv}: الصفحة تغيّر شكلها ({diff:.1f})")

    def test_converts_after_compression(self):
        for lv in ("light", "medium", "strong"):
            r = engine.convert(str(self.out[lv]), str(TMP / f"o_{lv}"), markdown_only=True)
            text = Path(r["md"]).read_text(encoding="utf-8-sig").replace(",", "")
            self.assertIn("142300", text, lv)
            self.assertIn("مطابق للشروط", text, lv)

    def test_low_resolution_warns(self):
        r = engine.convert(str(self.out["max"]), str(TMP / "o_max"), markdown_only=True)
        self.assertTrue(any("دقتها منخفضة" in w for w in r["warnings"]), r["warnings"])


class Outputs(unittest.TestCase):
    def test_versions_in_same_folder_do_not_overwrite(self):
        d = TMP / "ver"
        d.mkdir(exist_ok=True)
        for v in ("v1", "v2"):
            shutil.copy(SCAN, d / f"report.{v}.pdf")
        a = engine.convert(str(d / "report.v1.pdf"), str(d / "out"), markdown_only=True)
        b = engine.convert(str(d / "report.v2.pdf"), str(d / "out"), markdown_only=True)
        self.assertNotEqual(a["md"], b["md"])
        self.assertTrue(Path(a["md"]).is_file() and Path(b["md"]).is_file())

    def test_markdown_only_matches_full(self):
        a = engine.convert(str(SCAN), str(TMP / "full"))
        b = engine.convert(str(SCAN), str(TMP / "mdonly"), markdown_only=True)
        self.assertEqual(Path(a["md"]).read_text(encoding="utf-8-sig"), Path(b["md"]).read_text(encoding="utf-8-sig"))
        self.assertIsNone(b["docx"])

    def test_bookmarks_and_labels_kept(self):
        d = fitz.open()
        for i in range(4):
            d.new_page().insert_text((72, 72), f"page {i + 1}")
        d.set_toc([[1, "مقدمة", 1], [1, "الفصل الأول", 2], [2, "بند", 3], [1, "الفصل الثاني", 4]])
        d.set_page_labels([{"startpage": 0, "prefix": "", "style": "r", "firstpagenum": 1},
                           {"startpage": 1, "prefix": "", "style": "D", "firstpagenum": 1}])
        d.save(str(TMP / "toc.pdf"))
        ws = viewer.Workspace()
        ws.open([str(TMP / "toc.pdf")])
        for lv in (False, "light"):
            p, _ = ws.write(str(TMP / f"toc_{lv}.pdf"), compress=lv)
            with fitz.open(p) as f:
                self.assertEqual(len(f.get_toc()), 4)
                self.assertEqual([f[i].get_label() for i in range(4)], ["i", "1", "2", "3"])
        p, _ = ws.write(str(TMP / "toc_sub.pdf"), [ws.pages[i]["uid"] for i in (0, 3)])
        with fitz.open(p) as f:
            self.assertEqual(f.get_toc(), [[1, "مقدمة", 1], [1, "الفصل الثاني", 2]])



if __name__ == "__main__":
    unittest.main()


class CellsAfterCompression(unittest.TestCase):
    """كل مبلغ بقيمته (والفاصلة العشرية) وكل نص خلية: يا يطابق الأصل، يا يكون معلَّم للمراجعة. ما يتغيّر بصمت."""

    @staticmethod
    def cells(pdf, out):
        import json
        r = engine.convert(str(pdf), str(out))
        model = json.loads(Path(r["review_model"]).read_text(encoding="utf-8"))
        found = {}
        for p in model["pages"]:
            for b in p["blocks"]:
                if b["type"] == "table":
                    for i, row in enumerate(b.get("rows") or []):
                        if i < (b.get("header_rows") or 1):
                            continue                              # الترويسة: عناوين أعمدة، مو مبالغ
                        for j, c in enumerate(row):
                            found[(p["page"], b.get("index"), i, j)] = ((c.get("text") or "").strip(), bool(c.get("review")))
        return r, found

    def test_no_silent_changes(self):
        ws = viewer.Workspace()
        ws.open([str(SCAN)])
        _, base = self.cells(SCAN, TMP / "cells_base")
        self.assertTrue(any(t for t, _ in base.values()))
        for lv in ("light", "medium", "strong", "max"):
            p, _ = ws.write(str(TMP / f"cells_{lv}.pdf"), compress=lv)
            r, got = self.cells(p, TMP / f"cells_{lv}")
            import re
            num = re.compile(r"\d[\d,٫.]{2,}")              # مبالغ وأرقام (3 خانات فأكثر)
            silent = []
            for k, (text, _) in base.items():
                now, flagged = got.get(k, ("", False))
                if not text or flagged:
                    continue
                if num.findall(text) != num.findall(now):            # رقم تغيّر (قيمة أو فاصلة)
                    silent.append((k, text, now))
                elif not now:                                         # نص سقط من الخلية
                    silent.append((k, text, now))
            self.assertEqual(silent, [], f"{lv}: تغيّر بدون علامة")

    def test_excel_amounts_exact(self):
        """المبلغ في Excel نفس قيمة الأصل بالضبط (125480.5 مو 125480500)."""
        import openpyxl
        r, _ = self.cells(SCAN, TMP / "xl_base")
        wb = openpyxl.load_workbook(r["xlsx"], data_only=True)
        nums = [c.value for ws in wb.worksheets for row in ws.iter_rows() for c in row if isinstance(c.value, (int, float))]
        self.assertIn(142300, [round(n, 3) for n in nums])
        self.assertTrue(all(n < 10_000_000 for n in nums), nums)


class NamesAndNavigation(unittest.TestCase):

    def test_child_bookmark_not_moved_under_other_chapter(self):
        d = fitz.open()
        for i in range(5):
            d.new_page()
        d.set_toc([[1, "أ", 1], [1, "ب", 2], [2, "ب-1", 3], [1, "ج", 4], [2, "ج-1", 5]])
        d.set_page_labels([{"startpage": 0, "prefix": "ص", "style": "D", "firstpagenum": 1}])
        d.save(str(TMP / "nav.pdf"))
        ws = viewer.Workspace()
        ws.open([str(TMP / "nav.pdf")])
        p, _ = ws.write(str(TMP / "nav_sub.pdf"), [ws.pages[i]["uid"] for i in (0, 2, 4)])   # «ب» انحذفت
        with fitz.open(p) as f:
            self.assertEqual(f.get_toc(), [[1, "أ", 1], [1, "ب-1", 2], [1, "ج-1", 3]])
            self.assertEqual([f[i].get_label() for i in range(3)], ["ص1", "ص3", "ص5"])
