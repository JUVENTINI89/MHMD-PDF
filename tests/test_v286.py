# -*- coding: utf-8 -*-
"""2.8.6: تحديد فوري للسكانر، نسخة وحدة بتبويبات، النسب بالسكانر، التواريخ المقطوعة، النسخة العامة."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def percent_image(size=60):
    """«%15» مرسومة: علامة على اليسار ورقم على يمينها."""
    import cv2
    import numpy as np
    g = np.full((110, 330), 255, np.uint8)
    cv2.ellipse(g, (30, 40), (10, 13), 0, 0, 360, 0, 5)
    cv2.line(g, (62, 26), (34, 84), 0, 5)
    cv2.ellipse(g, (66, 70), (10, 13), 0, 0, 360, 0, 5)
    return g


class SplitDates(unittest.TestCase):
    def test_split_dates_joined_in_reading_order(self):
        import bidi_text as bt
        for bad, good in (("بتاريخ 02/2026/ 28 المتضمن", "بتاريخ 28/02/2026 المتضمن"), ("(2026/ 2025)", "(2025/2026)"),
                          ("رقم 12/4/ 2026", "رقم 2026/12/4"), ("رقم 4/ 12/ 2026", "رقم 2026/12/4")):
            self.assertEqual(bt.tidy_native(bad), good)
        for same in ("بتاريخ 28/02/2026", "رقم 13/32/1234", "5/ 6 أمتار", "2025/2026"):
            self.assertEqual(bt.tidy_native(same), same)


class Percent(unittest.TestCase):
    def test_sign_found_by_shape(self):
        import scan_extract as se
        g = percent_image()
        self.assertIsNotNone(se.percent_parts(g, (15, 20, 90, 92)))

    def test_plain_digits_are_not_a_percent_sign(self):
        import cv2
        import numpy as np
        import scan_extract as se
        g = np.full((110, 330), 255, np.uint8)
        cv2.putText(g, "9615", (10, 85), cv2.FONT_HERSHEY_SIMPLEX, 2.4, 0, 5)
        self.assertIsNone(se.percent_parts(g, (5, 20, 240, 95)))

    def test_six_is_not_zero(self):
        import numpy as np
        import pymupdf as fitz
        import scan_extract as se
        for font in ("helv", "tiro"):
            for text, other in (("6", "0"), ("0", "6"), ("9", "6"), ("8", "0"), ("6.5", "0.5"), ("15", "10")):
                doc = fitz.open()
                page = doc.new_page(width=80, height=40)
                page.insert_text((8, 28), text, fontsize=16, fontname=font)
                pix = page.get_pixmap(dpi=300, colorspace=fitz.csGRAY)
                g = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
                box = (20, 55, pix.width - 10, 130)
                self.assertTrue(se.digits_fit(g, box, text), (font, text))
                self.assertFalse(se.digits_fit(g, box, other), (font, text, other))


class Columns(unittest.TestCase):
    def test_letter_strokes_do_not_make_a_column(self):
        import numpy as np
        import table_ocr
        ink = np.zeros((300, 600), np.uint8)
        xs, ys = [10, 200, 330, 400, 590], [10, 110, 210, 290]
        for x in (10, 200, 400, 590):
            ink[10:290, x - 1:x + 2] = 255
        for y in ys[:-1]:
            ink[y + 30:y + 72, 329:332] = 255            # حرف «ل» بنص الصف
        self.assertEqual(table_ocr.drop_text_columns(ink, xs, ys), [10, 200, 400, 590])
        ink[10:290, 329:332] = 255
        self.assertEqual(table_ocr.drop_text_columns(ink, xs, ys), xs)


class InstantLayer(unittest.TestCase):
    def test_quick_boxes_find_words_without_reading(self):
        import cv2
        import numpy as np
        import scan_page
        g = np.full((1200, 850), 255, np.uint8)
        for y in (200, 300):
            for x in (100, 300, 520):
                cv2.putText(g, "word", (x, y), cv2.FONT_HERSHEY_SIMPLEX, 1.0, 0, 2)
        lines = scan_page.quick_boxes(g)
        self.assertEqual([len(l["words"]) for l in lines], [3, 3])
        self.assertGreater(lines[0]["words"][0][0], lines[0]["words"][2][0])      # من اليمين

    def test_ocr_requests_do_not_hold_the_program_lock(self):
        import app
        text = (ROOT / "app.py").read_text(encoding="utf-8")
        i = text.index('url.path == "/api/ws/read_area"')
        self.assertLess(i, text.index('if url.path.startswith("/api/ws/"):', i))
        self.assertTrue(app.DEFAULT_SETTINGS["autoCopy"])


class OneWindow(unittest.TestCase):
    def setUp(self):
        import desktop
        self.d = desktop
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(desktop, "INSTANCE", Path(self.tmp.name) / "instance.json")
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_slow_window_still_gets_the_file(self):
        got, calls = [], []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(1)
                if len(calls) == 1:                      # مشغول أول مرة
                    self.send_error(503)
                    return
                got.append(body["paths"])
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.d.INSTANCE.write_text(json.dumps({"pid": os.getpid(), "port": srv.server_port, "token": "t"}))
        self.assertTrue(self.d.forward(["a.pdf"]))
        self.assertEqual(len(got), 1)
        srv.shutdown()
        srv.server_close()

    def test_dead_window_is_replaced(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        self.d.INSTANCE.write_text(json.dumps({"pid": p.pid, "port": 1, "token": "t"}))
        self.assertFalse(self.d.forward([]))
        self.assertTrue(self.d.claim_instance())
        self.assertEqual(self.d.read_instance()["pid"], os.getpid())

    def test_second_starter_loses_the_claim(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            self.d.INSTANCE.write_text(json.dumps({"pid": p.pid}))
            self.assertFalse(self.d.claim_instance())
        finally:
            p.kill()
            p.wait()




if __name__ == "__main__":
    unittest.main()
