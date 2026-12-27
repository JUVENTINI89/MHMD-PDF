# -*- coding: utf-8 -*-
"""MHMD — مقارنة ملفين PDF (النص + الفرق البصري صفحة بصفحة)."""

import base64
import difflib
from pathlib import Path

import cv2
import numpy as np
import pymupdf as fitz


def _page_lines(mu_page, pd_page=None):
    """أسطر النص المنطقية في الصفحة (من pdfium إن أمكن، وإلا PyMuPDF)."""
    if pd_page is not None:
        try:
            import native_extract
            lines, damaged = native_extract.quick_lines(pd_page)
            if lines is not None and damaged <= 0.15:
                return [l["text"].strip() for l in lines if (l.get("text") or "").strip()]
        except Exception:
            pass
    text = mu_page.get_text("text") or ""
    return [line.strip() for line in text.splitlines() if line.strip()]


def _render_gray(page, width=420):
    zoom = width / max(1.0, page.rect.width)
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, alpha=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
    del pix
    return arr


def _visual_diff_pct(ga, gb):
    if ga.shape != gb.shape:
        gb = cv2.resize(gb, (ga.shape[1], ga.shape[0]), interpolation=cv2.INTER_AREA)
    diff = cv2.absdiff(ga, gb) > 28
    return round(float(diff.mean() * 100.0), 2)


def compare_paths(path_a, path_b, name_a=None, name_b=None, max_pages=150):
    """يقارن ملفين PDF ويعيد ملخصاً وتفاصيل الصفحات المختلفة."""
    import pypdfium2 as pdfium
    pa, pb = Path(path_a), Path(path_b)
    name_a = name_a or pa.name
    name_b = name_b or pb.name
    with fitz.open(pa) as da, fitz.open(pb) as db:
        if da.needs_pass or db.needs_pass:
            raise ValueError("أحد الملفين محمي بكلمة مرور. افتحه واحفظه بدون حماية أولاً.")
        pd_a = pdfium.PdfDocument(str(pa))
        pd_b = pdfium.PdfDocument(str(pb))
        try:
            ca, cb = len(da), len(db)
            common = min(ca, cb, max_pages)
            pages = []
            changed_count = 0
            for i in range(common):
                la = _page_lines(da[i], pd_a[i])
                lb = _page_lines(db[i], pd_b[i])
                ops = []
                for tag, a0, a1, b0, b1 in difflib.SequenceMatcher(None, la, lb, autojunk=False).get_opcodes():
                    if tag == "equal":
                        continue
                    if tag in ("replace", "delete") and a1 > a0:
                        ops.append({"kind": "del", "lines": la[a0:a1]})
                    if tag in ("replace", "insert") and b1 > b0:
                        ops.append({"kind": "add", "lines": lb[b0:b1]})
                vis_pct = _visual_diff_pct(_render_gray(da[i]), _render_gray(db[i]))
                changed = bool(ops) or vis_pct >= 0.35
                if changed:
                    changed_count += 1
                pages.append({
                    "page": i + 1,
                    "status": "changed" if changed else "same",
                    "visual_pct": vis_pct,
                    "text_ops": ops,
                })
            for i in range(common, min(ca, max_pages)):
                pages.append({"page": i + 1, "status": "removed", "visual_pct": 100.0,
                              "text_ops": [{"kind": "del", "lines": _page_lines(da[i], pd_a[i])[:20]}]})
                changed_count += 1
            for i in range(common, min(cb, max_pages)):
                pages.append({"page": i + 1, "status": "added", "visual_pct": 100.0,
                              "text_ops": [{"kind": "add", "lines": _page_lines(db[i], pd_b[i])[:20]}]})
                changed_count += 1
            return {
                "name_a": name_a, "name_b": name_b,
                "pages_a": ca, "pages_b": cb,
                "changed": changed_count,
                "truncated": max(ca, cb) > max_pages,
                "pages": pages,
            }
        finally:
            pd_a.close()
            pd_b.close()


def preview_page(path_a, path_b, page_no, width=620):
    """يعيد صور JPEG مشفرة base64 للصفحة من الملفين + صورة الفروقات المظللة بالأحمر."""
    idx = int(page_no) - 1
    with fitz.open(path_a) as da, fitz.open(path_b) as db:
        def render_rgb(doc):
            if idx < 0 or idx >= len(doc):
                return None
            p = doc[idx]
            zoom = width / max(1.0, p.rect.width)
            pix = p.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csRGB, alpha=False)
            arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3).copy()
            del pix
            return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)

        ia, ib = render_rgb(da), render_rgb(db)
        if ia is None and ib is None:
            raise ValueError("الصفحة غير موجودة")
        if ia is None:
            ia = np.full_like(ib, 245)
        if ib is None:
            ib = np.full_like(ia, 245)
        if ia.shape != ib.shape:
            ib_cmp = cv2.resize(ib, (ia.shape[1], ia.shape[0]), interpolation=cv2.INTER_AREA)
        else:
            ib_cmp = ib
        ga = cv2.cvtColor(ia, cv2.COLOR_BGR2GRAY)
        gb = cv2.cvtColor(ib_cmp, cv2.COLOR_BGR2GRAY)
        mask = cv2.absdiff(ga, gb) > 28
        mask = cv2.dilate(mask.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        overlay = ib_cmp.copy()
        overlay[mask] = (overlay[mask] * 0.45 + np.array([30, 30, 220]) * 0.55).astype(np.uint8)

        def b64(img):
            ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
            return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode() if ok else ""

        return {"img_a": b64(ia), "img_b": b64(ib), "img_diff": b64(overlay)}
