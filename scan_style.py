# -*- coding: utf-8 -*-
"""MHMD — معرفة خط السطر الممسوح وحجمه وعريضه بالمقارنة المرسومة.

لكل كلمة عربية مقروءة بثقة: نرسمها بكل خط مرشح، نعرف الحجم من عرضها الفعلي في الصورة
(الحجم = العرض المقاس ÷ عرضها المرسوم)، ثم نقارن شكلها المرسوم بشكلها في الصورة.
الخط الأقرب شكلاً في أغلب كلمات السطر هو خط السطر، وحجمه وسيط أحجام كلماته.
كذا يطلع الحجم صحيحاً لأن Word يلف الأسطر بنفس عرض الأصل.
"""

import functools
import re

import cv2
import numpy as np

# (الاسم في Word, عريض؟, أسماء الملفات, هل فيه أرقام لاتينية)
CANDIDATES = [
    ("Sakkal Majalla", False, ["majalla.ttf"]),
    ("Sakkal Majalla", True, ["majallab.ttf"]),
    ("Simplified Arabic", False, ["simpo.ttf"]),
    ("Simplified Arabic", True, ["simpbdo.ttf"]),
    ("Traditional Arabic", False, ["trado.ttf"]),
    ("Traditional Arabic", True, ["tradbdo.ttf"]),
    ("Sultan normal", False, ["sultan normal.ttf"]),
    ("Sultan bold", False, ["sultan bold sultan bold.ttf", "sultan-bold.ttf", "sultan bold.ttf"]),
    ("Arial", False, ["arial.ttf"]),
    ("Arial", True, ["arialbd.ttf"]),
    ("Times New Roman", False, ["times.ttf"]),
    ("Times New Roman", True, ["timesbd.ttf"]),
    ("Tahoma", False, ["tahoma.ttf"]),
    ("Tahoma", True, ["tahomabd.ttf"]),
    ("Andalus", False, ["andlso.ttf"]),
    ("Arabic Typesetting", False, ["arabtype.ttf"]),
]
ARABIC = re.compile(r"^[ء-يـً-ْ]{3,}$")
EM = 96          # حجم الرسم بالبكسل


@functools.lru_cache(maxsize=1)
def candidates():
    import font_detect as fd
    files = fd.font_files()
    out = []
    for fam, bold, names in CANDIDATES:
        path = next((files[n] for n in names if n in files), None)
        if path:
            out.append((fam, bold, str(path)))
    return out


@functools.lru_cache(maxsize=64)
def _font(path):
    from PIL import ImageFont
    return ImageFont.truetype(path, EM, layout_engine=ImageFont.Layout.RAQM)


@functools.lru_cache(maxsize=1)
def metrics():
    """ارتفاع السطر في Word لكل خط (winAscent + winDescent) بنسبة من حجم الخط، كما يحسبه Word."""
    from fontTools.ttLib import TTFont
    out = {}
    for fam, bold, path in candidates():
        try:
            f = TTFont(path, lazy=True, fontNumber=0)
            upm = f["head"].unitsPerEm
            os2 = f["OS/2"]
            out[(fam, bold)] = (os2.usWinAscent / upm, os2.usWinDescent / upm)
        except Exception:
            out[(fam, bold)] = (0.9, 0.3)
    return out


@functools.lru_cache(maxsize=1)
def use_raqm():
    """Pillow يشكّل العربي فقط إذا وُجدت مكتبة FriBiDi (غالباً غير موجودة في ويندوز)."""
    import os
    if os.environ.get("MHMD_NO_RAQM"):
        return False
    try:
        from PIL import features
        return bool(features.check_feature("raqm"))
    except Exception:
        return False


@functools.lru_cache(maxsize=64)
def _hb(path):
    import freetype
    import uharfbuzz as hb
    data = open(path, "rb").read()
    font = hb.Font(hb.Face(data))
    face = freetype.Face(path)
    face.set_pixel_sizes(0, EM)
    font.scale = (EM * 64, EM * 64)
    return font, face


def render_hb(path, word):
    """رسم بتشكيل HarfBuzz ورسم FreeType (يعمل في ويندوز بلا FriBiDi)."""
    import freetype
    import uharfbuzz as hb
    font, face = _hb(path)
    buf = hb.Buffer()
    buf.add_str(word)
    buf.guess_segment_properties()
    hb.shape(font, buf, {})
    pen_x = 0
    glyphs = []
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        glyphs.append((info.codepoint, pen_x + pos.x_offset / 64, pos.y_offset / 64))
        pen_x += pos.x_advance / 64
    width = int(abs(pen_x)) + EM
    height = EM * 3
    canvas = np.zeros((height, width), np.uint8)
    base = EM * 2
    for gid, x, y in glyphs:
        face.load_glyph(gid, freetype.FT_LOAD_RENDER)
        g = face.glyph
        bm = g.bitmap
        if bm.width == 0 or bm.rows == 0:
            continue
        arr = np.array(bm.buffer, np.uint8).reshape(bm.rows, bm.pitch)[:, :bm.width]
        left = int(round(EM / 2 + x + g.bitmap_left))
        top = int(round(base - y - g.bitmap_top))
        if left < 0 or top < 0 or left + bm.width > width or top + bm.rows > height:
            continue
        region = canvas[top:top + bm.rows, left:left + bm.width]
        np.maximum(region, arr, out=region)
    a = canvas > 110
    ys, xs = np.nonzero(a)
    if not len(xs):
        return None
    return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


@functools.lru_cache(maxsize=20000)
def render(path, word):
    """الكلمة مرسومة بحجم EM: صورة حبر مقصوصة (True = حبر)."""
    if not use_raqm():
        try:
            return render_hb(path, word)
        except Exception:
            return None
    from PIL import Image, ImageDraw
    font = _font(path)
    try:
        box = font.getbbox(word, direction="rtl")
    except Exception:
        return None
    w, h = box[2] - box[0] + 8, box[3] - box[1] + 8
    if w <= 8 or h <= 8 or w > 4000:
        return None
    im = Image.new("L", (w, h), 0)
    ImageDraw.Draw(im).text((4 - box[0], 4 - box[1]), word, fill=255, font=font, direction="rtl")
    a = np.asarray(im) > 110
    ys, xs = np.nonzero(a)
    if not len(xs):
        return None
    return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def ink_box(binary):
    ys, xs = np.nonzero(binary)
    if not len(xs):
        return None
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def similarity(a, b):
    """تشابه شكلين بعد توحيد المقاس وسماكة الخط (حبر الطابعة/السكانر يسمّك الخط أو يرققه،
    فنسمّك المرسوم أو نرققه حتى تتساوى كثافة الحبر، ثم نقارن الشكل وحده)."""
    h, w = a.shape
    b = cv2.resize(b.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST)
    target = a.mean()
    kernel = np.ones((3, 3), np.uint8)
    best, best_gap = b, abs(b.mean() - target)
    cur = b
    op = cv2.dilate if b.mean() < target else cv2.erode
    for _ in range(4):
        cur = op(cur, kernel)
        gap = abs(cur.mean() - target)
        if gap >= best_gap or not cur.any():
            break
        best, best_gap = cur, gap
    a = a.astype(np.float32)
    b = best.astype(np.float32)
    k = max(1, int(round(h / 30))) * 2 + 1
    a = cv2.GaussianBlur(a, (k, k), 0)
    b = cv2.GaussianBlur(b, (k, k), 0)
    a -= a.mean()
    b -= b.mean()
    den = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / den) if den else 0.0


def word_samples(binary, words, limit=10):
    """أوضح كلمات السطر العربية: (نص، صورة حبرها)."""
    good = [w for w in words if w.get("c", 0) >= 75 and ARABIC.match(w["t"])]
    good.sort(key=lambda w: -len(w["t"]))
    out = []
    for w in good[:limit]:
        crop = binary[max(0, w["y0"] - 2):w["y1"] + 2, max(0, w["x0"] - 2):w["x1"] + 2]
        box = ink_box(crop)
        if box is None:
            continue
        x0, y0, x1, y1 = box
        ink = crop[y0:y1, x0:x1]
        if ink.shape[1] < 12 or ink.shape[0] < 8:
            continue
        out.append((w["t"].replace("ـ", ""), ink))
    return out


def score_line(samples, dpi):
    """لكل خط مرشح: (متوسط التشابه، الحجم بالنقاط، نسبة الكثافة) أو لا شيء."""
    res = {}
    for fam, bold, path in candidates():
        sims, sizes, dens, heights = [], [], [], []
        for text, ink in samples:
            r = render(path, text)
            if r is None or r.shape[1] < 4:
                continue
            scale = ink.shape[1] / r.shape[1]               # بكسل الصورة لكل بكسل رسم
            sizes.append(EM * scale * 72.0 / dpi)
            heights.append(ink.shape[0] / (r.shape[0] * scale))
            sims.append(similarity(ink, r))
            dens.append(ink.mean() / max(1e-3, cv2.resize(r.astype(np.uint8), (ink.shape[1], ink.shape[0]),
                                                         interpolation=cv2.INTER_NEAREST).mean()))
        if sims:
            hr = float(np.median(heights))
            # الخط الصحيح: الشكل متطابق، والارتفاع نفسه بعد مطابقة العرض
            penalty = abs(np.log(hr)) * 0.6
            # الحجم من الارتفاع (الكشيدة تمط العرض فقط)، والمط = حجم العرض ÷ حجم الارتفاع
            by_h = [s * h for s, h in zip(sizes, heights)]
            # الأصغر من التقديرين: العرض يكبر بالكشيدة فقط، والارتفاع يكبر بانتشار الحبر فقط
            res[(fam, bold)] = {"sim": float(np.mean(sims)) - penalty,
                                "size": float(min(np.median(by_h), np.median(sizes))),
                                "size_w": float(np.median(sizes)), "stretch": 1.0 / max(0.3, hr),
                                "density": float(np.median(dens)), "n": len(sims)}
    return res
