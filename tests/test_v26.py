# -*- coding: utf-8 -*-
"""اختبارات 2.6: البيانات الحساسة، صور الجوال، ختم الوارد والصادر، التحويل الجماعي، الخصوصية، المراقبة."""
import csv
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as mhmd_app  # noqa: E402
import docphoto  # noqa: E402
import sensitive  # noqa: E402
import viewer  # noqa: E402

# آيبان كويتي صحيح (mod 97) وبطاقة تجتاز فحص Luhn
IBAN = "KW81CBKU0000000000001234560101"
CARD = "4111 1111 1111 1111"


class TempHome(unittest.TestCase):
    """كل اختبار ببيانات مستخدم ومجلد عمل مؤقتين (لا يلمس إعدادات الجهاز)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = {k: os.environ.get(k) for k in ("LOCALAPPDATA", "MHMD_WORK")}
        os.environ["LOCALAPPDATA"] = self.tmp.name
        os.environ["MHMD_WORK"] = str(Path(self.tmp.name) / "work")

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()


class SensitiveTests(unittest.TestCase):
    def test_patterns(self):
        kinds = lambda t: [h[0] for h in sensitive.find(t)]
        self.assertEqual(kinds("الرقم المدني 300010112345"), ["civil"])
        self.assertEqual(kinds("الرقم المدني ٣٠٠٠١٠١١٢٣٤٥"), ["civil"])      # أرقام عربية
        self.assertEqual(kinds("هاتف: 9999 1234"), ["phone"])
        self.assertEqual(kinds("Tel +965 55512345"), ["phone"])
        self.assertEqual(kinds("Phone:55512345"), ["phone"])
        self.assertEqual(kinds("(2L)AB:ABCDE2+41234567"), [])                    # رمز مرجعي
        self.assertEqual(kinds(f"IBAN {IBAN}"), ["iban"])
        self.assertEqual(kinds("mail a.b@example.com"), ["email"])
        self.assertEqual(kinds(f"card {CARD}"), ["card"])
        self.assertEqual(kinds("card 1234 5678 9012 3456"), [])                  # لا يجتاز Luhn
        self.assertEqual(kinds("KW00ABCD1234567890123456789012"), [])            # آيبان غير صحيح
        self.assertEqual(kinds("رقم الطلب 2026/14 بتاريخ 2026"), [])
        self.assertEqual(kinds("300013212345"), [])                              # شهر 13: ليس رقماً مدنياً

    def test_mask_hides_middle(self):
        self.assertEqual(sensitive.mask("300010112345"), "300••••••345")

    def test_workspace_find_and_redact(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "s.pdf"
            doc = fitz.open()
            p = doc.new_page(width=595, height=842)
            p.insert_text((72, 100), "Civil ID 300010112345", fontsize=12)
            p.insert_text((72, 130), "Phone 9999 1234", fontsize=12)
            p.insert_text((72, 160), f"IBAN {IBAN}", fontsize=12)
            p.insert_text((72, 190), "Invoice total 1500", fontsize=12)
            doc.new_page(width=595, height=842)                                  # صفحة بلا نص (كأنها سكانر)
            doc.save(pdf)
            doc.close()
            ws = viewer.Workspace()
            try:
                ws.open([pdf])
                found = ws.find_sensitive()
                self.assertEqual(found["counts"], {"civil": 1, "phone": 1, "iban": 1})
                self.assertEqual(found["scan_pages"], 1)
                r = found["items"][0]["rect"]
                self.assertTrue(0 < r[0] < r[2] < 1 and 0 < r[1] < r[3] < 0.3)
                phone = next(i["id"] for i in found["items"] if i["kind"] == "phone")
                res = ws.redact_sensitive(ids=[phone])                           # المختارة فقط
                self.assertEqual(res["count"], 1)
                left = ws.find_sensitive()["counts"]
                self.assertEqual(left, {"civil": 1, "iban": 1})
                text = ws.sources[ws.pages[0]["sid"]]["doc"][0].get_text()
                self.assertNotIn("9999", text)
                self.assertIn("300010112345", text)
                self.assertIn("Invoice total 1500", text)
                ws.step(back=True)                                              # التراجع يرجّعها
                self.assertEqual(ws.find_sensitive()["counts"].get("phone"), 1)
            finally:
                ws.close_all()


def _phone_photo(h=1200, w=1600):
    """صورة اصطناعية: ورقة بيضاء مائلة بمنظور على طاولة داكنة، مع ظل متدرج."""
    img = np.full((h, w, 3), (60, 70, 80), np.uint8)
    quad = np.array([[520, 90], [1120, 140], [1180, 1140], [450, 1100]], np.int32)
    cv2.fillConvexPoly(img, quad, (235, 238, 240))
    for k in range(12):
        y = 230 + k * 70
        cv2.line(img, (580, y), (1060, y + 10), (40, 40, 40), 6)
    shade = np.linspace(0.65, 1.0, w, dtype=np.float32)[None, :, None]
    return (img.astype(np.float32) * shade).astype(np.uint8), quad


class PhotoTests(TempHome):
    def test_find_and_warp_page(self):
        img, quad = _phone_photo()
        found = docphoto.find_page(img)
        self.assertIsNotNone(found)
        self.assertLess(np.max(np.abs(found - docphoto._order(quad))), 25)
        out, cropped = docphoto.process(img)
        self.assertTrue(cropped)
        h, w = out.shape[:2]
        self.assertGreater(h / w, 1.05)                                          # ورقة طولية بعد الفرد
        # الظل اختفى: خلفية الورقة فاتحة على الطرفين
        gray = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)
        self.assertGreater(float(np.percentile(gray[:, : w // 6], 60)), 225)
        self.assertGreater(float(np.percentile(gray[:, -w // 6:], 60)), 225)
        self.assertLess(float(gray.min()), 90)                                   # الحبر باقٍ

    def test_full_page_scan_is_not_cropped(self):
        img = np.full((1100, 800, 3), 245, np.uint8)
        cv2.putText(img, "TEXT", (100, 300), cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 0, 0), 6)
        self.assertIsNone(docphoto.find_page(img))

    def test_page_size_snaps_to_a4(self):
        w, h = docphoto.page_size(1000, 1420)
        self.assertAlmostEqual(h / w, 297 / 210, places=3)
        w, h = docphoto.page_size(1420, 1000)
        self.assertGreater(w, h)

    def test_workspace_clean_photo_replaces_page_and_undo(self):
        img, _ = _phone_photo()
        path = Path(self.tmp.name) / "photo.jpg"
        cv2.imwrite(str(path), img)
        ws = viewer.Workspace()
        try:
            ws.open([path])
            old = ws.pages[0]["uid"]
            r = ws.clean_photo([old])
            self.assertEqual((r["count"], r["cropped"]), (1, 1))
            self.assertNotEqual(ws.pages[0]["uid"], old)
            page = ws.sources[ws.pages[0]["sid"]]["doc"][0]
            self.assertAlmostEqual(page.rect.width, 595.28, places=1)
            self.assertTrue(ws.dirty)
            ws.step(back=True)
            self.assertEqual(ws.pages[0]["uid"], old)
        finally:
            ws.close_all()


class GridTests(unittest.TestCase):
    def test_table_with_overhanging_rule_is_still_found(self):
        """جدول مصوّر: خط علوي يمتد خارج الجدول (ترويسة أو عمود بخط اليد) فتغطي أعمدته 88% من الإطار.
        قبل 2.6 كان يُرفض (الشرط 90%) فيطلع الجدول نصاً مشوشاً."""
        import table_ocr
        g = np.full((1400, 1100), 255, np.uint8)
        xs = [100, 300, 500, 700, 900]
        ys = [200, 400, 600, 800, 1000, 1200]
        for y in ys:
            cv2.line(g, (xs[0], y), (xs[-1], y), 0, 4)
        for x in xs:
            cv2.line(g, (x, ys[0]), (x, ys[-1]), 0, 4)
        cv2.line(g, (xs[0], 150), (1010, 150), 0, 4)            # خط الترويسة يتجاوز الجدول يميناً
        cv2.line(g, (xs[0], 150), (xs[0], ys[0]), 0, 4)          # متصل بالجدول
        cv2.line(g, (1010, 150), (1010, 230), 0, 4)
        grids, _ = table_ocr.find_grids(g)
        self.assertEqual(len(grids), 1)
        self.assertEqual(len(grids[0][0]), 5)


class FakeHandler(mhmd_app.Handler):
    def __init__(self, method, path, body=None):
        raw = json.dumps(body or {}).encode("utf-8") if body is not None else b""
        self.path, self.command = path, method
        self.headers = {"Host": "127.0.0.1:8080", "X-MHMD-Token": mhmd_app.TOKEN, "Content-Length": str(len(raw))}
        self.rfile, self.wfile, self._status = io.BytesIO(raw), io.BytesIO(), None

    def send_response(self, code, message=None):
        self._status = code

    def send_header(self, *a):
        pass

    def end_headers(self):
        pass

    def result(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def call(path, body=None):
    h = FakeHandler("POST", path, body if body is not None else {})
    h.do_POST()
    return h._status, h.result()


class AppV26Tests(TempHome):
    def setUp(self):
        super().setUp()
        mhmd_app.DOCS.clear()
        mhmd_app.DOC_ORDER.clear()

    def tearDown(self):
        for w in mhmd_app.DOCS.values():
            w.close_all()
        mhmd_app.DOCS.clear()
        mhmd_app.DOC_ORDER.clear()
        with mhmd_app.LOCK:
            mhmd_app.JOBS.clear()
            mhmd_app.ORDER.clear()
        while not mhmd_app.WORK.empty():
            mhmd_app.WORK.get_nowait()
        super().tearDown()

    def test_classic_ui_migrates_to_studio(self):
        (Path(self.tmp.name) / "MHMD").mkdir(exist_ok=True)
        (Path(self.tmp.name) / "MHMD" / "settings.json").write_text(json.dumps({"ui": "classic", "classic": True}))
        self.assertEqual(mhmd_app.current_ui(), "studio")
        self.assertNotIn("classic", mhmd_app.settings())
        self.assertEqual(mhmd_app.save_settings({"ui": "classic"})["ui"], "studio")
        self.assertEqual(mhmd_app.save_settings({"ui": "modern"})["ui"], "modern")


    def test_register_stamp_numbers_and_log(self):
        pdf = Path(self.tmp.name) / "letter.pdf"
        doc = fitz.open()
        doc.new_page(width=595, height=842).insert_text((72, 300), "Letter body", fontsize=12)
        doc.save(pdf)
        doc.close()
        status, r = call("/api/ws/open_paths", {"paths": [str(pdf)]})
        self.assertEqual(status, 200, r)
        status, info = call("/api/ws/register_info")
        self.assertEqual(info["next"], {"in": 1, "out": 1})
        status, r = call("/api/ws/register_stamp", {"kind": "in", "org": "إدارة المشتريات", "subject": "عرض سعر"})
        self.assertEqual(status, 200, r)
        year = info["year"]
        self.assertEqual(r["result"]["number"], f"{year}/1")
        status, r = call("/api/ws/register_stamp", {"kind": "in", "org": "إدارة المشتريات"})
        self.assertEqual(r["result"]["number"], f"{year}/2")
        status, info = call("/api/ws/register_info")
        self.assertEqual(info["next"], {"in": 3, "out": 1})
        self.assertEqual(info["org"], "إدارة المشتريات")
        with open(mhmd_app.register_file(), encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[0][:3], ["التاريخ", "النوع", "الرقم"])
        self.assertEqual([r_[2] for r_ in rows[1:]], [f"{year}/1", f"{year}/2"])
        self.assertEqual(rows[1][5], "عرض سعر")
        page = mhmd_app.WS.sources[mhmd_app.WS.pages[0]["sid"]]["doc"][0]
        self.assertTrue(page.get_drawings())                                     # إطار الختم مرسوم

    def test_pick_folder_queues_every_pdf(self):
        folder = Path(self.tmp.name) / "batch"
        (folder / "old_MHMD").mkdir(parents=True)
        for name in ("a.pdf", "b.pdf", "old_MHMD/skip.pdf"):
            d = fitz.open()
            d.new_page()
            d.save(folder / name)
            d.close()
        (folder / "notes.txt").write_text("x")
        status, r = call("/api/pick_folder", {"folder": str(folder), "recursive": True})
        self.assertEqual(status, 200, r)
        self.assertEqual(sorted(j["name"] for j in r["jobs"]), ["a.pdf", "b.pdf"])

    def test_watch_folder_converts_only_new_stable_files(self):
        folder = Path(self.tmp.name) / "inbox"
        folder.mkdir()
        d = fitz.open()
        d.new_page()
        d.save(folder / "existing.pdf")
        mhmd_app.save_settings({"watchDir": str(folder), "watchOn": True})
        mhmd_app.WATCH.update(dir=None, seen=set(), sizes={})
        self.assertEqual(mhmd_app.watch_tick(), [])                              # أول مرة: الموجود قديم
        d.save(folder / "new.pdf")
        d.close()
        self.assertEqual(mhmd_app.watch_tick(), [])                              # ينتظر ثبات الحجم
        started = mhmd_app.watch_tick()
        self.assertEqual([j["name"] for j in started], ["new.pdf"])
        self.assertEqual(mhmd_app.watch_tick(), [])
        mhmd_app.save_settings({"watchOn": False})
        self.assertEqual(mhmd_app.watch_tick(), [])


if __name__ == "__main__":
    unittest.main()
