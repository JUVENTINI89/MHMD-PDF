# -*- coding: utf-8 -*-
"""MHMD — بناء صفحة Word من صفحة ممسوحة (سكانر) بأقرب شكل للأصل.

المرحلة الأولى لكل صفحة (analyze):
  1. اتجاه الصفحة (جدول مقلوب 90°) واستقامتها.
  2. الجداول خلية خلية، مع ارتفاع الصفوف ولون الخلفية.
  3. أسطر النص بـTesseract.
  4. الرسوم: الشعار والترويسة والتذييل والتوقيع والختم تُقص من الصورة وتوضع في مكانها
     (بدل قراءتها كحروف عشوائية). سطر الترويسة الصغير بجانب الشعار يُضم للصورة.
  5. خط كل سطر وحجمه وعريضه بالمقارنة المرسومة (scan_style).
المرحلة الثانية للمستند كله (finalize): خط المتن وحجمه موحّدان، ثم تجميع الأسطر في فقرات.
"""

import contextlib
import math
import re
import statistics
from pathlib import Path

import cv2
import numpy as np

import layout
import lexicon as lx
import scan_extract as se
import text_check
import turn
import waraqa_reader
import scan_style as ss

DPI = 300
PX = 72.0 / DPI                      # نقطة لكل بكسل
ARABIC = re.compile(r"[ء-ي]")
import os
DEBUG = bool(os.environ.get("MHMD_DEBUG"))


def cc_stats(img, connectivity=8):
    """connectedComponentsWithStats آمنة: صورة فاضية (خلية بعرض أو ارتفاع صفر) لا تكسر التحويل.
    OpenCV يرفضها بخطأ (‎-215 !img.empty()) أو ينهار."""
    if img is None or img.size == 0 or min(img.shape[:2]) == 0:
        shape = img.shape[:2] if img is not None else (0, 0)
        return 1, np.zeros(shape, np.int32), np.zeros((1, 5), np.int32), np.zeros((1, 2), np.float64)
    return cv2.connectedComponentsWithStats(np.ascontiguousarray(img), None, connectivity)


# ------------------------------------------------------------------ الاتجاه
def orientation(gray, cache):
    """0 أو 90 أو 270: كم درجة نديرها (عكس عقارب الساعة) لتصير الأسطر أفقية ومقروءة."""
    small = cv2.resize(gray, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    ink = (small < 160).astype(np.float32)
    if ink.mean() < 0.003:
        return 0
    # الأسطر الأفقية: مجموع الصفوف يتذبذب بقوة (سطر/فراغ)، والأعمدة أهدأ
    rows = ink.mean(axis=1)
    cols = ink.mean(axis=0)
    ratio = rows.std() / max(1e-6, cols.std())
    if ratio > 0.85:
        return 0
    best, best_conf = 0, -1.0
    h, w = gray.shape
    for angle in (90, 270):
        rot = np.ascontiguousarray(np.rot90(gray, 1 if angle == 90 else 3))
        # منطقة الحبر الفعلية (قد تكون أسطر قليلة قرب طرف الصفحة)
        sm = cv2.resize(rot, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA) < 160
        ys, xs = np.nonzero(sm)
        y0, y1 = int(np.percentile(ys, 2)) * 4, int(np.percentile(ys, 98)) * 4 + 4
        x0, x1 = int(np.percentile(xs, 2)) * 4, int(np.percentile(xs, 98)) * 4 + 4
        crop = rot[y0:min(y1, y0 + 1400), x0:x1]
        words = se.tess_words(crop, Path(cache) / "orient", "ara", 6)
        good = [x["c"] for x in words if len(x["t"]) >= 3 and ARABIC.search(x["t"])]
        conf = (sum(good) / len(good)) * min(1.0, len(good) / 15) if good else 0.0
        if conf > best_conf:
            best, best_conf = angle, conf
    # إذا لم نجد قراءة عربية واضحة في أي اتجاه نترك الصفحة كما هي
    return best if best_conf > 35 else 0


def rotate(img, angle):
    if not angle:
        return img
    return np.ascontiguousarray(np.rot90(img, 1 if angle == 90 else 3))


# ------------------------------------------------------------------ المساعدات

def binary_of(gray):
    t, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return gray < min(t, 200)


def baseline(binary, box):
    """صف خط الكتابة: أكثف صف حبر في النصف السفلي من السطر (الخط العربي يجلس عليه)."""
    x0, y0, x1, y1 = box
    crop = binary[y0:y1, x0:x1]
    if crop.size == 0:
        return y1
    prof = crop.sum(axis=1).astype(np.float32)
    h = len(prof)
    lo = int(h * 0.35)
    if h - lo < 2:
        return y1
    return y0 + lo + int(np.argmax(prof[lo:]))


def stroke_width(binary, box):
    """سماكة الخط بالبكسل: ضعف المساحة ÷ المحيط (لخطوط طويلة رفيعة = عرضها)."""
    x0, y0, x1, y1 = box
    crop = binary[y0:y1, x0:x1].astype(np.uint8)
    area = int(crop.sum())
    if area < 30:
        return 0.0
    contours, _ = cv2.findContours(crop, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    perim = sum(cv2.arcLength(c, True) for c in contours)
    return 2.0 * area / perim if perim else 0.0


def rules(binary, W, H):
    """الخطوط الأفقية والرأسية الطويلة (تسطير، فواصل): قناعها، وقطع الأفقية منها."""
    u8 = binary.astype(np.uint8)
    horiz = cv2.morphologyEx(u8, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, W // 25), 1)))
    vert = cv2.morphologyEx(u8, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(40, H // 30))))
    mask = cv2.dilate(horiz | vert, np.ones((3, 3), np.uint8)) > 0
    segs = []
    count, _, stats, _ = cc_stats(horiz)
    for i in range(1, count):
        x, y, w, h, _ = stats[i]
        if h <= 14:
            segs.append([x, y, x + w, y + h])
    return mask, segs


def known_share(text):
    """نسبة الكلمات الحقيقية (عربية من القاموس، أرقام واضحة، كلمات لاتينية) في السطر."""
    toks = [t for t in re.split(r"\s+", text) if t]
    if not toks:
        return 0.0
    real = 0
    for t in toks:
        c = lx.core(t)
        if (c and len(c[1]) >= 3 and lx.zipf(c[1]) >= 2.5) or (c and len(c[1]) < 3) or re.fullmatch(r"[\d/.,()-]{2,}", t) \
                or re.fullmatch(r"[A-Za-z()]{3,}", t):
            real += 1
    return real / len(toks)


def noise_line(text, conf):
    letters = sum(ch.isalnum() for ch in text)
    words = [w for w in re.split(r"\s+", text) if w]
    tiny = sum(1 for w in words if len(w) <= 1 and not w.isdigit())
    return (letters < 2 or conf < 45 or (len(words) >= 3 and tiny / len(words) > 0.5)
            or letters / max(1, len(text.replace(" ", ""))) < 0.5)


# ------------------------------------------------------------------ الرسوم

def graphics(binary, text_boxes, table_boxes, page_h):
    """مناطق الحبر التي ليست نصاً مقروءاً ولا جدولاً: شعار، ختم، توقيع، شريط التذييل..."""
    mask = binary.copy()
    for x0, y0, x1, y1 in list(text_boxes) + list(table_boxes):
        mask[max(0, y0 - 3):y1 + 3, max(0, x0 - 3):x1 + 3] = False
    mask = mask.astype(np.uint8)
    # إزالة النقط المتفرقة (غبار السكانر)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    grown = cv2.dilate(mask, np.ones((25, 25), np.uint8))
    count, labels, stats, _ = cc_stats(grown)
    out = []
    for i in range(1, count):
        x, y, w, h, _ = stats[i]
        inner = mask[y:y + h, x:x + w][labels[y:y + h, x:x + w] == i]
        ink = int(inner.sum())
        if ink < 250 or (w < 45 and h < 45):
            continue
        if (w > 12 * h and h < 25) or (h > 12 * w and w < 25):
            continue            # خط فاصل رفيع (يرسمه Word كإطار/تسطير لا كصورة)
        out.append([x + 12, y + 12, x + w - 12, y + h - 12])
    return out


def union(a, b):
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def save_crop(color, box, scale, path, holes=()):
    """قص منطقة من الصورة الملونة، والأبيض يصير شفافاً (فلا يغطي ما تحته).
    holes: أسطر نص مقروءة داخل المنطقة تُحذف من الصورة (تُكتب نصاً، فلا تتكرر)."""
    from PIL import Image
    x0, y0, x1, y1 = (int(round(v * scale)) for v in box)
    h, w = color.shape[:2]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    crop = color[y0:y1, x0:x1]
    light = crop.min(axis=2)
    alpha = np.clip((250 - light.astype(np.int16)) * 6, 0, 255).astype(np.uint8)
    for hx0, hy0, hx1, hy1 in holes:
        a0, b0 = int(hx0 * scale) - x0 - 2, int(hy0 * scale) - y0 - 2
        a1, b1 = int(hx1 * scale) - x0 + 2, int(hy1 * scale) - y0 + 2
        alpha[max(0, b0):max(0, b1), max(0, a0):max(0, a1)] = 0
    rgba = np.dstack([crop, alpha])
    Image.fromarray(rgba, "RGBA").save(path, optimize=True)
    return str(path)


# ------------------------------------------------------------------ تصحيح القراءة بالقاموس

def word_ink(binary, w):
    crop = binary[max(0, w["y0"] - 2):w["y1"] + 2, max(0, w["x0"] - 2):w["x1"] + 2]
    box = ss.ink_box(crop)
    if box is None:
        return None
    x0, y0, x1, y1 = box
    return crop[y0:y1, x0:x1]


def shape_score(binary, w, text, font_path):
    ink = word_ink(binary, w)
    if ink is None or ink.shape[1] < 8 or not font_path:
        return 0.0
    r = ss.render(font_path, text)
    return ss.similarity(ink, r) if r is not None else 0.0


def alt_readings(line, gray, binary, cache, which=("dk", "p13", "p7x15")):
    """قراءات أخرى للسطر: بعد إزالة الكشيدة، وبنمطي قراءة آخرين. كلها بإحداثيات الصفحة."""
    ws = line["words"]
    x0, y0 = min(w["x0"] for w in ws), min(w["y0"] for w in ws)
    x1, y1 = max(w["x1"] for w in ws), max(w["y1"] for w in ws)
    pad = 10
    ox, oy = max(0, x0 - pad), max(0, y0 - pad)
    crop = gray[oy:y1 + pad, ox:x1 + pad]
    cbin = binary[oy:y1 + pad, ox:x1 + pad]
    if crop.size == 0:
        return []
    out = []
    keep = dekashida(cbin, max(1.5, stroke_width(binary, (x0, y0, x1, y1))))
    idx = np.nonzero(keep)[0]
    variants = []
    if "dk" in which and len(idx) < crop.shape[1] * 0.97:
        variants.append(("dk", crop[:, keep], idx, 1.0, 7))
    variants += [v for v in (("p13", crop, None, 1.0, 13), ("p7x15", crop, None, 1.5, 7)) if v[0] in which]
    for name, img, cols, scale, psm in variants:
        img = cv2.copyMakeBorder(img, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
        if scale != 1.0:
            img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        got = se.tess_words(img, Path(cache) / "alt", "ara", psm)
        mapped = []
        for g in got:
            gx0, gx1 = int(g["x0"] / scale - 20), int(g["x1"] / scale - 20)
            if cols is not None:
                gx0 = int(cols[min(len(cols) - 1, max(0, gx0))])
                gx1 = int(cols[min(len(cols) - 1, max(0, gx1 - 1))]) + 1
            mapped.append({**g, "x0": gx0 + ox, "x1": gx1 + ox,
                           "y0": int(g["y0"] / scale - 20 + oy), "y1": int(g["y1"] / scale - 20 + oy)})
        out.append(mapped)
    return out


LETTER_REF = {"كاب", "كان", "ڪاب", "كتا", "كابكم", "كانكم", "كتابك"}     # «كتابكم» بخط المجلة يتقرا كذا
BEFORE_REF = {"إلى", "الى", "وإلى", "والى", "على", "وعلى", "لـ", "ل", "بالإشارة", "وبالإشارة", "وإلحاقاً", "وإلحاقا"}


def domain_pass(line):
    """تصحيحات من سياق الكتب الرسمية لكلمات Tesseract يقراها كلمة ثانية صحيحة لغوياً:
    - «نفيد ك/كم» ← «نفيدكم» (أكيد: «نفيد ك» ما تجي بالكتب).
    - «إلى كاب/كان رقم» ← «كتاب رقم»: نعرف إنها «كتاب» من السياق، بس ما نعرف «كم/نا/هم»،
      فما نخمّنها، والسطر يتظلل للمراجعة. يعيد عدد التصحيحات."""
    ws = sorted(line["words"], key=lambda w: -w["x1"])
    fixed = 0
    i = 0
    while i < len(ws):
        w = ws[i]
        c = lx.core(w["t"]) if not w.get("ltr") else None
        nxt = lx.core(ws[i + 1]["t"]) if i + 1 < len(ws) and not ws[i + 1].get("ltr") else None
        if c and nxt and c[1] == "نفيد" and not c[2] and nxt[1] in ("ك", "كم") and not nxt[0]:
            ws[i] = {**w, "t": c[0] + "نفيدكم" + nxt[2], "x0": min(w["x0"], ws[i + 1]["x0"])}
            del ws[i + 1]
            fixed += 1
            continue
        if c and nxt and c[1] in LETTER_REF and nxt[1] == "رقم" and not c[2]:
            prev = lx.core(ws[i - 1]["t"]) if i > 0 and not ws[i - 1].get("ltr") else None
            if c[1] != "كان" or (prev and prev[1] in BEFORE_REF):
                ws[i] = {**w, "t": c[0] + "كتاب", "c": min(w.get("c", 100), 35)}
                line["guess"] = True
                fixed += 1
        i += 1
    if fixed:
        line["words"] = ws
    return fixed


def correct_line(line, gray, binary, cache, font_path=None):
    """تصحيح كلمات السطر النادرة/غير الموجودة: من قراءات أخرى للصورة أولاً، ثم من القاموس.
    يعيد عدد التصحيحات."""
    turn.give_way()
    early = domain_pass(line)
    ws = sorted(line["words"], key=lambda w: -w["x1"])          # ترتيب القراءة (من اليمين)

    def rare(w):
        c = lx.core(w["t"]) if not w.get("ltr") else None
        return bool(c) and len(c[1]) >= 3 and lx.zipf(c[1]) < 2.0
    if not any(rare(w) or (lx.core(w["t"]) and len(lx.core(w["t"])[1]) == 1 and lx.core(w["t"])[1] in "إأ")
               for w in ws):
        return early
    fixed = early
    for stage in (("dk",), ("p13", "p7x15")):          # القراءات الإضافية بالتدريج (توفير وقت)
        alts = alt_readings(line, gray, binary, cache, stage)
        ws, n = _correct_pass(ws, alts)
        fixed += n
        if not any(rare(w) for w in ws):
            break
    if fixed > early:
        line["words"] = ws
    return fixed


def _correct_pass(ws, alts):
    def rare(w):
        c = lx.core(w["t"]) if not w.get("ltr") else None
        return bool(c) and len(c[1]) >= 3 and lx.zipf(c[1]) < 2.0
    fixed = 0
    i = 0
    while i < len(ws):
        w = ws[i]
        parts = lx.core(w["t"]) if not w.get("ltr") else None
        if not parts:
            i += 1
            continue
        lead, word, trail = parts
        z0 = lx.zipf(word) if len(word) >= 3 else 9
        # 1) حرف منفصل أو كلمة مكسورة: دمج مع التالية (يسارها)
        if i + 1 < len(ws) and not ws[i + 1].get("ltr") and not trail:
            nxt = lx.core(ws[i + 1]["t"])
            if nxt and not nxt[0]:
                first = "ا" if word in ("إ", "أ") else word
                merged = first + nxt[1]
                zm = lx.zipf(merged)
                if zm >= 2.0 and (len(word) == 1 or zm > max(z0, lx.zipf(nxt[1])) + 0.5):
                    ws[i] = {**w, "t": lead + merged + nxt[2], "x0": min(w["x0"], ws[i + 1]["x0"]),
                             "c": max(w["c"], ws[i + 1]["c"])}
                    del ws[i + 1]
                    fixed += 1
                    continue
        if len(word) < 3 or z0 >= 2.0:
            i += 1
            continue
        # كلمة واحدة في قراءة أخرى تغطي هذه الكلمة والتي قبلها (التمني + ثاءء = التمنيات،،)
        if i > 0 and not ws[i - 1].get("ltr"):
            span = None
            for alt in alts:
                for a in alt:
                    c = lx.core(a["t"])
                    if c and lx.zipf(c[1]) >= 2.5 and se.overlap(w, a) >= 0.6 and se.overlap(ws[i - 1], a) >= 0.5:
                        prev = lx.core(ws[i - 1]["t"])
                        if prev and len(c[1]) >= len(prev[1]):
                            span = (a, c)
            if span:
                a, c = span
                prev = ws[i - 1]
                ws[i - 1] = {**prev, "t": (lx.core(prev["t"]) or ("", "", ""))[0] + c[1] + (c[2] or trail),
                             "x0": min(prev["x0"], w["x0"]), "c": 80.0}
                del ws[i]
                fixed += 1
                continue
        # 2) نفس الموضع في القراءات الأخرى
        extra = {}
        for alt in alts:
            for a in alt:
                if se.overlap(a, w) >= 0.5 or se.overlap(w, a) >= 0.5:
                    c = lx.core(a["t"])
                    if c and lx.zipf(c[1]) >= 2.0:
                        extra[c[1]] = max(extra.get(c[1], 0.0), 0.8)
        fix = lx.best_fix(word, extra)
        rev = word[::-1]
        if not fix and lx.zipf(rev) >= 3.0:
            fix = (rev, 0.0)                         # كلمة صغيرة مقروءة بالمقلوب («:خيراتلا»)
            lead, trail = trail[::-1], lead[::-1]
        if DEBUG and not fix:
            near = [a["t"] for alt in alts for a in alt if se.overlap(a, w) >= 0.3 or se.overlap(w, a) >= 0.3]
            print(f"   ?? {word} extra={extra} near={near}")
        if fix:
            if DEBUG:
                print(f"   {word} -> {fix[0]} (cost {fix[1]:.1f}{', from image' if fix[0] in extra else ''})")
            # ترقيم ملتصق في القراءة الأخرى (مثل ،،، بعد التمنيات) يؤخذ إن لم يكن عندنا
            if not trail:
                for alt in alts:
                    for a in alt:
                        c = lx.core(a["t"])
                        if c and c[1] == fix[0] and c[2]:
                            trail = c[2]
            ws[i] = {**w, "t": lead + fix[0] + trail, "c": max(w["c"], 80.0)}
            fixed += 1
            # كلمة ضعيفة تالية تقع داخل الكلمة البديلة نفسها في القراءة الأخرى = بقية منها (التمنيا + ثاءء)
            src = [a for alt in alts for a in alt if (lx.core(a["t"]) or ("", ""))[1] == fix[0]]
            while i + 1 < len(ws) and src and ws[i + 1]["c"] < 40 and not ws[i + 1].get("ltr") \
                    and any(se.overlap(ws[i + 1], a) >= 0.6 for a in src):
                del ws[i + 1]
        i += 1
    return ws, fixed


# ------------------------------------------------------------------ الجداول

def table_details(gray, binary, color, table, color_scale):
    """ارتفاع كل صف، وخلفية الخلايا الملونة، وارتفاع حبر سطر النص في كل خلية."""
    xs, ys = table["xs"], table["ys"]
    heights = [(ys[r + 1] - ys[r]) * PX for r in range(len(ys) - 1)]
    fills, inks = {}, []
    for r in range(len(ys) - 1):
        for c in range(len(xs) - 1):
            y0, y1, x0, x1 = ys[r] + 6, ys[r + 1] - 6, xs[c] + 6, xs[c + 1] - 6
            if y1 - y0 < 6 or x1 - x0 < 6:
                continue
            cell = gray[y0:y1, x0:x1]
            bg = cell[cell > np.percentile(cell, 40)]
            if len(bg) and np.median(bg) < 225:
                cy0, cy1 = int(y0 * color_scale), int(y1 * color_scale)
                cx0, cx1 = int(x0 * color_scale), int(x1 * color_scale)
                patch = color[cy0:cy1, cx0:cx1].reshape(-1, 3)
                if len(patch):
                    lum = patch.mean(axis=1)
                    sel = patch[lum >= np.percentile(lum, 50)]
                    rgb = np.median(sel, axis=0).astype(int) if len(sel) else np.median(patch, axis=0).astype(int)
                    fills[(r, c)] = "%02X%02X%02X" % tuple(int(v) for v in rgb)
            prof = binary[y0:y1, x0:x1].sum(axis=1)
            runs, start = [], None
            for i, v in enumerate(prof > 1):
                if v and start is None:
                    start = i
                elif not v and start is not None:
                    runs.append(i - start)
                    start = None
            if start is not None:
                runs.append(len(prof) - start)
            inks += [h for h in runs if h >= 8]
    return heights, fills, inks


# كلمات قصيرة حقيقية لا تُحذف أبداً كضجيج
SHORT_WORDS = {"في", "من", "عن", "مع", "أو", "أم", "لم", "لن", "لا", "قد", "هو", "هي", "و"}


# ------------------------------------------------------------------ الصفحة

def normalize_uneven_bg(gray):
    """تنظيف الإضاءة غير المتساوية والظلال في صور الجوال دون المساس بصفحات السكانر النظيفة."""
    h, w = gray.shape
    if h < 64 or w < 64:
        return gray
    tiles = [float(np.percentile(gray[r * h // 4:(r + 1) * h // 4, c * w // 4:(c + 1) * w // 4], 85))
             for r in range(4) for c in range(4)]
    if min(tiles) >= 225 and (max(tiles) - min(tiles)) <= 22:
        return gray
    small = cv2.resize(gray, (max(32, w // 4), max(32, h // 4)), interpolation=cv2.INTER_AREA)
    k = max(15, min(small.shape[:2]) // 18 | 1)
    bg_small = cv2.morphologyEx(small, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    bg = cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_LINEAR)
    return np.clip((gray.astype(np.float32) / np.maximum(bg.astype(np.float32), 16.0)) * 255.0, 0, 255).astype(np.uint8)


def analyze(mu_page, cache, page_no, img_dir, lock=None, debug_dir=None):
    """تحليل صفحة ممسوحة → بيانات خام (أسطر مع قياساتها، جداول، صور) تُكمّل في finalize."""
    import pymupdf as fitz
    with lock if lock is not None else contextlib.nullcontext():
        pix = mu_page.get_pixmap(dpi=DPI, colorspace=fitz.csGRAY)
        gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
        cpix = mu_page.get_pixmap(dpi=150, colorspace=fitz.csRGB)
        color = np.frombuffer(cpix.samples, dtype=np.uint8).reshape(cpix.height, cpix.width, 3).copy()
        page_w, page_h = mu_page.rect.width, mu_page.rect.height
        del pix, cpix
    cache = Path(cache)
    gray = normalize_uneven_bg(gray)
    angle = orientation(gray, cache)
    gray, color = rotate(gray, angle), rotate(color, angle)
    if angle:
        page_w, page_h = page_h, page_w
    gray, skew = se.deskew(gray)
    if abs(skew) > 0.05:
        h, w = color.shape[:2]
        m = cv2.getRotationMatrix2D((w / 2, h / 2), skew, 1.0)
        color = cv2.warpAffine(color, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255))
    color_scale = color.shape[1] / gray.shape[1]
    binary = binary_of(gray)
    H, W = gray.shape
    rule_mask, rule_segs = rules(binary, W, H)
    clean = binary & ~rule_mask

    tables = se.read_tables(gray, cache, page_no, debug_dir)
    body = gray.copy()
    table_boxes = []
    for t in tables:
        box = [max(0, t["xs"][0] - 10), max(0, t["ys"][0] - 10), t["xs"][-1] + 10, t["ys"][-1] + 10]
        body[box[1]:box[3], box[0]:box[2]] = 255
        table_boxes.append(box)
        t["heights"], t["fills"], t["inks"] = table_details(gray, binary, color, t, color_scale)

    raw = se.read_body(body, cache / "body", keep_noise=True)
    # تصحيح بالقاموس قبل أي شيء (الخط المرجعي للمقارنة: خط المتن الشائع إن وجد)
    ref_font = next((p for f, b, p in ss.candidates() if f == "Sakkal Majalla" and not b), None)
    for l in raw:
        if noise_line(l["text"], l["ocr_conf"]) or not l["words"]:
            continue
        before = l["text"]
        changed = correct_line(l, gray, binary, cache)
        if changed:
            text, rtl = se.line_text(l)
            if DEBUG:
                print("FIX", before, "=>", se.clean_text(text))
            l["text"], l["rtl"] = se.clean_text(text), rtl
    lines = []
    for l in raw:
        l = strip_noise_words(l)
        if not l["text"]:
            continue
        l["text"] = text_check.rejoin(l["text"])       # «ا لبيت»، «ا لانتها ء» ← «البيت»، «الانتهاء»
        ws_sorted = sorted(l["words"], key=lambda w: -w["x1"])
        lh = max(1, l["px"][3] - l["px"][1])
        cuts = [k for k in range(1, len(ws_sorted)) if ws_sorted[k - 1]["x0"] - ws_sorted[k]["x1"] > 3.2 * lh]
        if len(cuts) == 1 and not any(w.get("ltr") for w in ws_sorted):
            k = cuts[0]
            a, _ = se.line_text({"words": ws_sorted[:k]})
            b, _ = se.line_text({"words": ws_sorted[k:]})
            l = {**l, "text": se.clean_text(a) + "\t" + se.clean_text(b)}
        x0, y0, x1, y1 = l["px"]
        text = l["text"]
        noise = noise_line(text, l["ocr_conf"])
        # سطر كل كلماته معروفة بعد التصحيح وقراءته واضحة: لا داعي لتظليله
        words_ok = all(w.get("ltr") or not lx.core(w["t"]) or len(lx.core(w["t"])[1]) < 3
                       or lx.zipf(lx.core(w["t"])[1]) >= 2.0 for w in l["words"])
        review = l["review"] and not (words_ok and l["ocr_conf"] >= 60 and not re.search(r"\d", text))
        if l.get("guess"):                      # كلمة صُححت من سياق الكتب (مثل «كتاب رقم»): تتظلل للمراجعة
            review = True
        if re.search(r"(?:19|20)\d{2}", text) and "رقم" in text:
            years = re.search(r"(?<!\d)((?:19|20)\d{2})\s*[/–-]\s*((?:19|20)\d{2})(?!\d)",text)
            if years and int(years[1])>int(years[2]):
                review = True
            if re.search(r"(?<!\d)(?:19|20)\d{2}\d?(?:19|20)\d{2}(?!\d)",text):
                review = True
        lines.append({"text": text, "rtl": l["rtl"], "px": [x0, y0, x1, y1], "conf": l["ocr_conf"],
                      "review": review, "noise": noise, "words": l["words"],
                      "ink_h": y1 - y0, "base": baseline(clean, (x0, y0, x1, y1)),
                      "stroke": stroke_width(clean, (x0, y0, x1, y1))})
    waraqa_reader.improve_lines(body, lines)           # قارئ ثاني للكلمات (إذا مفعّل)
    # تسطير: خط أفقي تحت السطر مباشرة بعرضه تقريباً
    for l in lines:
        x0, y0, x1, y1 = l["px"]
        for seg in rule_segs:
            if l["base"] <= seg[1] <= y1 + (y1 - y0) * 0.45 and min(x1, seg[2]) - max(x0, seg[0]) >= 0.6 * (x1 - x0):
                l["underline"] = True
                seg.append("used")
                break
    # ارتفاع حبر المتن (للمقارنة): وسيط الأسطر الطويلة السليمة
    good = [l for l in lines if not l["noise"] and len(l["text"]) >= 25]
    body_h = statistics.median([l["ink_h"] for l in good]) if good else 60
    # «سطر» أطول بكثير من أسطر المتن وقراءته غير واثقة = رسم (شعار، ختم) قُرئ حروفاً
    for l in lines:
        if not l["noise"] and l["ink_h"] > 2.2 * body_h and l["conf"] < 80:
            l["noise"] = True
        elif not l["noise"] and l["px"][3] < 0.12 * gray.shape[0] and l["conf"] < 75 and known_share(l["text"]) < 0.6:
            l["noise"] = True              # خانات الترويسة في أعلى الصفحة (تاريخ/إشارة بخط اليد غالباً): تبقى صورة
        elif not l["noise"] and l["conf"] < 72:
            # قراءة ضعيفة بلا أي كلمة حقيقية (لا عربية من القاموس ولا رقم واضح ولا كلمة لاتينية) = ليست نصاً
            toks = [t for t in re.split(r"[\s\t]+", l["text"]) if t]
            real = 0
            for t in toks:
                c = lx.core(t)
                if (c and len(c[1]) >= 3 and lx.zipf(c[1]) >= 2.5) or re.fullmatch(r"[\d/.,()-]{3,}", t) or re.fullmatch(r"[A-Za-z]{3,}", t):
                    real += 1
            if real == 0:
                l["noise"] = True

    # الرسوم الكبيرة (الشعار، شريط التذييل) وما بجانبها من كتابة صغيرة = ترويسة/تذييل صورةً واحدة
    text_boxes = [[w["x0"], w["y0"], w["x1"], w["y1"]] for l in lines if not l["noise"] for w in l["words"]]
    hsv = cv2.cvtColor(color, cv2.COLOR_RGB2HSV)
    colored = ((hsv[..., 1] > 45) & (hsv[..., 2] < 250)).astype(np.uint8)
    colored = cv2.resize(colored, (W, H), interpolation=cv2.INTER_NEAREST) > 0
    blobs = graphics(clean | colored, text_boxes, table_boxes, gray.shape[0])
    # بقايا حروف (نقاط، أطراف حروف خارج صندوق الكلمة) داخل شريط سطر نص = ليست رسماً
    def residue(b):
        for l in lines:
            if l["noise"]:
                continue
            x0, y0, x1, y1 = l["px"]
            if b[1] >= y0 - 25 and b[3] <= y1 + 25 and b[0] < x1 + 20 and b[2] > x0 - 20 and (b[3] - b[1]) < 1.6 * (y1 - y0):
                return True
        return False
    blobs = [b for b in blobs if not residue(b)]
    anchors = [b for b in blobs if (b[3] - b[1]) >= 0.045 * H or (b[2] - b[0]) >= 0.4 * W]
    groups = [list(a) for a in anchors]
    for l in lines:
        if l["noise"]:
            continue
        x0, y0, x1, y1 = l["px"]
        small = (y1 - y0) < body_h * 0.85 or l["conf"] < 75
        for g, a in zip(groups, anchors):
            ah = a[3] - a[1]
            band = (a[1] - 0.25 * ah if a[1] > 0.2 * H else 0, a[3] + 1.5 * max(ah, 0.03 * H))
            edge = a[1] < 0.3 * H or a[3] > 0.82 * H           # الترويسة أعلى الصفحة والتذييل أسفلها
            beside = a[1] < 0.2 * H and y1 <= a[3] + 10 and y0 < 0.15 * H   # بجانب الشعار في أعلى الصفحة (التاريخ/الإشارة)
            if beside or (edge and small and y0 >= band[0] and y1 <= band[1]):
                l["absorbed"] = True
                g[:] = union(g, l["px"])
                break
    # الكتل المتداخلة بعد الضم تُدمج
    merged = True
    while merged:
        merged = False
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                a, b = groups[i], groups[j]
                if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
                    groups[i] = union(a, b)
                    del groups[j]
                    merged = True
                    break
            if merged:
                break
    # رسوم أخرى (توقيع، ختم) خارج مجموعات الترويسة
    for seg in rule_segs:
        if "used" in seg or any(seg[0] >= t[0] and seg[2] <= t[2] and seg[1] >= t[1] and seg[3] <= t[3] for t in table_boxes):
            continue
        if seg[2] - seg[0] >= 0.08 * W:
            blobs.append([seg[0], seg[1] - 2, seg[2], seg[3] + 2])
    others = [b for b in blobs if not any(b[0] >= g[0] - 5 and b[2] <= g[2] + 5 and b[1] >= g[1] - 5 and b[3] <= g[3] + 5
                                         for g in groups)]
    images = []
    img_dir = Path(img_dir)
    img_dir.mkdir(parents=True, exist_ok=True)
    for k, box in enumerate(groups + others, 1):
        pad = 6
        box = [max(0, box[0] - pad), max(0, box[1] - pad), min(W, box[2] + pad), min(H, box[3] + pad)]
        holes = [l["px"] for l in lines if not l["noise"] and not l.get("absorbed")
                 and l["px"][0] >= box[0] and l["px"][2] <= box[2] and l["px"][1] >= box[1] and l["px"][3] <= box[3]]
        path = save_crop(color, box, color_scale, img_dir / f"p{page_no}_g{k}.png", holes)
        if path:
            images.append({"bbox": [round(v * PX, 2) for v in box], "path": path})

    # نمط كل سطر
    for l in lines:
        if l["noise"] or l.get("absorbed"):
            continue
        samples = ss.word_samples(binary, l["words"])
        l["scores"] = ss.score_line(samples, DPI) if samples else {}
    return {"page": page_no, "width": page_w, "height": page_h, "rotated": angle, "skew": round(skew, 2),
            "lines": [{k: v for k, v in l.items() if k != "words"} for l in lines],
            "tables": tables, "images": images, "body_h": body_h}


# ------------------------------------------------------------------ المستند

WORD_SIZES = [x / 2 for x in range(14, 73)]          # 7 → 36 بأنصاف النقاط


def finalize(pages, default_font="Sakkal Majalla"):
    """بيانات خام لكل الصفحات → كتل جاهزة لـ Word. يعيد {font, size} للمتن."""
    lines = [l for p in pages for l in p["lines"] if not l["noise"] and not l.get("absorbed")]
    # 1) خط المتن: الأعلى تشابهاً في الأسطر الطويلة غير العريضة
    votes = {}
    for l in lines:
        sc = l.get("scores") or {}
        if not sc or len(l["text"]) < 20:
            continue
        best = max(sc.items(), key=lambda kv: kv[1]["sim"])
        fam = best[0][0]
        votes[fam] = votes.get(fam, 0) + len(l["text"]) * max(0.0, best[1]["sim"])
    body_font = max(votes, key=votes.get) if votes else default_font
    # 2) سماكة الخط نسبةً لحجمه (الحجم من عرض الكلمات بخط المتن)
    def raw_size(l):
        sc = l.get("scores") or {}
        v = sc.get((body_font, False))
        return v["size"] if v else l["ink_h"] * PX / 1.25
    for l in lines:
        l["weight"] = l["stroke"] * PX / max(1.0, raw_size(l)) if l.get("stroke") else 0
    ws = [l["weight"] for l in lines if l["weight"] and len(l["text"]) >= 25]
    body_weight = statistics.median(ws) if ws else 0.08
    # 3) لكل سطر: عريض؟ حجمه؟ خطه؟
    sizes = []
    for l in lines:
        sc = l.get("scores") or {}
        bold = l["weight"] > body_weight * 1.3 and len(l["text"]) <= 160
        key = (body_font, bold)
        fam = body_font
        if bold:
            # خط آخر للعناوين فقط إن تفوّق بوضوح
            alt = [(k, v) for k, v in sc.items() if (k[1] or "bold" in k[0].lower()) and k[0] != body_font]
            own = sc.get((body_font, True)) or sc.get((body_font, False))
            if alt and own:
                k, v = max(alt, key=lambda kv: kv[1]["sim"])
                if v["sim"] > own["sim"] + 0.08:
                    fam, key = k[0], k
        info = sc.get(key) or sc.get((fam, not bold)) or sc.get((body_font, False))
        if info:
            size = info["size"] * 0.97         # انتشار حبر الطباعة/السكانر يكبّر القياس قليلاً (مقارنة بالأصل الرقمي)
        else:      # لا كلمات عربية واضحة: من ارتفاع الحبر قياساً على المتن
            size = None
        l["font"], l["bold"], l["est"] = fam, bold, size
        l["stretch"] = (info or {}).get("stretch", 1.0)
        if size and not bold and len(l["text"]) >= 25:
            sizes.append(size)
    body_size = statistics.median(sizes) if sizes else 14.0
    body_size = min(WORD_SIZES, key=lambda z: abs(z - body_size))
    ink_per_size = statistics.median([l["ink_h"] * PX / l["est"] for l in lines
                                      if l.get("est") and not l["bold"] and len(l["text"]) >= 25] or [1.25])
    asc, desc = ss.metrics().get((body_font, False), (0.9, 0.35))
    for l in lines:
        est = l["est"] or (l["ink_h"] * PX / ink_per_size)
        # الحجم القريب من المتن = المتن (فرق القياس لا يغيّر شكل الكتاب)
        if abs(est - body_size) <= body_size * 0.09:
            est = body_size
        l["size"] = min(WORD_SIZES, key=lambda z: abs(z - est))
    # 4) الأسطر → فقرات لكل صفحة
    out = []
    for p in pages:
        items = []
        plines = []
        for l in p["lines"]:
            if l["noise"] or l.get("absorbed"):
                continue
            x0, y0, x1, y1 = l["px"]
            fa, fd = ss.metrics().get((l["font"], l["bold"]), (asc, desc))
            base = l["base"] * PX
            plines.append({"text": l["text"], "rtl": l["rtl"], "x0": x0 * PX, "x1": x1 * PX,
                           "top": base - fa * l["size"], "bottom": base + fd * l["size"],
                           "size": l["size"], "font": l["font"], "bold": l["bold"], "method": "embedded",
                           "confidence": 0.9, "review": l["review"], "underline": bool(l.get("underline")),
                           "base": base, "stretch": l.get("stretch", 1.0)})
        for b in layout.assemble(plines, p["width"]):
            b["style"]["method"] = "ocr"
            mine = [x for x in plines if b["bbox"][1] - 0.5 <= x["top"] <= b["bbox"][3] + 0.5
                    and x["x0"] >= b["bbox"][0] - 0.5 and x["x1"] <= b["bbox"][2] + 0.5]
            if mine:
                b["base"] = round(min(x["base"] for x in mine), 2)
                b["style"]["underline"] = all(x["underline"] for x in mine)
                b["line_count"] = len(mine)
                full = [x["stretch"] for x in mine[:-1]] if len(mine) > 1 else []
                if b.get("align") == "both" and full and statistics.median(full) > 1.12:
                    b["kashida"] = "high" if statistics.median(full) > 1.3 else "medium"
            items.append((b["bbox"][1], b))
        reviews = []
        for index, t in enumerate(p["tables"], 1):
            items.append((t["ys"][0] * PX, table_block(t, index, body_font, body_size, ink_per_size)))
            reviews += t["reviews"]
        items.sort(key=lambda x: x[0])
        blocks = [b for _, b in items]
        for b in blocks:
            if b["type"] != "table" and b.get("review"):
                reviews.append({"page": p["page"], "text": b["text"][:120], "issues": ["uncertain_line"]})
        out.append({"page": p["page"], "method": "ocr", "blocks": blocks, "width": p["width"],
                    "height": p["height"], "reviews": reviews, "images": p["images"],
                    "rotated": p["rotated"], "deskew": p["skew"]})
    return out, {"font": body_font, "size": body_size}


def table_block(t, index, body_font, body_size, ink_per_size):
    cols = len(t["xs"]) - 1
    rtl = True
    rows = [list(reversed(r)) for r in t["grid"]]
    merges = [(r0, cols - 1 - c1, r1, cols - 1 - c0) for r0, c0, r1, c1 in t["merges"]]
    widths = [(t["xs"][i + 1] - t["xs"][i]) * PX for i in range(cols)][::-1]
    fills = {(r, cols - 1 - c): v for (r, c), v in t.get("fills", {}).items()}
    for (r, c), v in fills.items():
        if r < len(rows) and c < cols:
            rows[r][c]["fill"] = v
    inks = t.get("inks") or []
    size = body_size * 0.85
    if inks:
        est = statistics.median(inks) * PX / ink_per_size
        size = min(WORD_SIZES, key=lambda z: abs(z - est))
    header = 1 if len(rows) > 1 else 0
    for r0, _, r1, _ in merges:              # خلية عنوان ممتدة على صفين = العنوان صفان
        if r0 == 0 and r1 + 1 < len(rows):
            header = max(header, r1 + 1)
    return {"type": "table", "index": index, "columns": cols, "rtl": rtl,
            "header_rows": header, "merges": [list(m) for m in merges], "rows": rows,
            "widths": widths, "heights": t.get("heights"), "scan": True,
            "bbox": [t["xs"][0] * PX, t["ys"][0] * PX, t["xs"][-1] * PX, t["ys"][-1] * PX],
            "style": {"font": body_font, "bold": False, "size": size, "method": "ocr", "confidence": 0.5,
                      "lines": 0, "chars": 0}}


# ------------------------------------------------------------------ إزالة الكشيدة

def dekashida(crop_bin, stroke):
    """يقصّر خطوط الكشيدة (التطويل) في صورة سطر: أعمدة حبرها كله شريط رفيع على خط الكتابة،
    ومتتالية لمسافة طويلة، تُحذف إلا القليل. يعيد قائمة الأعمدة المحتفظ بها."""
    h, w = crop_bin.shape
    prof = crop_bin.sum(axis=1).astype(np.float32)
    lo = int(h * 0.3)
    base = lo + int(np.argmax(prof[lo:])) if h - lo > 2 else h // 2
    band = max(2, int(round(stroke * 1.1)))
    top, bot = max(0, base - band - 1), min(h, base + band + 2)
    outside = crop_bin[:top].any(axis=0) | crop_bin[bot:].any(axis=0)
    inside = crop_bin[top:bot].any(axis=0)
    thin = inside & ~outside
    keep = np.ones(w, bool)
    limit = max(4, int(stroke * 2.2))
    i = 0
    while i < w:
        if thin[i]:
            j = i
            while j < w and thin[j]:
                j += 1
            if j - i > limit:
                keep[i + limit // 2:j - limit // 2] = False
            i = j
        else:
            i += 1
    return keep


# ------------------------------------------------------------------ نص للبحث

def strip_noise_words(l):
    """كلمات ضجيج في السطر (خربشة توقيع على الطرف، نقطة حبر «ض» في الوسط) تُحذف من النص."""
    words = l.get("words") or []
    if not words:
        return l
    lh = max(1, l["px"][3] - l["px"][1])
    leftmost = min(words, key=lambda w: w["x0"])
    rightmost = max(words, key=lambda w: w["x1"])

    def noise(w):
        t = w["t"].strip()
        if t in SHORT_WORDS or not ARABIC.search(t) or len(t) > 2:
            return False
        if not (w.get("c", 100) < 40 or (w["x1"] - w["x0"]) < 0.2 * lh):
            return False
        # على الطرف: حرفان يكفي. في وسط السطر: حرف منفرد فقط
        return w is leftmost or w is rightmost or (len(t) == 1 and t != "و")
    kept = [w for w in words if not noise(w)]
    if kept and len(kept) < len(words):
        text, rtl = se.line_text({"words": kept})
        l = {**l, "words": kept, "text": se.clean_text(text), "rtl": rtl,
             "px": (min(w["x0"] for w in kept), min(w["y0"] for w in kept),
                    max(w["x1"] for w in kept), max(w["y1"] for w in kept))}
    return l


def _search_body(gray, cache):
    """أسطر صفحة ممسوحة بعد التنظيف، مع زاوية التدوير وأبعاد الصورة الأصلية (لإرجاع المواضع للصفحة)."""
    cache = Path(cache)
    (cache / "body").mkdir(parents=True, exist_ok=True)
    gray = normalize_uneven_bg(gray)
    H0, W0 = gray.shape
    angle = orientation(gray, cache)
    gray = rotate(gray, angle)
    binary = binary_of(gray)
    out = []
    for l in se.read_body(gray, cache / "body"):
        if noise_line(l["text"], l["ocr_conf"]):
            continue
        if correct_line(l, gray, binary, cache):
            text, _ = se.line_text(l)
            l["text"] = se.clean_text(text)
        l = strip_noise_words(l)
        if l["text"]:
            l["text"] = text_check.rejoin(l["text"])
            out.append(l)
    waraqa_reader.improve_lines(gray, out)
    return out, angle, W0, H0


def _unrotate(box, angle, W0, H0):
    """مستطيل بالبكسل من الصورة المدارة ← نسب من الصفحة الأصلية."""
    x0, y0, x1, y1 = box
    if angle == 90:          # np.rot90 مرة: (x, y) الأصلية → (y, W-1-x)
        x0, y0, x1, y1 = W0 - y1, x0, W0 - y0, x1
    elif angle == 270:       # ثلاث مرات: (x, y) → (H-1-y, x)
        x0, y0, x1, y1 = y0, H0 - x1, y1, H0 - x0
    return [round(x0 / W0, 4), round(y0 / H0, 4), round(x1 / W0, 4), round(y1 / H0, 4)]


def _segments(l):
    """أجزاء سطر السكانر المفصولة بفراغ كبير (أعمدة جدول، «مادة (10) … 3-10 الدفعات»): كل جزء بمكانه،
    عشان طبقة التحديد ما تمدد سطر واحد فوق أعمدة الجدول فيزيح التحديد عن الكلام."""
    ws = sorted(l.get("words") or [], key=lambda w: w["x0"])
    if len(ws) < 2:
        return [l]
    heights = sorted(w["y1"] - w["y0"] for w in ws)
    limit = 2.2 * max(heights[len(heights) // 2], 8)
    groups, cur = [], [ws[0]]
    for w in ws[1:]:
        if w["x0"] - max(k["x1"] for k in cur) > limit:
            groups.append(cur)
            cur = []
        cur.append(w)
    groups.append(cur)
    if len(groups) == 1:
        return [l]
    out = []
    for g in reversed(groups):                       # من اليمين لليسار (ترتيب القراءة)
        part = dict(l, words=g)
        text, _ = se.line_text(part)
        text = text_check.rejoin(se.clean_text(text))
        if text:
            part["text"] = text
            part["px"] = (min(w["x0"] for w in g), min(w["y0"] for w in g), max(w["x1"] for w in g), max(w["y1"] for w in g))
            out.append(part)
    return out or [l]


QUICK_DPI = 110


def quick_boxes(gray):
    """أماكن الكلمات من شكلها بدون قراءة (أجزاء من الثانية)، عشان التحديد يشتغل فوراً قبل الـ OCR.
    gray بدقة QUICK_DPI. يرجّع أسطر من فوق لتحت: [[x0، y0، x1، y1] نسب، والكلمات من اليمين]."""
    H, W = gray.shape
    binary = binary_of(normalize_uneven_bg(gray))
    k = lambda w, h: cv2.getStructuringElement(cv2.MORPH_RECT, (max(1, int(w)), max(1, int(h))))
    u8 = binary.astype(np.uint8)
    # خطوط الجداول والتسطير بس: التطويل («الموضـــوع») خط أفقي بعد، فالحد أطول منه
    lines = cv2.morphologyEx(u8, cv2.MORPH_OPEN, k(W / 9, 1)) | cv2.morphologyEx(u8, cv2.MORPH_OPEN, k(1, H / 22))
    ink = u8 & (cv2.dilate(lines, np.ones((3, 3), np.uint8)) == 0)
    ink = ink.astype(np.uint8)
    count, _, stats, _ = cc_stats(ink)
    tall = sorted(h for x, y, w, h, a in stats[1:count] if 5 <= h <= 40 and w >= 3)
    if not tall:
        return []
    size = tall[int(len(tall) * .7)]                         # ارتفاع الحرف تقريباً
    # الأسطر: دمج أفقي عريض؛ الكلمات: دمج بقدر الفراغ بين الحروف
    word = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, k(size * .32, size * .7))
    count, _, stats, _ = cc_stats(word)
    boxes = [[x, y, x + w, y + h] for x, y, w, h, a in stats[1:count]
             if h <= size * 3.5 and w * h > 12 and not (w > W * .5 and h > size * 2.5)]
    big = sorted((b for b in boxes if b[3] - b[1] >= size * .55), key=lambda b: (b[1] + b[3]) / 2)
    small = [b for b in boxes if b[3] - b[1] < size * .55]
    rows = []
    for b in big:
        cy = (b[1] + b[3]) / 2
        best = None
        for r in rows[-4:]:
            if abs(cy - r["cy"]) < size * .6:
                best = r
        if best is None:
            rows.append({"cy": cy, "b": [b]})
        else:
            best["b"].append(b)
            best["cy"] = sum((q[1] + q[3]) / 2 for q in best["b"]) / len(best["b"])
    for b in small:                                          # نقط وتشكيل وشرطات: لأقرب سطر
        cy = (b[1] + b[3]) / 2
        r = min(rows, key=lambda r: abs(r["cy"] - cy), default=None)
        if r is not None and abs(r["cy"] - cy) < size * 1.1:
            r["b"].append(b)
    out = []
    for r in rows:
        words = []
        for b in sorted(r["b"], key=lambda b: b[0]):
            if words and b[0] - words[-1][2] < size * .18:
                w = words[-1]
                w[1], w[2], w[3] = min(w[1], b[1]), max(w[2], b[2]), max(w[3], b[3])
            else:
                words.append(list(b))
        full = []
        for w in words:                                      # فاصلة أو نقطة لحالها: مع الكلمة اللي جنبها (يمينها)
            tiny = w[3] - w[1] < size * .45 and w[2] - w[0] < size * .45
            w.append(tiny)
        for i, w in enumerate(words):
            if not w[4]:
                full.append(w)
        for w in words:
            if w[4] and full:
                q = min(full, key=lambda q: max(q[0] - w[2], w[0] - q[2], 0))
                if max(q[0] - w[2], w[0] - q[2], 0) < size * .6:
                    q[0], q[1], q[2], q[3] = min(q[0], w[0]), min(q[1], w[1]), max(q[2], w[2]), max(q[3], w[3])
        words = full
        if not words:
            continue
        y0, y1 = min(w[1] for w in words), max(w[3] for w in words)
        out.append({"rect": [words[0][0] / W, y0 / H, words[-1][2] / W, y1 / H],
                    "words": [[w[0] / W, w[2] / W] for w in reversed(words)]})
    return sorted(out, key=lambda l: l["rect"][1])


def read_area(gray, rows, cache):
    """نص المحدد (انظر read_area_lines)."""
    return "\n".join(l["text"] for l in read_area_lines(gray, rows, cache))


def read_area_lines(gray, rows, cache):
    """يقرأ المحدد بس (rows: [[x0، y0، x1، y1] نسب]) بنفس محرك الصفحة: باقي الصفحة يتبيّض وينقص."""
    H, W = gray.shape
    gray = normalize_uneven_bg(gray)
    page = np.full_like(gray, 255)
    top, bottom = H, 0
    for x0, y0, x1, y1 in rows:
        h = (y1 - y0) * H
        a, b = max(0, int(y0 * H - h * .12)), min(H, int(y1 * H + h * .12) + 1)
        c, d = max(0, int(x0 * W - 5)), min(W, int(x1 * W + 5) + 1)
        page[a:b, c:d] = gray[a:b, c:d]
        top, bottom = min(top, a), max(bottom, b)
    if bottom <= top:
        return []
    crop = page[max(0, top - 60):min(H, bottom + 60)]
    cache = Path(cache)
    (cache / "body").mkdir(parents=True, exist_ok=True)
    binary, out = binary_of(crop), []
    for l in se.read_body(crop, cache / "body"):
        if correct_line(l, crop, binary, cache):
            l["text"] = se.clean_text(se.line_text(l)[0])
        if l["text"]:
            l["text"] = text_check.rejoin(l["text"])
            out.append(l)
    waraqa_reader.improve_lines(crop, out)
    import scan_layer
    scan_layer.rescue_numbers(crop, out, cache / "body")
    for l in out:
        l["y"] = l["px"][1] + max(0, top - 60)
    return out


def search_lines_from_gray(gray, cache, segments=False):
    """أسطر صفحة ممسوحة للبحث من مصفوفة رمادية جاهزة (تعمل بأمان في عدة خيوط).
    segments: كل جزء من السطر المفصول بفراغ كبير بمكانه (لطبقة التحديد)."""
    lines, angle, W0, H0 = _search_body(gray, cache)
    if segments:
        lines = [part for l in lines for part in _segments(l)]
    out = []
    for l in lines:
        item = {"text": l["text"], "rect": _unrotate(l["px"], angle, W0, H0)}
        if segments and not angle and l.get("words"):
            rtl = bool(re.search(r"[\u0600-\u06ff]", l["text"]))
            boxes = text_check.word_boxes(l["text"], [(w["t"], w["x0"], w["x1"]) for w in l["words"]], rtl)
            item["wb"] = [[round(b[0] / W0, 5), round(b[1] / W0, 5)] if b else None for b in boxes]
        out.append(item)
    return out


def search_words_from_gray(gray, cache):
    """كلمات صفحة ممسوحة بمواضعها (نسب من الصفحة) للإخفاء النهائي: [{text, rect, line, n}].
    الكلمات بترتيب القراءة داخل السطر (من اليمين)."""
    lines, angle, W0, H0 = _search_body(gray, cache)
    out = []
    for li, l in enumerate(lines):
        for n, w in enumerate(sorted(l.get("words") or [], key=lambda w: -w["x1"])):
            text = se.clean_text(w["t"])
            if text:
                out.append({"text": text, "rect": _unrotate((w["x0"], w["y0"], w["x1"], w["y1"]), angle, W0, H0),
                            "line": li, "n": n})
    return out


def search_lines(mu_page, cache, lock=None):
    """أسطر صفحة ممسوحة للبحث: [{text, rect}] والمستطيل نسب من الصفحة (بلا تدوير العرض)."""
    import pymupdf as fitz
    with lock if lock is not None else contextlib.nullcontext():
        pix = mu_page.get_pixmap(dpi=DPI, colorspace=fitz.csGRAY)
        gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
        del pix
    return search_lines_from_gray(gray, cache)
