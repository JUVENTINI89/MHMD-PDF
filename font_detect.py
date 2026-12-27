# -*- coding: utf-8 -*-
"""MHMD — التعرّف على الخط والحجم والعريض لكل سطر في PDF (v0.6.0).

PDF رقمي: يقرأ الخط المضمّن لكل مقطع، ويطابقه مع خطوط الويندوز المثبتة.
PDF ممسوح: يقص صورة كل سطر، ويرسم نص السطر بكل خط مرشح من خطوط الجهاز، ويختار الأقرب شكلاً؛
          الحجم يُحسب من ارتفاع الحبر في الصورة.

الناتج لكل صفحة: أسطر {bbox بالنقاط, text, font, bold, size, confidence, method}.
"""

import functools
import threading
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import font_model  # noqa: E402

ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")

# المرشحون للممسوح: (اسم الخط في Word، عريض؟، أسماء ملفات ويندوز المحتملة)
CANDIDATES = [
    ("Simplified Arabic", False, ["simpo.ttf"]),
    ("Simplified Arabic", True, ["simpbdo.ttf"]),
    ("Traditional Arabic", False, ["trado.ttf"]),
    ("Traditional Arabic", True, ["tradbdo.ttf"]),
    ("Sultan normal", False, ["Sultan normal.ttf"]),
    ("Sultan bold", False, ["Sultan bold Sultan bold.ttf", "Sultan bold.ttf"]),
    ("Arial", False, ["arial.ttf"]),
    ("Arial", True, ["arialbd.ttf"]),
    ("Times New Roman", False, ["times.ttf"]),
    ("Times New Roman", True, ["timesbd.ttf"]),
    ("Tahoma", False, ["tahoma.ttf"]),
    ("Tahoma", True, ["tahomabd.ttf"]),
    ("Arabic Typesetting", False, ["arabtype.ttf"]),
    ("Andalus", False, ["andlso.ttf"]),
]


def font_dirs():
    dirs = []
    if sys.platform == "win32":
        dirs.append(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    extra = os.environ.get("MHMD_FONT_DIRS")
    if extra:
        dirs += [Path(x) for x in extra.split(os.pathsep)]
    dirs += [Path.home() / ".fonts", Path("/usr/share/fonts")]
    return [d for d in dirs if d.is_dir()]


@functools.lru_cache(maxsize=1)
def font_files():
    """اسم الملف (بأحرف صغيرة) → المسار."""
    found = {}
    for d in font_dirs():
        for p in d.rglob("*"):
            if p.suffix.lower() in (".ttf", ".otf", ".ttc"):
                found.setdefault(p.name.lower(), p)
    return found


@functools.lru_cache(maxsize=1)
def available_candidates():
    files = font_files()
    out = []
    for family, bold, names in CANDIDATES:
        path = next((files[n.lower()] for n in names if n.lower() in files), None)
        if path:
            out.append((family, bold, str(path)))
    return out


# ================================================================ digital PDFs

def _font_names(path):
    """[(اسم PostScript، العائلة، عريض)] لملف خط واحد."""
    from fontTools.ttLib import TTCollection, TTFont
    try:
        fonts = TTCollection(path).fonts if path.lower().endswith(".ttc") else [TTFont(path, lazy=True)]
    except Exception:
        return []
    out = []
    for f in fonts:
        try:
            n = f["name"]
            ps = (n.getDebugName(6) or "").replace(" ", "")
            fam = n.getDebugName(1) or ""
            sub = (n.getDebugName(2) or "").lower()
            bold = "bold" in sub or ("OS/2" in f and bool(f["OS/2"].fsSelection & 0x20))
            if ps and fam:
                out.append([ps.lower(), fam, bool(bold)])
        except Exception:
            continue
    for f in fonts[:1]:
        try:
            f.close()
        except Exception:
            pass
    return out


_PS_LOCK = threading.Lock()
_PS = {}


def ps_index():
    """PostScript name → [(Word family, bold, path)] من خطوط الجهاز.
    الأسماء محفوظة بملف (font_index.json): فتح مئات الخطوط كل تشغيل كان يأخر أول صفحة ثواني."""
    with _PS_LOCK:
        if "idx" in _PS:
            return _PS["idx"]
        store = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "MHMD" / "font_index.json"
        try:
            old = json.loads(store.read_text(encoding="utf-8"))
        except Exception:
            old = {}
        new, idx = {}, {}
        for path in font_files().values():
            path = str(path)
            try:
                st = os.stat(path)
            except OSError:
                continue
            stamp = [st.st_size, int(st.st_mtime)]
            rec = old.get(path)
            if not (isinstance(rec, list) and len(rec) == 2 and rec[0] == stamp):
                rec = [stamp, _font_names(path)]
            new[path] = rec
            for ps, fam, bold in rec[1]:
                idx.setdefault(ps, []).append((fam, bold, path))
        if new != old:
            try:
                store.parent.mkdir(parents=True, exist_ok=True)
                tmp = store.with_suffix(".tmp")
                tmp.write_text(json.dumps(new, ensure_ascii=False), encoding="utf-8")
                tmp.replace(store)
            except OSError:
                pass
        _PS["idx"] = idx
        return idx


ps_index.cache_clear = lambda: _PS.clear()


def resolve_pdf_font(name, flags, text, width_pt, size):
    """اسم الخط المضمّن (مثل ABCDEF+SimplifiedArabic-Bold) → (عائلة Word, عريض)."""
    base = re.sub(r"^[A-Z]{6}\+", "", name)
    matches = ps_index().get(base.replace(" ", "").lower(), [])
    if len(matches) > 1 and text.strip():
        # نفس الاسم لأكثر من ملف (مثل Sultan العادي والعريض): نختار الأقرب في عرض النص
        matches = sorted(matches, key=lambda m: abs(text_width_pt(m[2], text, size) - width_pt))
    if matches:
        fam, bold, _ = matches[0]
        return fam, bold or bool(flags & 16) or "bold" in base.lower()
    fam = re.sub(r"(PS)?(MT)?([-,]?(Bold|Italic|Regular|Light|Medium|Black))*$", "", base)
    fam = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", fam).strip() or base
    return fam, bool(flags & 16) or "bold" in base.lower()


def text_width_pt(path, text, size):
    from PIL import ImageFont
    try:
        f = ImageFont.truetype(path, 100, layout_engine=ImageFont.Layout.RAQM)
        return f.getlength(text, direction="rtl" if ARABIC_RE.search(text) else "ltr") * size / 100
    except Exception:
        return 0.0


def digital_lines(page):
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            # الخط الغالب في السطر = الأكثر حروفاً
            weight = {}
            for s in spans:
                key = resolve_pdf_font(s["font"], s["flags"], s["text"], s["bbox"][2] - s["bbox"][0], s["size"])
                weight[key] = weight.get(key, 0) + len(s["text"].strip())
            (fam, bold), _ = max(weight.items(), key=lambda kv: kv[1])
            size = max(spans, key=lambda s: len(s["text"]))["size"]
            out.append({"bbox": list(line["bbox"]), "text": "".join(s["text"] for s in spans).strip(),
                        "font": fam, "bold": bold, "size": round(size * 2) / 2, "confidence": 1.0, "method": "embedded"})
    return out


# ================================================================ scanned PDFs

def default_tessdata():
    """مجلد لغات فيه العربي: TESSDATA_PREFIX إن احتواه، وإلا النسخة المرفقة مع المحرك."""
    env = os.environ.get("TESSDATA_PREFIX")
    if env and (Path(env) / "ara.traineddata").exists():
        return Path(env)
    bundled = Path(__file__).resolve().parent / "tessdata"
    return bundled if (bundled / "ara.traineddata").exists() else None


def tesseract_lines(gray, dpi, tessdata=None):
    """أسطر Tesseract (TSV) مع نصها وصندوقها بالبكسل."""
    import cv2
    exe = os.environ.get("MHMD_TESSERACT_PATH") or "tesseract"
    with tempfile.TemporaryDirectory() as tmp:
        img = Path(tmp) / "p.png"
        cv2.imwrite(str(img), gray)
        # tessedit_create_tsv بدل ملف الإعداد "tsv": يعمل حتى مع مجلد لغات بلا configs
        cmd = [exe, str(img), "stdout", "-l", "ara+eng", "--psm", "3", "--dpi", str(dpi), "-c", "tessedit_create_tsv=1"]
        tessdata = tessdata or default_tessdata()
        if tessdata:
            cmd[1:1] = ["--tessdata-dir", str(tessdata)]
        r = subprocess.run(cmd, capture_output=True, timeout=300)
    rows = r.stdout.decode("utf-8", "replace").splitlines()[1:]
    lines = {}
    for row in rows:
        f = row.split("\t")
        if len(f) < 12 or f[0] != "5" or not f[11].strip():
            continue
        key = (f[2], f[3], f[4])
        x, y, w, h = map(int, f[6:10])
        L = lines.setdefault(key, {"words": [], "box": [x, y, x + w, y + h], "conf": []})
        L["words"].append((x, f[11]))
        L["conf"].append(float(f[10]))
        b = L["box"]
        L["box"] = [min(b[0], x), min(b[1], y), max(b[2], x + w), max(b[3], y + h)]
    out = []
    for L in lines.values():
        words = [w for _, w in sorted(L["words"], key=lambda t: -t[0])]  # عربي: من اليمين
        out.append({"box": L["box"], "text": " ".join(words), "conf": float(np.mean(L["conf"]))})
    return out


def ink(arr):
    """قناع الحبر مقصوصاً على حدوده."""
    import cv2
    if arr.dtype != np.uint8:
        arr = arr.astype(np.uint8)
    _, mask = cv2.threshold(arr, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


@functools.lru_cache(maxsize=4096)
def render_ink(path, text, px=96):
    from PIL import Image, ImageDraw, ImageFont
    f = ImageFont.truetype(path, px, layout_engine=ImageFont.Layout.RAQM)
    direction = "rtl" if ARABIC_RE.search(text) else "ltr"
    l, t, r, b = f.getbbox(text, direction=direction)
    img = Image.new("L", (r - l + 20, b - t + 20), 255)
    ImageDraw.Draw(img).text((10 - l, 10 - t), text, font=f, fill=0, direction=direction)
    m = ink(np.array(img))
    return m


def stroke_ratio(mask):
    """سماكة الخط نسبةً للارتفاع: مساحة الحبر ÷ طول الهيكل تقريباً."""
    import cv2
    m = (mask > 0).astype(np.uint8)
    area = m.sum()
    if not area:
        return 0.0
    dist = cv2.distanceTransform(m, cv2.DIST_L2, 3)
    return float(2 * dist[m > 0].mean()) / max(1, mask.shape[0])


def compare(crop, rendered):
    """تشابه بين صورة السطر والسطر المرسوم (0..1)."""
    import cv2
    H = 40
    def norm(m):
        w = max(8, int(round(m.shape[1] * H / m.shape[0])))
        return cv2.resize(m, (w, H), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    a, b = norm(crop), norm(rendered)
    aspect = abs(np.log(a.shape[1] / b.shape[1]))
    b = cv2.resize(b, (a.shape[1], H), interpolation=cv2.INTER_AREA)
    k = np.ones((3, 3), np.uint8)
    a2, b2 = cv2.dilate((a > .35).astype(np.uint8), k), cv2.dilate((b > .35).astype(np.uint8), k)
    inter = (a2 & b2).sum(); union = (a2 | b2).sum() or 1
    iou = inter / union
    # الكثافة: نسبة الحبر وسماكة الخط تميّز العريض عن العادي
    dens = abs((a > .35).mean() - (b > .35).mean())
    return iou - 0.9 * aspect - 1.5 * dens


def match_line(crop, text, dpi):
    cands = available_candidates()
    if not cands or crop is None or crop.shape[0] < 6 or len(text.strip()) < 4:
        return None
    scored = []
    for fam, bold, path in cands:
        r = render_ink(path, text)
        if r is None:
            continue
        s = compare(crop, r)
        sw = abs(stroke_ratio(crop) - stroke_ratio(r))
        scored.append((s - 4.0 * sw, fam, bold, path, r))
    if not scored:
        return None
    scored.sort(key=lambda t: -t[0])
    best, fam, bold, path, r = scored[0]
    margin = best - scored[1][0] if len(scored) > 1 else 1.0
    # الحجم: الخط مرسوم بـ96 بكسل؛ نسبة ارتفاع الحبر تعطي الحجم الحقيقي
    size_px = 96 * crop.shape[0] / r.shape[0]
    size_pt = size_px * 72 / dpi
    return {"font": fam, "bold": bold, "size": round(size_pt * 2) / 2,
            "confidence": round(float(min(1.0, max(0.0, margin * 5))), 2), "score": round(float(best), 3)}


def scanned_lines(page, dpi=300, tessdata=None):
    import pymupdf as fitz
    pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
    gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    out = []
    for L in tesseract_lines(gray, dpi, tessdata):
        x0, y0, x1, y1 = L["box"]
        crop = ink(gray[max(0, y0 - 2):y1 + 2, max(0, x0 - 2):x1 + 2])
        m = None
        model = font_model.load()
        if model is not None and crop is not None and L["conf"] > 30:
            r = model.predict(crop, dpi)
            if r:
                fam, bold, size, conf, top3 = r
                m = {"font": fam, "bold": bold, "size": size, "confidence": conf, "top3": top3}
        elif L["conf"] > 40:
            m = match_line(crop, L["text"], dpi)
        scale = 72 / dpi
        item = {"bbox": [x0 * scale, y0 * scale, x1 * scale, y1 * scale], "text": L["text"], "method": "matched"}
        if m:
            item.update(m)
        out.append(item)
    return out


def page_has_text(page):
    return len(page.get_text("text").strip()) > 20


def detect(pdf_path, pages=None, dpi=300, tessdata=None, force_scan=False):
    """{رقم الصفحة: [أسطر]} — يختار الطريقة لكل صفحة."""
    import pymupdf as fitz
    result = {}
    with fitz.open(pdf_path) as doc:
        for n in pages or range(1, doc.page_count + 1):
            page = doc[n - 1]
            result[n] = scanned_lines(page, dpi, tessdata) if force_scan or not page_has_text(page) else digital_lines(page)
    return result


def dominant(lines, key=lambda l: (l.get("font"), l.get("bold"))):
    """الخط الغالب في مجموعة أسطر (موزون بطول النص)."""
    w = {}
    for l in lines:
        if l.get("font"):
            k = key(l)
            w[k] = w.get(k, 0) + len(l.get("text", ""))
    return max(w, key=w.get) if w else None


if __name__ == "__main__":
    import argparse, json
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf"); ap.add_argument("--pages"); ap.add_argument("--scan", action="store_true")
    ap.add_argument("--tessdata")
    a = ap.parse_args()
    pages = None
    if a.pages:
        s, _, e = a.pages.partition("-"); pages = list(range(int(s), int(e or s) + 1))
    res = detect(a.pdf, pages, tessdata=a.tessdata, force_scan=a.scan)
    for p, lines in res.items():
        for l in lines:
            print(p, l.get("font"), "B" if l.get("bold") else "-", l.get("size"), l.get("confidence"), l["text"][:50])
