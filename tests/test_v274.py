"""2.7.4: libtesseract المقيم بالذاكرة (ctypes) مطابق حرفياً لـ subprocess مع بديل تلقائي."""
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="mhmd_t274_"))
os.environ.setdefault("MHMD_WORK", str(TMP / "work"))
os.environ.setdefault("LOCALAPPDATA", str(TMP / "local"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import pymupdf as fitz  # noqa: E402
import engine  # noqa: E402
import scan_extract  # noqa: E402
import table_ocr  # noqa: E402
import tess_api  # noqa: E402

import selftest_page  # noqa: E402
SCAN = Path(selftest_page.make(TMP / "scan.pdf"))


class PersistentTesseract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exe = engine.find_tesseract()
        if cls.exe:
            engine.prepare_tessdata()
        with fitz.open(str(SCAN)) as doc:
            pix = doc[0].get_pixmap(dpi=300, colorspace=fitz.csGRAY)
            cls.gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()

    @classmethod
    def tearDownClass(cls):
        tess_api.close_all()

    def test_version_matching_rules(self):
        self.assertTrue(tess_api._versions_match("tesseract v5.4.0.20240606", "v5.4.0.20240606"))
        self.assertTrue(tess_api._versions_match("tesseract 5.3.4", "5.3.4"))
        self.assertFalse(tess_api._versions_match("tesseract v5.4.0.20240606", "v5.3.0"))
        self.assertFalse(tess_api._versions_match("", "5.4.0"))

    def test_dll_same_folder_and_version_as_exe(self):
        if not self.exe:
            self.skipTest("Tesseract not installed")
        info = tess_api.dll_info(self.exe)
        if info is None:
            self.skipTest("libtesseract DLL not alongside tesseract.exe on this machine")
        self.assertEqual(Path(info["dll"]).resolve().parent, Path(info["exe"]).resolve().parent)
        self.assertTrue(info["version"])

    def test_scan_words_and_table_observation_exact_parity(self):
        if not self.exe or not tess_api.is_available(self.exe):
            self.skipTest("libtesseract DLL unavailable")
        crop = self.gray[400:700, 300:1400].copy()

        # 1) scan_extract.tess_words: DLL vs subprocess
        with mock.patch.dict(os.environ, {"MHMD_TESS_SUBPROCESS": "0"}):
            w_dll = scan_extract.tess_words(crop, TMP / "c_w_dll", "ara", 6)
        with mock.patch.dict(os.environ, {"MHMD_TESS_SUBPROCESS": "1"}):
            w_sub = scan_extract.tess_words(crop, TMP / "c_w_sub", "ara", 6)
        self.assertEqual(w_dll, w_sub)

        # 2) table_ocr.ocr_observation: DLL vs subprocess
        with mock.patch.dict(os.environ, {"MHMD_TESS_SUBPROCESS": "0"}):
            o_dll = table_ocr.ocr_observation(crop, TMP / "c_o_dll", 6, "ara+eng")
        with mock.patch.dict(os.environ, {"MHMD_TESS_SUBPROCESS": "1"}):
            o_sub = table_ocr.ocr_observation(crop, TMP / "c_o_sub", 6, "ara+eng")
        self.assertEqual(o_dll, o_sub)

    def test_full_convert_parity_and_handle_reuse(self):
        if not self.exe or not tess_api.is_available(self.exe):
            self.skipTest("libtesseract DLL unavailable")
        before = tess_api.stats()
        with mock.patch.dict(os.environ, {"MHMD_TESS_SUBPROCESS": "0", "MHMD_WORK": str(TMP / "w_dll")}):
            r_dll = engine.convert(str(SCAN), str(TMP / "out_dll"), markdown_only=True)
        after = tess_api.stats()
        self.assertGreater(after["calls"], before["calls"])
        self.assertGreater(after["hits"], before["hits"])

        with mock.patch.dict(os.environ, {"MHMD_TESS_SUBPROCESS": "1", "MHMD_WORK": str(TMP / "w_sub")}):
            r_sub = engine.convert(str(SCAN), str(TMP / "out_sub"), markdown_only=True)

        md_dll = Path(r_dll["md"]).read_text(encoding="utf-8-sig")
        md_sub = Path(r_sub["md"]).read_text(encoding="utf-8-sig")
        self.assertEqual(md_dll, md_sub)

    def test_automatic_subprocess_fallback_when_dll_missing(self):
        if not self.exe:
            self.skipTest("Tesseract not installed")
        crop = self.gray[400:700, 300:1400].copy()
        with mock.patch.object(tess_api, "_get_runtime", return_value=None):
            obs = table_ocr.ocr_observation(crop, TMP / "c_fb", 6, "ara+eng")
            words = scan_extract.tess_words(crop, TMP / "c_fb_w", "ara", 6)
        self.assertIsInstance(obs["text"], str)
        self.assertIsInstance(words, list)

    def test_concurrent_pool_calls_consistent(self):
        if not self.exe or not tess_api.is_available(self.exe):
            self.skipTest("libtesseract DLL unavailable")
        crop = cv2.copyMakeBorder(self.gray[400:700, 300:1400], 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
        expected = tess_api.recognize(crop, scan_extract.TESSDATA, lang="ara+eng", psm=6, want_text=True, exe_path=self.exe)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(
                lambda _: tess_api.recognize(crop, scan_extract.TESSDATA, lang="ara+eng", psm=6, want_text=True, exe_path=self.exe),
                range(8),
            ))
        for r in results:
            self.assertEqual(r, expected)

    def test_close_all_releases_idle_handles(self):
        if not self.exe or not tess_api.is_available(self.exe):
            self.skipTest("libtesseract DLL unavailable")
        crop = self.gray[400:550, 300:900].copy()
        tess_api.recognize(crop, scan_extract.TESSDATA, lang="ara", psm=6, dpi=300, exe_path=self.exe)
        self.assertGreaterEqual(tess_api.stats()["idle_handles"], 1)
        tess_api.close_all()
        self.assertEqual(tess_api.stats()["idle_handles"], 0)


if __name__ == "__main__":
    unittest.main()
