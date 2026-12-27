# -*- coding: utf-8 -*-
"""اختبارات التحسينات: صيغ Excel، مقارنة PDF، القاموس الفوري، المراجعة، المساحة، والواجهة."""
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

import numpy as np
import openpyxl
import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as mhmd_app  # noqa: E402
import diff_pdf  # noqa: E402
import engine  # noqa: E402
import lexicon  # noqa: E402
import office_export  # noqa: E402
import review_api  # noqa: E402
import scan_page  # noqa: E402
import viewer  # noqa: E402


def _make_pdf(path, pages_text):
    doc = fitz.open()
    for txt in pages_text:
        p = doc.new_page(width=595, height=842)
        p.insert_text((72, 100), txt, fontsize=14)
    doc.save(path)
    doc.close()


class ExcelSumTests(unittest.TestCase):
    def test_matching_totals_emit_sum_formula_and_mismatch_stays_literal(self):
        def cell(t):
            return {"text": t, "lines": [t], "review": False}

        block = {
            "type": "table",
            "index": 1,
            "columns": 2,
            "rtl": False,
            "header_rows": 1,
            "merges": [],
            "rows": [
                [cell("Item"), cell("Amount")],
                [cell("A"), cell("100.50")],
                [cell("B"), cell("200.25")],
                [cell("Subtotal"), cell("300.75")],
                [cell("C"), cell("50.00")],
                [cell("D"), cell("25.00")],
                [cell("Subtotal"), cell("75.00")],
                [cell("Grand Total"), cell("375.75")],
            ],
        }
        model = {"pages": [{"page": 1, "method": "digital", "blocks": [block]}]}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "t.xlsx"
            count = office_export.export_xlsx(model, str(out), "Arial")
            self.assertEqual(count, 1)
            wb = openpyxl.load_workbook(out, data_only=False)
            ws = wb.active
            self.assertEqual(ws["B4"].value, "=SUM(B2:B3)")
            self.assertEqual(ws["B7"].value, "=SUM(B5:B6)")
            self.assertEqual(ws["B8"].value, "=SUM(B4,B7)")
            wb.close()

    def test_mismatched_total_keeps_literal_and_marks_mismatch(self):
        def cell(t):
            return {"text": t, "lines": [t], "review": False}

        block = {
            "type": "table",
            "index": 1,
            "columns": 2,
            "rtl": False,
            "header_rows": 1,
            "merges": [],
            "rows": [
                [cell("Item"), cell("Amount")],
                [cell("A"), cell("100")],
                [cell("B"), cell("200")],
                [cell("Total"), cell("999")],
            ],
        }
        model = {"pages": [{"page": 1, "method": "digital", "blocks": [block]}]}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "bad.xlsx"
            office_export.export_xlsx(model, str(out), "Arial")
            wb = openpyxl.load_workbook(out, data_only=False)
            ws = wb.active
            self.assertEqual(ws["B4"].value, 999)
            self.assertIsNotNone(ws["B4"].comment)
            wb.close()


class GlossaryTests(unittest.TestCase):
    def test_live_glossary_write_add_and_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig_local = os.environ.get("LOCALAPPDATA")
            os.environ["LOCALAPPDATA"] = tmp
            try:
                lexicon.reload_glossary()
                n1 = lexicon.write_user_glossary("الاختباري\nشركة المدار\n")
                self.assertGreaterEqual(n1, 2)
                self.assertIn("الاختباري", lexicon.glossary())
                n2 = lexicon.add_glossary_term("مؤسسة النور")
                self.assertGreater(n2, n1)
                self.assertIn("النور", lexicon.glossary())
                self.assertGreaterEqual(lexicon.zipf("المدار"), 4.0)
            finally:
                if orig_local is None:
                    os.environ.pop("LOCALAPPDATA", None)
                else:
                    os.environ["LOCALAPPDATA"] = orig_local
                lexicon.reload_glossary()


class DiffAndReviewTests(unittest.TestCase):
    def test_pdf_diff_detects_changes_and_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp) / "a.pdf"
            b = Path(tmp) / "b.pdf"
            _make_pdf(a, ["Page one identical", "Page two original value 100"])
            _make_pdf(b, ["Page one identical", "Page two updated value 250", "Page three new"])
            res = diff_pdf.compare_paths(a, b)
            self.assertEqual(res["pages_a"], 2)
            self.assertEqual(res["pages_b"], 3)
            self.assertEqual(res["pages"][0]["status"], "same")
            self.assertEqual(res["pages"][1]["status"], "changed")
            self.assertEqual(res["pages"][2]["status"], "added")
            prev = diff_pdf.preview_page(a, b, 2, width=320)
            self.assertTrue(prev["img_diff"].startswith("data:image/jpeg;base64,"))

    def test_review_api_load_crop_and_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "src.pdf"
            _make_pdf(pdf, ["Hello Tender 2026"])
            model = {
                "version": engine.VERSION,
                "source": str(pdf),
                "body": {"font": "Arial", "size": 12},
                "pages": [{
                    "page": 1, "method": "digital", "width": 595, "height": 842,
                    "blocks": [{"type": "paragraph", "text": "Helo Tender 2026", "rtl": False,
                                "review": True, "bbox": [60, 80, 300, 120],
                                "style": {"font": "Arial", "size": 12, "bold": False}}],
                    "reviews": [{"page": 1, "text": "Helo Tender 2026", "issues": ["uncertain_line"]}],
                }],
            }
            mpath = Path(tmp) / "src.doc.json"
            mpath.write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
            loaded = review_api.load(mpath)
            self.assertEqual(loaded["flagged"], 1)
            crop = review_api.crop(loaded["rid"], 0)
            self.assertTrue(crop["image"].startswith("data:image/jpeg;base64,"))
            saved = review_api.save(loaded["rid"], {"0": "Hello Tender 2026"})
            self.assertEqual(saved["review_items"], 0)
            self.assertTrue(Path(saved["docx"]).is_file())


class WorkspaceAndCleanupTests(unittest.TestCase):
    def test_workspace_annotations_and_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "ws.pdf"
            _make_pdf(pdf, ["Line one", "Line two"])
            ws = viewer.Workspace()
            try:
                ws.open([pdf])
                self.assertEqual(len(ws.pages), 2)
                uid = ws.pages[0]["uid"]
                ws.annotate(uid, {"kind": "note", "point": [0.2, 0.2], "text": "Check this"})
                annots = ws.annotations()
                self.assertEqual(len(annots), 1)
                self.assertEqual(annots[0]["text"], "Check this")
                ws.step(back=True)
                self.assertEqual(len(ws.annotations()), 0)
            finally:
                ws.close_all()

    def test_normalize_uneven_bg_preserves_clean_and_cleans_shadow(self):
        clean = np.full((120, 120), 250, np.uint8)
        clean[50:60, 40:80] = 20
        self.assertIs(scan_page.normalize_uneven_bg(clean), clean)
        y = np.linspace(120, 240, 120, dtype=np.float32)[:, None]
        shaded = np.broadcast_to(y, (120, 120)).astype(np.uint8).copy()
        shaded[50:60, 40:80] = 30
        out = scan_page.normalize_uneven_bg(shaded)
        self.assertGreater(float(np.median(out)), 230.0)

    def test_cleanup_work_dir_removes_stale_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig = os.environ.get("MHMD_WORK")
            os.environ["MHMD_WORK"] = tmp
            try:
                old_dir = Path(tmp) / "uploads" / "old1"
                new_dir = Path(tmp) / "uploads" / "new1"
                old_dir.mkdir(parents=True)
                new_dir.mkdir(parents=True)
                old_ts = time.time() - 10 * 86400
                os.utime(old_dir, (old_ts, old_ts))
                removed = engine.cleanup_work_dir(max_age_days=7)
                self.assertGreaterEqual(removed, 1)
                self.assertFalse(old_dir.exists())
                self.assertTrue(new_dir.exists())
            finally:
                if orig is None:
                    os.environ.pop("MHMD_WORK", None)
                else:
                    os.environ["MHMD_WORK"] = orig


class AppHandlerTests(unittest.TestCase):
    def test_http_routes_without_socket(self):
        import io

        class FakeHandler(mhmd_app.Handler):
            def __init__(self, method, path, body=b""):
                self.path = path
                self.command = method
                self.headers = {
                    "Host": "127.0.0.1:8080",
                    "X-MHMD-Token": mhmd_app.TOKEN,
                    "Content-Length": str(len(body)),
                }
                self.rfile = io.BytesIO(body)
                self.wfile = io.BytesIO()
                self._status = None

            def send_response(self, code, message=None):
                self._status = code

            def send_header(self, keyword, value):
                pass

            def end_headers(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            orig_local = os.environ.get("LOCALAPPDATA")
            os.environ["LOCALAPPDATA"] = tmp
            try:
                lexicon.reload_glossary()
                h_state = FakeHandler("GET", "/api/state")
                h_state.do_GET()
                self.assertEqual(h_state._status, 200)
                state = json.loads(h_state.wfile.getvalue().decode("utf-8"))
                self.assertEqual(state["version"], engine.VERSION)
                self.assertIn("ws_task", state)

                h_gloss = FakeHandler("GET", "/api/glossary")
                h_gloss.do_GET()
                self.assertEqual(h_gloss._status, 200)
                gloss = json.loads(h_gloss.wfile.getvalue().decode("utf-8"))
                self.assertIn("text", gloss)
                self.assertIn("count", gloss)

                h_post = FakeHandler("POST", "/api/glossary", json.dumps({"add": "شركة الخليج"}).encode("utf-8"))
                h_post.do_POST()
                self.assertEqual(h_post._status, 200)
                self.assertIn("الخليج", lexicon.glossary())
            finally:
                if orig_local is None:
                    os.environ.pop("LOCALAPPDATA", None)
                else:
                    os.environ["LOCALAPPDATA"] = orig_local
                lexicon.reload_glossary()


if __name__ == "__main__":
    unittest.main()
