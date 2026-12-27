# -*- coding: utf-8 -*-
"""MHMD — المحرك: PDF → Word + Excel (+ نص Markdown).

لكل صفحة يختار الطريقة تلقائياً:
  - صفحة رقمية (فيها نص حقيقي): قراءة مباشرة مطابقة للأصل، بدون OCR.
  - صفحة ممسوحة: OCR عربي بـTesseract مع تحقق مزدوج للأرقام.

    python engine.py input.pdf                 # الناتج بجانب الملف في مجلد input_MHMD
    python engine.py input.pdf --pages 2-5 --out D:\\results
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import statistics
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

VERSION = "2.9.0"
PDF_LOCK = threading.RLock()
try:                                      # رسائل MuPDF الداخلية لا تهم المستخدم
    import pymupdf as _fitz
    _fitz.TOOLS.mupdf_display_errors(False)
except Exception:
    pass      # PyMuPDF وpdfium لا يُستخدمان من خيطين في وقت واحد
WORD_SIZES = [8, 9, 10, 10.5, 11, 12, 13, 14, 16, 18, 20, 22, 24, 26, 28, 36]


class Cancelled(Exception):
    pass


def parse_pages(spec, count):
    """'2-5,8' → [2,3,4,5,8]. فارغ = كل الصفحات."""
    if not spec or not str(spec).strip():
        return list(range(1, count + 1))
    spec = str(spec).translate(str.maketrans("٠١٢٣٤٥٦٧٨٩،", "0123456789,"))
    pages = set()
    for part in re.split(r"[,\s]+", spec.strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > b:
                a, b = b, a
            pages.update(range(a, b + 1))
        elif part.isdigit():
            pages.add(int(part))
        else:
            raise ValueError(f"صيغة الصفحات غير مفهومة: {part}")
    pages = sorted(p for p in pages if 1 <= p <= count)
    if not pages:
        raise ValueError(f"الصفحات المطلوبة خارج الملف (عدد صفحاته {count})")
    return pages


def find_tesseract():
    """يجد Tesseract ويضيفه للمسار. يعيد المسار أو None."""
    exe = os.environ.get("MHMD_TESSERACT_PATH")
    if exe and Path(exe).exists():
        return exe
    exe = shutil.which("tesseract")
    if not exe and sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
                     str(Path(__file__).resolve().parent / "tools")):
            p = Path(base) / "Tesseract-OCR" / "tesseract.exe"
            if p.exists():
                exe = str(p)
                break
    if exe:
        os.environ["MHMD_TESSERACT_PATH"] = exe
        folder = str(Path(exe).parent)
        if folder not in os.environ.get("PATH", ""):
            os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
    return exe


def work_dir():
    """مجلد عمل قصير بحروف إنجليزية (Tesseract لا يحب المسارات العربية الطويلة).
    أجهزة العمل كثيراً تمنع الكتابة في C:\\، واسم المستخدم قد يكون عربياً: نجرب أماكن بالترتيب."""
    tries = [os.environ.get("MHMD_WORK")]
    if sys.platform == "win32":
        tries += [r"C:\MHMDWork", os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "MHMDWork"),
                  os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "MHMDWork")]
    tries += [str(Path(tempfile.gettempdir()) / "mhmd-work")]
    first_ok = None
    for base in filter(None, tries):
        p = Path(base)
        try:
            p.mkdir(parents=True, exist_ok=True)
            (p / ".w").write_text("x")
            (p / ".w").unlink()
        except Exception:
            continue
        if str(p).isascii():
            return p
        first_ok = first_ok or p
    p = first_ok or Path(tempfile.gettempdir()) / "mhmd-work"
    p.mkdir(parents=True, exist_ok=True)
    return p


def cleanup_work_dir(max_age_days=7, max_cache_mb=800):
    """يحذف الملفات المؤقتة القديمة (uploads/export/print/open) ويضبط حجم كاش القراءة."""
    try:
        root = work_dir()
    except Exception:
        return 0
    now = time.time()
    cutoff = now - max_age_days * 86400
    removed = 0
    for sub in ("uploads", "export", "print", "open", "out"):
        d = root / sub
        if not d.is_dir():
            continue
        for item in d.iterdir():
            try:
                if item.stat().st_mtime < cutoff:
                    if item.is_dir():
                        shutil.rmtree(item, ignore_errors=True)
                    else:
                        item.unlink(missing_ok=True)
                    removed += 1
            except Exception:
                pass
    # كاش المستندات (مجلدات SHA1): نحذف الأقدم إذا تجاوز الحد
    caches = []
    total_bytes = 0
    for item in root.iterdir():
        if not item.is_dir() or item.name in ("uploads", "export", "print", "open", "out", "tessdata"):
            continue
        try:
            mtime = item.stat().st_mtime
            sz = sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
            total_bytes += sz
            caches.append((mtime, sz, item))
        except Exception:
            pass
    limit = max_cache_mb * 1024 * 1024
    if total_bytes > limit:
        for _, sz, item in sorted(caches, key=lambda x: x[0]):
            if total_bytes <= limit:
                break
            try:
                shutil.rmtree(item, ignore_errors=True)
                total_bytes -= sz
                removed += 1
            except Exception:
                pass
    return removed


def prepare_tessdata():
    """ينسخ ملفات اللغة إلى مجلد العمل القصير: Tesseract على ويندوز يتعثر مع مسار فيه حروف عربية."""
    import scan_extract
    import table_ocr
    src = Path(__file__).resolve().parent / "tessdata"
    target = src
    if not str(src).isascii() or len(str(src)) > 120:
        target = work_dir() / "tessdata"
        target.mkdir(parents=True, exist_ok=True)
        for f in src.glob("*.traineddata"):
            t = target / f.name
            if not t.exists() or t.stat().st_size != f.stat().st_size:
                shutil.copyfile(f, t)
    missing = [x for x in ("ara", "eng") if not (target / f"{x}.traineddata").exists()]
    if missing:
        raise RuntimeError("ملفات اللغة ناقصة في مجلد tessdata: " + ", ".join(missing))
    scan_extract.TESSDATA = target
    table_ocr.TESSDATA = target
    return target


def sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- fonts

def line_quality(text):
    """نسبة الكلمات العربية المعروفة، ناقص الرموز الغريبة (خط مكسور). للمقارنة بين قراءتين لنفس السطر."""
    import lexicon
    import native_extract
    words = [lexicon.core(w) for w in text.split()]
    words = [w[1] for w in words if w and re.fullmatch(r"[ء-ي]+", w[1] or "")]
    junk = sum(1 for ch in text if not ch.isspace() and native_extract.suspicious(ch))
    known = sum(1 for w in words if len(w) == 1 and w in "وب" or lexicon.zipf(w) >= 2.0)
    return (known / len(words) if words else 0.0) - 0.25 * junk


def text_source(local):
    """نسخة القراءة: جدول حروف خطوط Word مصحح من الخط نفسه (glyph_fix). MHMD_GLYPH_FIX=0 يطفيه."""
    if os.environ.get("MHMD_GLYPH_FIX") == "0":
        return local
    try:
        import glyph_fix
        return glyph_fix.text_source(local)
    except Exception:
        return local


def recheck_lines(blocks, mu_page, cache):
    """سطر رقمي معلَّم «غير مؤكد» (خط مكسور أو رموز خاطئة): نقرأ السطر نفسه من الصورة، وإذا القراءة أوضح بوضوح
    (كلمات معروفة أكثر، بلا رموز غريبة) وأرقامها نفس أرقام السطر بالضبط، ناخذها. يبقى معلَّم للمراجعة.
    مثال: «الموضوءع» ← «الموضوع»، «مع أʟʻʔ التمذيات» ← «مع أطيب التمنيات»."""
    import cv2
    import numpy as np
    import pymupdf as fitz
    import scan_extract
    import text_check
    Path(cache).mkdir(parents=True, exist_ok=True)
    for b in blocks:
        if b.get("type") not in ("heading", "paragraph") or not b.get("review") or not b.get("bbox"):
            continue
        if (b.get("style") or {}).get("lines", 1) != 1:
            continue
        x0, y0, x1, y1 = b["bbox"]
        h = y1 - y0
        clip = fitz.Rect(x0 - 6, y0 - 0.25 * h, x1 + 6, y1 + 0.25 * h) & mu_page.rect
        with PDF_LOCK:
            pix = mu_page.get_pixmap(dpi=300, colorspace=fitz.csGRAY, clip=clip)
            gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
            del pix
        gray = cv2.copyMakeBorder(gray, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255)
        got = scan_extract.read_body(gray, Path(cache))
        if len(got) != 1:
            continue
        cand = text_check.rejoin(scan_extract.clean_text(got[0]["text"]))
        cur = b["text"]
        if sorted(re.findall(r"\d{2,}", cand)) != sorted(re.findall(r"\d{2,}", cur)):
            continue                                     # الأرقام لازم تطابق حرفياً (رقم مفرد ممكن ضجيج «،،،»)
        if not 0.7 <= len(cand) / max(1, len(cur)) <= 1.3:
            continue
        if line_quality(cand) >= line_quality(cur) + 0.15:
            b["text"], b["mtext"] = cand, None
            b["review"] = True


def page_images(doc, page, folder, saved):
    """صور صفحة رقمية مع مواضعها (الترويسة، الشعار، التوقيع...). صفحة نصها مخفي فوق صورة (سكانر مع طبقة
    بحث) لا تُؤخذ صورتها الكبيرة، وإلا تكرر النص. saved: xref → مسار (الصورة المكررة تُحفظ مرة)."""
    import pymupdf as fitz
    out = []
    try:
        trace = page.get_texttrace()
        hidden = sum(len(t["chars"]) for t in trace if t.get("type") == 3)
        shown = sum(len(t["chars"]) for t in trace if t.get("type") != 3)
    except Exception:
        hidden = shown = 0
    area = page.rect.width * page.rect.height
    for info in page.get_image_info(xrefs=True):
        xref = info.get("xref") or 0
        x0, y0, x1, y1 = info["bbox"]
        if xref <= 0 or x1 - x0 < 8 or y1 - y0 < 8:
            continue                                   # صور مدمجة صغيرة (خطوط جداول مرسومة كصور)
        if hidden > shown and (x1 - x0) * (y1 - y0) > 0.5 * area:
            continue
        if xref not in saved:
            try:
                raw = doc.extract_image(xref)
                if raw.get("ext") in ("jpeg", "jpg", "png") and not raw.get("smask"):
                    target = folder / f"img{xref}.{'jpg' if raw['ext'] in ('jpeg', 'jpg') else 'png'}"
                    target.write_bytes(raw["image"])
                else:
                    pix = fitz.Pixmap(doc, xref)
                    if raw.get("smask"):
                        pix = fitz.Pixmap(pix, fitz.Pixmap(doc, raw["smask"]))
                    if pix.colorspace and pix.colorspace.n > 3:
                        pix = fitz.Pixmap(fitz.csRGB, pix)
                    target = folder / f"img{xref}.png"
                    pix.save(target)
                saved[xref] = str(target)
            except Exception:
                saved[xref] = None
        if saved[xref]:
            out.append({"bbox": [round(v, 2) for v in (x0, y0, x1, y1)], "path": saved[xref]})
    return out


def make_font_resolver():
    import font_detect as fd

    def resolve(name, weight, text, width, size):
        bold_hint = weight >= 600 or "bold" in (name or "").lower()
        try:
            fam, bold = fd.resolve_pdf_font(name or "", 16 if bold_hint else 0, text, width, size)
        except Exception:
            fam, bold = (re.sub(r"^[A-Z]{6}\+", "", name or "") or "Simplified Arabic"), bold_hint
        return fam, bool(bold or bold_hint)
    return resolve


def make_font_predictor():
    """للممسوح: تخمين الخط/العريض/الحجم من صورة السطر (النموذج المدرّب على خطوط الويندوز)."""
    try:
        import font_model
        model = font_model.load()
    except Exception:
        model = None
    if model is None:
        return None

    def predict(crop):
        try:
            mask = font_model.ink_crop(crop)
            if mask is None or mask.shape[0] < 10:
                return None
            r = model.predict(mask, 300)
            if not r:
                return None
            fam, bold, size, conf, _ = r
            return {"font": fam, "bold": bold, "size": size, "confidence": conf}
        except Exception:
            return None
    return predict


def fit_size(paras, family):
    """حجم الخط الذي يطابق عرض أسطر الأصل، أو None."""
    try:
        import font_detect as fd
        path = next((p for fam, bold, p in fd.available_candidates() if fam == family and not bold), None)
        if not path:
            return None
        sizes = []
        for b in paras:
            for text, width in b["style"].get("line_widths", []):
                if len(text) >= 35 and not b.get("review"):
                    at100 = fd.text_width_pt(path, text, 100)
                    if at100 > 0:
                        sizes.append(100 * width / at100)
        return statistics.median(sizes) if len(sizes) >= 2 else None
    except Exception:
        return None


EXTRA_FONTS = [("Sakkal Majalla", False, ["majalla.ttf"]), ("Sakkal Majalla", True, ["majallab.ttf"]),
               ("Dubai", False, ["dubai-regular.ttf"]), ("Dubai", True, ["dubai-bold.ttf"]),
               ("Calibri", False, ["calibri.ttf"]), ("Calibri", True, ["calibrib.ttf"]),
               ("Segoe UI", False, ["segoeui.ttf"]), ("Segoe UI", True, ["segoeuib.ttf"]),
               ("Sultan bold", False, ["sultan-bold.ttf"]), ("Traditional Arabic", True, ["tradbdo.ttf"])]


def match_fonts(pages, default_font):
    """ملفات «Print to PDF» تخزّن الخطوط بلا أسماء (F1, F2 ...). نعرف الخط من قياسه: نرسم كلمات من النص
    بكل خط مرشح على الجهاز ونقارن عرضها بعرضها الفعلي في الملف؛ الخط (والعريض) الذي يطابق هو الأصل."""
    import font_detect as fd
    from PIL import ImageFont
    known = {fam.lower() for fam, _, _ in fd.CANDIDATES} | {f.lower() for f, _, _ in EXTRA_FONTS}

    def anonymous(st):
        name = st.get("pdf_font") or ""
        base = re.sub(r"^[A-Z]{6}\+", "", name)
        return bool(re.fullmatch(r"(CIDFont\+)?F\d+|T\d+(_\d+)?|", base)) or (st.get("font") or "").lower() not in known

    files = fd.font_files()
    cands = []
    for fam, bold, names in list(fd.CANDIDATES) + EXTRA_FONTS:
        path = next((files[n.lower()] for n in names if n.lower() in files), None)
        if path and not any(c[0] == fam and c[1] == bold for c in cands):
            cands.append((fam, bold, str(path)))
    groups = {}
    for p in pages:
        for b in p["blocks"]:
            st = b.get("style") or {}
            if st.get("method") == "embedded" and anonymous(st):
                groups.setdefault((p["page"], st.get("pdf_font")), []).append(b)
    loaded = {}

    def width(path, text):
        try:
            f = loaded.get(path) or loaded.setdefault(path, ImageFont.truetype(path, 100, layout_engine=ImageFont.Layout.RAQM))
            l, _, r, _ = f.getbbox(text, direction="rtl")
            return float(r - l)
        except Exception:
            return 0.0

    # حجم الخط المخزّن في هذه الملفات مضروب بمعامل يخص كل خط، فلا نقارن العرض المطلق: الخط الصحيح هو
    # الذي تكون نسبة (العرض الفعلي ÷ عرضه المرسوم) ثابتة في كل الكلمات، وهذه النسبة تعطي الحجم الحقيقي.
    verdicts = {}
    for key, blocks in groups.items():
        samples = [x for b in blocks for x in b["style"].get("samples", [])][:60]
        best = None
        if len(samples) >= 6 and cands:
            scored = []
            for order, (fam, bold, path) in enumerate(cands):
                ratios = [w / width(path, t) * 100 for t, w, _ in samples if width(path, t) > 0]
                if len(ratios) < 6:
                    continue
                med = statistics.median(ratios)
                spread = statistics.median(abs(r - med) for r in ratios) / med
                # (Arial وTimes لهما نفس الحروف العربية؛ نفضّل Times عند التعادل)
                scored.append((round(spread, 3), 0 if fam == "Times New Roman" else 1, order, fam, bold, med))
            scored.sort()
            if scored and scored[0][0] < 0.03:
                _, _, _, fam, bold, med = scored[0]
                best = {"font": fam, "bold": bold, "size": round(med * 2) / 2, "factor": med / samples[0][2],
                        "pdf_size": round(samples[0][2], 2), "confidence": round(1 - scored[0][0] * 10, 2)}
        verdicts[key] = best
    found = [v for v in verdicts.values() if v]
    factor = statistics.median(v["factor"] for v in found) if found else 1.0
    body = max(found, key=lambda v: sum(len(b.get("text", "")) for k, bl in groups.items() if verdicts[k] is v for b in bl),
               default=None)
    for key, blocks in groups.items():
        v = verdicts[key]
        for b in blocks:
            st = b["style"]
            pdf_size = st["size"]
            if v is None:        # نفس الخط عُرف في صفحة أخرى (نفس الحجم المخزّن)؟
                v2 = next((x for x in found if abs(x["pdf_size"] - pdf_size) < 0.3 and b["type"] != "table"), None)
            else:
                v2 = v
            if v2:
                st.update(font=v2["font"], bold=bool(v2["bold"]), size=v2["size"], confidence=v2["confidence"], matched_by="width")
            else:                # خط لم يُعرف (عناوين مزخرفة): خط المتن، وعريض إن كان أكبر من المتن
                size = round(pdf_size * factor * 2) / 2
                st.update(font=(body or {}).get("font") or default_font, size=size, confidence=0.3, matched_by="default",
                          bold=bool(body and b["type"] != "table" and size >= body["size"] + 1.5))
            if b["type"] != "table":
                short = st["lines"] == 1 and len(b.get("text", "")) <= 110
                b["type"] = "heading" if st["bold"] and short else "paragraph"
    return verdicts


def unify_scanned_styles(pages, default_font):
    """الكتب الرسمية لها خط متن واحد وحجم واحد: نوحّد الممسوح على الغالب، ونبقي العناوين العريضة."""
    blocks = [b for p in pages if p["method"] == "ocr" for b in p["blocks"]]
    paras = [b for b in blocks if b["type"] != "table"]
    if not blocks:
        return {}
    fam_w, inks, guesses = {}, [], []
    for b in paras:
        st = b["style"]
        if st.get("font") and st.get("confidence", 0) >= 0.5:
            fam_w[st["font"]] = fam_w.get(st["font"], 0) + st["chars"]
        if st["lines"] >= 2 or len(b["text"]) > 60:
            inks += [st["size"]] * st["lines"]
            guesses += st.get("model_sizes", [])
    if not inks:
        inks = [b["style"]["size"] for b in paras] or [14.0]
    body_ink = statistics.median(inks)
    body_font = max(fam_w, key=fam_w.get) if fam_w else default_font
    if body_font.lower().startswith("sultan") and "bold" in body_font.lower():
        body_font = "Sultan normal"
    # حجم المتن: الحجم الذي يجعل أسطر النص بنفس عرضها في الأصل بهذا الخط (فيلتف النص في Word مثل الأصل).
    # إن لم يوجد ملف الخط على الجهاز: من ارتفاع الحبر.
    body_size = fit_size(paras, body_font) or body_ink * 0.72
    body_size = min(WORD_SIZES, key=lambda z: abs(z - max(10, min(20, body_size))))
    for b in paras:
        st = b["style"]
        bold_family = "bold" in (st.get("font") or "").lower()
        ratio = st["size"] / body_ink if body_ink else 1.0
        if not st.get("font") or st.get("confidence", 0) < 0.75 or bold_family:
            st["font"] = body_font
        # العريض لا يُعتمد إلا من سطر قصير بثقة عالية (عنوان)
        st["bold"] = bool((st["bold"] or bold_family) and st.get("confidence", 0) >= 0.6 and st["lines"] <= 2)
        near = 0.72 <= ratio <= 1.3 or (ratio < 1 and len(b["text"]) < 30)
        st["size"] = body_size if near else min(WORD_SIZES, key=lambda z: abs(z - body_size * ratio))
        st.pop("model_sizes", None)
        st.pop("line_widths", None)
        if st["bold"] and st["lines"] == 1 and len(b["text"]) <= 110:
            b["type"] = "heading"
        elif b["type"] == "heading" and not st["bold"]:
            b["type"] = "paragraph"
    for b in blocks:
        if b["type"] == "table":
            b["style"] = {"font": body_font, "bold": False, "size": min(body_size, 12), "method": "matched",
                          "confidence": 0.5, "lines": 0, "chars": 0}
    return {"font": body_font, "size": body_size}


# ---------------------------------------------------------------- convert

NUMBER_IN_TEXT = re.compile(r"\d")


def flag_low_resolution(page_list, pages):
    """صفحات سكانر دقتها منخفضة: كل رقم مشكوك فيه (الفاصلة العشرية تنقرى فاصلة آلاف: 125,480.500 ← 125,480,500)،
    والخلايا الفاضية في صفوف فيها كلام ممكن نصها سقط. كلها تتعلّم للمراجعة بدل ما تمشي بصمت."""
    count = 0
    for p in page_list:
        if p["page"] not in pages:
            continue
        for b in p["blocks"]:
            if b["type"] == "table":
                for r, row in enumerate(b.get("rows") or []):
                    filled = sum(1 for c in row if (c.get("text") or "").strip())
                    for c in row:
                        text = (c.get("text") or "").strip()
                        if (NUMBER_IN_TEXT.search(text) or (not text and filled >= 2 and r >= (b.get("header_rows") or 1))) \
                                and not c.get("review"):
                            c["review"] = True
                            count += 1
                            p.setdefault("reviews", []).append({"page": p["page"], "text": text[:120] or "(خلية فاضية)",
                                                                "issues": ["low_resolution"]})
            elif NUMBER_IN_TEXT.search(b.get("text") or "") and not b.get("review"):
                b["review"] = True
                count += 1
                p.setdefault("reviews", []).append({"page": p["page"], "text": (b.get("text") or "")[:120],
                                                    "issues": ["low_resolution"]})
    return count


def low_resolution_pages(doc, numbers, limit=180):
    """صفحات السكانر اللي صورتها أقل من limit نقطة/إنش (ضغط قوي أو تصوير ضعيف): ([الصفحات]، أقل دقة)."""
    pages, worst = [], None
    try:
        with PDF_LOCK:
            for n in numbers:
                page = doc[n - 1]
                best = 0
                for img in page.get_images(full=True):
                    rects = page.get_image_rects(img[0])
                    if not rects:
                        continue
                    r = max(rects, key=lambda r: r.width * r.height)
                    if r.width * r.height < page.rect.width * page.rect.height * 0.3:
                        continue                           # شعار أو ختم صغير، مو صورة الصفحة
                    best = max(best, min(img[2] / (r.width / 72), img[3] / (r.height / 72)))
                if best and best < limit:
                    pages.append(n)
                    worst = round(best) if worst is None else min(worst, round(best))
    except Exception:
        return None
    return (pages, worst) if pages else None


def convert(*args, **kwargs):
    """يحوّل ملف PDF (انظر _convert). بعد ما يخلص يحرر نسخ Tesseract الفاضية من الذاكرة
    (كل نسخة تقريباً 40 ميغا، وكانت تظل محجوزة طول ما البرنامج مفتوح)."""
    try:
        return _convert(*args, **kwargs)
    finally:
        try:
            import tess_api
            tess_api.close_all()
        except Exception:
            pass


def _convert(pdf_path, out_dir=None, pages=None, font="auto", force_ocr=False, progress=None, cancelled=None,
             workers=None, markdown_only=False):
    """يحوّل ملف PDF. يعيد ملخصاً فيه مسارات الناتج وما يحتاج مراجعة.
    progress(done, total, message) تُستدعى بعد كل صفحة."""
    import pymupdf as fitz
    import pypdfium2 as pdfium
    import native_extract
    import office_export
    import scan_page

    started = time.time()
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError(f"الملف غير موجود: {pdf_path}")
    out_dir = Path(out_dir) if out_dir else pdf_path.parent / (pdf_path.stem + "_MHMD")
    out_dir.mkdir(parents=True, exist_ok=True)

    def tell(done, total, message):
        if cancelled and cancelled():
            raise Cancelled()
        if progress:
            progress(done, total, message)

    # نسخة بمسار قصير: تتجنب مشاكل المسارات العربية الطويلة وOneDrive
    work = work_dir()
    digest = sha1(pdf_path)
    cache = work / digest[:16]
    cache.mkdir(parents=True, exist_ok=True)
    local = cache / "source.pdf"
    if not local.exists() or local.stat().st_size != pdf_path.stat().st_size:
        shutil.copyfile(pdf_path, local)

    # مكتبات PDF لا تعمل من خيطين معاً: كل استدعاء لها داخل PDF_LOCK، ويُفلت القفل بين الصفحات
    # حتى تبقى الواجهة (عرض الصفحات) تستجيب أثناء التحويل.
    try:
        with PDF_LOCK:
            mu = fitz.open(local)
    except Exception:
        raise ValueError("الملف تالف أو ليس PDF صالحاً.")
    if mu.needs_pass:
        with PDF_LOCK:
            mu.close()
        raise ValueError("الملف محمي بكلمة مرور. افتحه واحفظه بدون حماية ثم أعد المحاولة.")
    with PDF_LOCK:
        pd = pdfium.PdfDocument(str(text_source(local)))
    workers = workers or max(1, min(4, (os.cpu_count() or 2) // 2))
    try:
        numbers = parse_pages(pages, mu.page_count)
        total = len(numbers)
        tell(0, total, "تجهيز الملف")
        resolve = make_font_resolver()
        state = {}
        results = {}
        scan_jobs = []
        sizes = {}
        words_by_page = {}
        img_dir = cache / "images"
        img_dir.mkdir(exist_ok=True)
        saved_images = {}
        ocr_ready = bool(find_tesseract())
        if ocr_ready:
            import scan_extract
            prepare_tessdata()
        if ocr_ready and not force_ocr:
            # صفحات رقمية بعض حروفها مخزّنة برموز خاطئة: نقرأ صور الأسطر المتضررة (بالتوازي)،
            # ونتعلم من المستند كله «الرمز ← الحرف» قبل قراءة أي صفحة.
            crops = {}
            for i, n in enumerate(numbers):
                with PDF_LOCK:
                    bands = native_extract.damage_bands(pd[n - 1])
                    if bands:
                        state["damaged_doc"] = True
                        crops[n] = scan_extract.band_crops(mu[n - 1], bands)
                tell(0, total, f"فحص الصفحة {i + 1} من {total}")
            if crops:
                keys = list(crops)
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    for k, (n, words) in enumerate(zip(keys, pool.map(
                            lambda n: scan_extract.words_from_crops(crops[n], cache / "ocr"), keys)), 1):
                        words_by_page[n] = words
                        tell(0, total, f"قراءة الحروف المخزّنة خطأ: {k} من {len(keys)}")
                crops.clear()
                for n in keys:
                    with PDF_LOCK:
                        native_extract.prepare(pd[n - 1], state, lambda bands, box=None, n=n: words_by_page[n])
                state["prepass"] = True

        def reader(n):
            if n not in words_by_page:
                if not state.get("damaged_doc"):
                    return None
                words_by_page[n] = []             # صفحة سليمة الرموز في ملف متضرر: قراءة الكلمة عند الشك فقط
            return lambda bands, box=None: (words_by_page[n] if box is None else
                                            scan_extract.word_at(mu[n - 1], cache / "ocr" / "words", box, PDF_LOCK))

        if words_by_page:
            # مرور تمهيدي على الصفحات المتضررة: كل كلمة تأكد تصحيحها بقراءة واضحة تُحفظ، فتُصحح
            # نفس الكلمة في الصفحات التي قراءتها فيها أضعف (القراءات محفوظة، فهذا سريع)
            for n in [n for n in numbers if n in words_by_page]:
                try:
                    with PDF_LOCK:
                        native_extract.extract_page(pd[n - 1], mu[n - 1], resolve, state, reader(n))
                except Exception:
                    pass
                tell(0, total, "مراجعة الكلمات المصححة")
        if not force_ocr:
            # خط طبقة نصه مكسور في أي صفحة = مكسور في كل صفحات الملف (حتى لو ما ظهرت علامته فيها)
            broken = set()
            for n in numbers:
                try:
                    with PDF_LOCK:
                        broken |= native_extract.broken_fonts(pd[n - 1])
                except Exception:
                    pass
            state["broken_fonts"] = broken
        for n in numbers:
            blocks = None
            with PDF_LOCK:
                sizes[n] = (mu[n - 1].rect.width, mu[n - 1].rect.height)
            if not force_ocr:
                try:
                    with PDF_LOCK:
                        blocks = native_extract.extract_page(pd[n - 1], mu[n - 1], resolve, state, reader(n))
                    tell(len(results) - ("warnings" in results), total, f"قراءة الصفحة {n}")
                except Cancelled:
                    raise
                except Exception as error:
                    blocks = None
                    results.setdefault("warnings", []).append(f"صفحة {n}: تعذرت القراءة المباشرة ({error})")
            if blocks is not None:
                images = []
                try:
                    with PDF_LOCK:
                        images = page_images(mu, mu[n - 1], img_dir, saved_images)
                except Exception:
                    pass
                if ocr_ready and any(b.get("review") for b in blocks):
                    try:
                        recheck_lines(blocks, mu[n - 1], cache / "ocr" / "recheck")
                    except Exception:
                        pass
                results[n] = {"page": n, "method": "digital", "blocks": blocks, "width": sizes[n][0],
                              "height": sizes[n][1], "reviews": [], "images": images}
            else:
                scan_jobs.append(n)
        done = len(numbers) - len(scan_jobs)
        if done:
            tell(done, total, f"قراءة مباشرة: {done} صفحة")

        if scan_jobs:
            if not ocr_ready:
                raise RuntimeError("الملف فيه صفحات ممسوحة (سكانر) وتحتاج Tesseract، وهو غير مثبت. شغّل ملف MHMD.bat ليثبته تلقائياً.")
            predict = make_font_predictor()
            debug = out_dir / (pdf_path.stem + "_review_images")
            # كل صفحة تُفتح من نسخة مستقلة: PyMuPDF لا يُشارك بين الخيوط
            def job(n):
                if cancelled and cancelled():
                    raise Cancelled()
                with PDF_LOCK:
                    doc = fitz.open(local)
                    page = doc[n - 1]
                try:
                    raw = scan_page.analyze(page, cache / "ocr", n, img_dir, PDF_LOCK, debug)
                finally:
                    with PDF_LOCK:
                        doc.close()
                return n, {"page": n, "method": "ocr-raw", "raw": raw}
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for n, res in pool.map(job, scan_jobs):
                    results[n] = res
                    done += 1
                    tell(done, total, f"قراءة الصفحة {n} (سكانر)")
        low = low_resolution_pages(mu, list(scan_jobs)) if scan_jobs else None
    finally:
        with PDF_LOCK:
            pd.close()
            mu.close()

    raws = [results[n]["raw"] for n in numbers if results[n].get("method") == "ocr-raw"]
    scan_body = None
    if raws:
        built, scan_body = scan_page.finalize(raws, office_export.DEFAULT_FONT)
        for b in built:
            results[b["page"]] = b
    page_list = [results[n] for n in numbers]
    for p in page_list:
        for i, b in enumerate([b for b in p["blocks"] if b["type"] == "table"], 1):
            b["index"] = i
            for r0, c0, r1, c1 in b["merges"]:       # نص الخلية المدمجة يُحفظ في خليتها الأولى
                if r1 < len(b["rows"]) and c1 < b["columns"] and not b["rows"][r0][c0]["text"]:
                    src = next(((r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1) if b["rows"][r][c]["text"]), None)
                    if src:
                        b["rows"][r0][c0], b["rows"][src[0]][src[1]] = b["rows"][src[0]][src[1]], b["rows"][r0][c0]
            b["header_rows"] = office_export.guess_header_rows(b["rows"])
    try:
        match_fonts(page_list, office_export.DEFAULT_FONT)
    except Exception as error:
        results.setdefault("warnings", []).append(f"تعذر تحديد الخطوط ({error})")
    for p in page_list:
        for b in p["blocks"]:
            (b.get("style") or {}).pop("samples", None)
    body = scan_body or unify_scanned_styles(page_list, office_export.DEFAULT_FONT)
    model = {"version": VERSION, "source": str(pdf_path), "pages": page_list, "body": body,
             "column_order": "logical (first column = rightmost for Arabic tables)"}
    if font and font != "auto":
        for p in page_list:
            for b in p["blocks"]:
                b.setdefault("style", {})["font"] = font

    warnings = list(results.get("warnings", []))
    # لا نقول «تم» على ناتج فاضي: صفحات ما طلع منها نص ولا جدول
    empty = [p["page"] for p in page_list
             if not any((b.get("text") or "").strip() or any((c.get("text") or "").strip() for r in b.get("rows") or [] for c in r)
                        for b in p["blocks"])]
    all_empty = bool(empty) and len(empty) == len(page_list)
    if all_empty:
        warnings.insert(0, "ما طلع أي نص من الملف. إذا هو سكانر مضغوط أو صورة غير واضحة، حوّل من النسخة الأصلية.")
    elif empty:
        warnings.append(f"صفحات بدون نص (ممكن تكون فاضية أو صورة بس): {', '.join(map(str, empty[:12]))}{'…' if len(empty) > 12 else ''}")
    if low:
        flagged = flag_low_resolution(page_list, set(low[0]))
        warnings.insert(0, f"صور السكانر دقتها منخفضة (حوالي {low[1]} نقطة/إنش في {len(low[0])} صفحة)، "
                           f"فالأرقام والكلام ممكن ينقرى غلط أو يسقط. علّمت {flagged} للمراجعة بالأصفر. "
                           "إذا الملف مضغوط، حوّل من الأصل.")

    tell(total, total, "كتابة Markdown" if markdown_only else "كتابة Word وExcel")
    stem = out_dir / pdf_path.stem
    # with_name مو with_suffix: «تقرير.v2» بـ with_suffix يصير «تقرير.docx» ويكتب فوق ناتج «تقرير.v1»
    docx_path, xlsx_path, md_path = (stem.with_name(stem.name + s) for s in (".docx", ".xlsx", ".md"))
    flow_path = None
    if markdown_only:                        # MHMD Markdown: نفس القراءة، بدون كتابة Word وExcel
        tables = sum(1 for p in page_list for b in p["blocks"] if b["type"] == "table")
    else:
        office_export.export_docx(model, str(docx_path), font if font != "auto" else office_export.DEFAULT_FONT)
        if any(p["method"] == "ocr" for p in page_list):
            # نسخة ثانية للتحرير لصفحات السكانر فقط (الرقمي أصلاً فقرات عادية)
            flow_path = docx_path.with_name(docx_path.stem + " - للتحرير.docx")
            office_export.export_docx(model, str(flow_path), font if font != "auto" else office_export.DEFAULT_FONT,
                                      flowing=True)
        tables = office_export.export_xlsx(model, str(xlsx_path), font if font != "auto" else office_export.DEFAULT_FONT)
    md_path.write_text(to_markdown(model, pdf_path.name), encoding="utf-8-sig")

    for p in page_list:                      # الصفحات الرقمية: العلامات داخل الكتل نفسها
        if p["method"] == "digital":
            p["reviews"] = digital_reviews(p)
    reviews = [r for p in page_list for r in p["reviews"]]
    summary = {
        "version": VERSION, "source": str(pdf_path), "sha1": digest, "out_dir": str(out_dir),
        "docx": None if markdown_only else str(docx_path), "review_model": str(out_dir / (pdf_path.stem + ".doc.json")), "flow_docx": str(flow_path) if flow_path else None, "xlsx": str(xlsx_path) if tables and not markdown_only else None, "md": str(md_path),
        "pages": total, "digital_pages": sum(1 for p in page_list if p["method"] == "digital"),
        "ocr_pages": sum(1 for p in page_list if p["method"] == "ocr"),
        "tables": tables, "review_items": len(reviews),
        "total_mismatches": sum(1 for p in page_list for b in p["blocks"] if b["type"] == "table"
                                for row in b.get("rows") or [] for c in row if c.get("total_mismatch")), "seconds": round(time.time() - started, 1),
        "warnings": warnings, "empty": all_empty, "low_resolution": bool(low),
    }
    if not tables:
        xlsx_path.unlink(missing_ok=True)
    if all_empty:                            # ملف Word فاضي ما ينفع أحد: ما نخليه يبين كأنه نتيجة
        for f in (docx_path, flow_path):
            if f:
                Path(f).unlink(missing_ok=True)
        summary.update(docx=None, flow_docx=None)
    (out_dir / (pdf_path.stem + ".review.json")).write_text(json.dumps(
        {"source": pdf_path.name, "version": VERSION, "flagged_items": len(reviews),
         "notice": "العلامات تلقائية وغير شاملة؛ غياب العلامة لا يثبت صحة القراءة.", "items": reviews},
        ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / (pdf_path.stem + ".doc.json")).write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def digital_reviews(page):
    """قائمة المراجعة لصفحة رقمية: كل فقرة أو خلية جدول عليها علامة."""
    out = []
    for b in page["blocks"]:
        if b["type"] == "table":
            for r, row in enumerate(b.get("rows") or [], 1):
                for c, cell in enumerate(row, 1):
                    if cell.get("review"):
                        out.append({"page": page["page"], "table": b.get("index"), "row": r, "column": c,
                                    "selected_text": cell.get("text", ""), "issues": ["uncertain_text_layer"]})
        elif b.get("review"):
            out.append({"page": page["page"], "text": (b.get("text") or "")[:120], "issues": ["uncertain_text_layer"]})
    return out


def to_markdown(model, name):
    out = [f"# {Path(name).stem}", ""]
    for p in model["pages"]:
        out += [f"## الصفحة {p['page']}", ""]
        # عنوان بالـ Markdown بس إذا خطه أكبر من متن الصفحة بوضوح (الكتب الرسمية كلها عريض: كانت كل الأسطر ###)
        texts = [b for b in p["blocks"] if b["type"] != "table" and b.get("text")]
        weights = [(b.get("style") or {}).get("size") or 12 for b in texts for _ in range(max(1, len(b["text"]) // 20))]
        body_size = statistics.median(weights) if weights else 12
        for b in p["blocks"]:
            if b["type"] == "table":
                cols = b["columns"]
                for i, row in enumerate(b["rows"]):
                    cells = ["<br>".join(c["lines"]).replace("|", "&#124;") + (" ⚠" if c.get("review") else "") for c in row]
                    out.append("| " + " | ".join(cells) + " |")
                    if i == 0:
                        out.append("| " + " | ".join(["---"] * cols) + " |")
                out.append("")
            else:
                mark = " ⚠" if b.get("review") else ""
                big = ((b.get("style") or {}).get("size") or body_size) >= body_size + 1.5
                out += [("### " if b["type"] == "heading" and big and len(b["text"]) <= 90 else "") + b["text"] + mark, ""]
        out += ["---", ""]
    return "\n".join(out).strip() + "\n"


def main():
    ap = argparse.ArgumentParser(description="MHMD: PDF -> Word + Excel")
    ap.add_argument("pdf", nargs="+", help="ملف PDF أو أكثر، أو مجلد")
    ap.add_argument("--pages", help="مثل 2-5,8 (الافتراضي: كل الصفحات)")
    ap.add_argument("--out", help="مجلد الناتج (الافتراضي: بجانب الملف)")
    ap.add_argument("--font", default="auto", help='auto أو اسم خط مثل "Simplified Arabic"')
    ap.add_argument("--force-ocr", action="store_true", help="اقرأ كل الصفحات كصور حتى لو فيها نص")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):      # نافذة الأوامر في ويندوز ليست UTF-8 افتراضياً
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    files = []
    for item in args.pdf:
        p = Path(item)
        files += sorted(x for x in p.rglob("*") if x.suffix.lower() == ".pdf") if p.is_dir() else [p]
    failed = 0
    for f in files:
        try:
            s = convert(f, args.out, args.pages, args.font, args.force_ocr,
                        progress=lambda d, t, m: print(f"  [{d}/{t}] {m}", flush=True))
            print(f"OK  {f.name}: {s['pages']} page(s), {s['digital_pages']} digital, {s['ocr_pages']} OCR, "
                  f"{s['tables']} table(s), {s['review_items']} to review, {s['seconds']}s -> {s['out_dir']}")
        except Exception as error:
            failed += 1
            print(f"FAILED  {f}: {error}")
            if os.environ.get("MHMD_DEBUG"):
                import traceback; traceback.print_exc()
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
