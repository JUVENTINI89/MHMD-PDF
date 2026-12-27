# -*- coding: utf-8 -*-
"""نص صفحة السكانر للتحديد والنسخ والبحث: نفس قراءة التحويل (تعديل الميلان، والجدول خلية خلية)، وكل كلمة بمكانها.

قبل 2.9.0 كانت الصفحة كلها تنقرا ككلام عادي: خلايا الجدول تضيع أو تتخربط، والنسخ يطلع ناقص."""
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

import scan_extract as se
import scan_page as sp
import table_ocr
import text_check
import turn
import waraqa_reader

ARABIC = re.compile(r"[\u0621-\u064a]")


def _runs(flags, gap):
    """أماكن الحبر المتصلة (مع دمج الفراغات الأصغر من gap)."""
    idx = np.flatnonzero(flags)
    if not idx.size:
        return []
    cut = np.flatnonzero(np.diff(idx) > gap)
    starts = np.r_[idx[0], idx[cut + 1]]
    ends = np.r_[idx[cut], idx[-1]] + 1
    return [(int(a), int(b)) for a, b in zip(starts, ends)]


def word_spots(ink, count, rtl):
    """أماكن count كلمة في صورة سطر: أكبر الفراغات هي اللي بين الكلمات. None إذا ما انطبقت."""
    runs = _runs(ink.any(axis=0), 1)
    if len(runs) < count or not count:
        return None
    gaps = sorted(range(1, len(runs)), key=lambda i: runs[i - 1][1] - runs[i][0])[:count - 1]
    out, at = [], 0
    for i in sorted(gaps) + [len(runs)]:
        out.append((runs[at][0], runs[i - 1][1]))
        at = i
    return out[::-1] if rtl else out


def cell_lines(cell, ink, x0, y0):
    """أسطر خلية بأماكنها: [{text, px, spots}]."""
    text = (cell.get("text") or "").strip()
    if not text or not ink.any():
        return []
    rows = [r for r in _runs(ink.any(axis=1), 3) if r[1] - r[0] >= 6]
    lines = [t.strip() for t in cell.get("lines") or [] if t.strip()]
    if len(lines) != len(rows) or " ".join(lines).split() != text.split():
        if len(rows) > 1 and len(lines) <= 1:                 # النص سطر واحد والصورة أكثر: صندوق واحد
            lines = [text]
        lines = [text] if len(lines) != len(rows) else lines
        rows = rows if len(lines) == len(rows) else [(rows[0][0], rows[-1][1])] if rows else []
    out = []
    for t, (a, b) in zip(lines, rows):
        band = ink[a:b]
        xs = np.flatnonzero(band.any(axis=0))
        if not xs.size:
            continue
        rtl = bool(ARABIC.search(t))
        spots = word_spots(band, len(t.split()), rtl)
        out.append({"text": " ".join(t.split()), "px": (x0 + int(xs[0]), y0 + a, x0 + int(xs[-1]) + 1, y0 + b),
                    "spots": [(x0 + p, x0 + q) for p, q in spots] if spots else None, "review": bool(cell.get("review"))})
    return out


NUMBER = re.compile(r"\d+(?:[.,/]\d+)*")


def english(gray, cache):
    """كلمات النموذج الإنجليزي (محفوظة من قراءة الشرايح) بمواضعها بالصفحة."""
    out = []
    for a, b in bands(sp.binary_of(gray)) if gray.shape[0] > 1500 else [(0, gray.shape[0])]:
        for psm in (6, 11):
            out += [{**w, "y0": w["y0"] + a, "y1": w["y1"] + a} for w in se.tess_words(gray[a:b], cache, "eng", psm)]
    return out


def close_after_year(gray, lines, cache):
    """«(ص ب 12 -)2025/2026» ← «(ص ب 12 - 2025/2026)»: القوس مرسوم على يسار السنة (النموذج الإنجليزي
    شافه ملتصق فيها «(2025/2026»)، يعني يسكر بعدها."""
    for l in lines:
        m = re.search(r"\(([^()]*\d[^()]*)\)\s?(\d{4}/\d{4})(?!\s*\))", l["text"])
        if not m:
            continue
        x0, y0, x1, y1 = l["px"]
        eng = english(gray, cache)
        if any(w["t"].strip() == "(" + m.group(2) and w["c"] >= 80 and w["y0"] < y1 and w["y1"] > y0 for w in eng):
            l["text"] = l["text"][:m.start()] + f"({m.group(1).rstrip()} {m.group(2)})" + l["text"][m.end():]


def rescue_numbers(gray, lines, cache):
    """رقم طاح من سطرنا («12» في «ص ب 12 – 2025/2026») وقراه القارئ الثاني والنموذج الإنجليزي بنفس المكان:
    ناخذ سطر القارئ الثاني، بشرط كل أرقامه مؤكدة من عندنا أو من الإنجليزي، ونعلّمه للمراجعة."""
    close_after_year(gray, lines, cache)
    todo = [l for l in lines if re.search(r"\d", l["text"]) and ARABIC.search(l["text"]) and not re.search("[A-Za-z]", l["text"])]
    if not todo or not waraqa_reader.active():
        return
    eng = english(gray, cache)
    crops = []
    for l in todo:
        x0, y0, x1, y1 = (int(v) for v in l["px"])
        h = max(4, y1 - y0)
        crops.append(gray[max(0, y0 - h // 5):y1 + h // 5, max(0, x0 - 14):x1 + 14])
    try:
        got = waraqa_reader.reader().recognize(crops, split=False)
    except Exception:
        return
    for l, r in zip(todo, got):
        ours, other = NUMBER.findall(l["text"]), NUMBER.findall(r.text)
        if sorted(ours) == sorted(other) or r.confidence < .9:
            continue
        x0, y0, x1, y1 = l["px"]
        seen = [n for w in eng if w["c"] >= 85 and w["y0"] < y1 and w["y1"] > y0 and w["x0"] >= x0 - 20 and w["x1"] <= x1 + 20
                for n in NUMBER.findall(w["t"])]
        left = list(other)
        for n in ours:
            if n in left:
                left.remove(n)
            else:
                break
        else:
            a, b = len(l["text"].split()), len(r.text.split())
            if left and all(n in seen for n in left) and abs(a - b) <= max(3, a // 3):
                l["text"] = se.clean_text(" ".join(r.text.split()))
                l["review"] = True
                l["words"] = None


def tidy(text):
    """«رقم )1» ← «رقم (1)»."""
    text = re.sub("[\u200e\u200f]", "", text)
    if "(" not in text:
        text = re.sub(r"\s*\)\s*(\d{1,3})$", r" (\1)", text)
    return text


def bands(binary, parts=4):
    """الصفحة شرايح تنقطع بالفراغ بين الأسطر. القراءة شريحة شريحة: نسخ المستخدم ينتظر شريحة، مو صفحة كاملة."""
    H = binary.shape[0]
    blank = np.flatnonzero(binary.mean(axis=1) < .0005)
    cuts = [0]
    for k in range(1, parts):
        want = H * k // parts
        near = blank[np.abs(blank - want) < H // (parts * 2)]
        groups = np.split(near, np.flatnonzero(np.diff(near) > 1) + 1) if near.size else []
        groups = [g for g in groups if len(g) >= 14]              # فراغ حقيقي بين سطرين
        if groups:
            y = int(np.mean(min(groups, key=lambda g: abs(np.mean(g) - want))))
            if y - cuts[-1] > H // (parts * 2):
                cuts.append(y)
    return list(zip(cuts, cuts[1:] + [H]))


def _read(gray, binary, cache):
    for a, b in bands(binary):
        if not binary[a:b].any():
            continue
        for l in se.read_body(gray[a:b], cache / "body"):
            if a:
                l["px"] = (l["px"][0], l["px"][1] + a, l["px"][2], l["px"][3] + a)
                for w in l["words"]:
                    w["y0"], w["y1"] = w["y0"] + a, w["y1"] + a
            yield l


def _body(gray, cache):
    binary, out = sp.binary_of(gray), []
    for l in _read(gray, binary, cache):
        if sp.noise_line(l["text"], l["ocr_conf"]):
            continue
        if sp.correct_line(l, gray, binary, cache):
            l["text"] = se.clean_text(se.line_text(l)[0])
        l = sp.strip_noise_words(l)
        if l["text"]:
            l["text"] = text_check.rejoin(l["text"])
            out.append(l)
    waraqa_reader.improve_lines(gray, out)
    rescue_numbers(gray, out, cache / "body")
    for l in out:
        l["text"] = tidy(l["text"])
    return out, binary


def page(gray, cache):
    """[{text، rect نسب، wb، cell، review}] بترتيب القراءة."""
    cache = Path(cache)
    (cache / "body").mkdir(parents=True, exist_ok=True)
    gray = sp.normalize_uneven_bg(gray)
    H0, W0 = gray.shape
    angle = sp.orientation(gray, cache)
    gray = sp.rotate(gray, angle)
    H, W = gray.shape
    gray, skew = se.deskew(gray)
    back = cv2.invertAffineTransform(cv2.getRotationMatrix2D((W / 2, H / 2), skew, 1)) if skew else None

    def rect(px):
        x0, y0, x1, y1 = px
        if back is not None:                          # نرجع للصفحة قبل تعديل الميلان
            cx, cy = back @ np.array([(x0 + x1) / 2, (y0 + y1) / 2, 1.0])
            w, h = (x1 - x0) / 2, (y1 - y0) / 2
            x0, y0, x1, y1 = cx - w, cy - h, cx + w, cy + h
        return sp._unrotate((x0, y0, x1, y1), angle, W0, H0)

    tables = se.read_tables(gray, cache, 1)
    body, out = gray.copy(), []
    for t in tables:
        body[max(0, t["ys"][0] - 10):t["ys"][-1] + 10, max(0, t["xs"][0] - 10):t["xs"][-1] + 10] = 255
    lines, binary = _body(body, cache)
    parts = []
    for l in lines:
        for s in sp._segments(l) if l.get("words") else [l]:
            item = {"text": s["text"], "rect": rect(s["px"]), "review": bool(l.get("review"))}
            x0, y0, x1, y1 = (int(v) for v in s["px"])
            if not angle:
                rtl = bool(ARABIC.search(s["text"]))
                boxes = (text_check.word_boxes(s["text"], [(w["t"], w["x0"], w["x1"]) for w in s["words"]], rtl)
                         if s.get("words") else word_spots(binary[y0:y1, x0:x1], len(s["text"].split()), rtl))
                if boxes and not s.get("words"):
                    boxes = [(x0 + a, x0 + b) for a, b in boxes]
                if boxes:
                    item["wb"] = [[round(b[0] / W0, 5), round(b[1] / W0, 5)] if b else None for b in boxes]
            parts.append((s["px"][1], -s["px"][2], [item]))
    for n, t in enumerate(tables):
        grid, xs, ys = t["grid"], t["xs"], t["ys"]
        text = " ".join(c["text"] for r in grid for c in r)
        order = list(range(len(xs) - 1))
        if len(ARABIC.findall(text)) >= len(re.findall("[A-Za-z]", text)):
            order.reverse()                            # أول عمود = اليمين
        span = {(r0, c0): (r1, c1) for r0, c0, r1, c1 in t["merges"]}
        items = []
        for r, row in enumerate(grid):
            for col, c in enumerate(order):
                r1, c1 = span.get((r, c), (r, c))
                x0, y0, x1, y1 = xs[c] + 8, ys[r] + 8, xs[c1 + 1] - 8, ys[r1 + 1] - 8
                for q in cell_lines(row[c], binary_crop(gray, x0, y0, x1, y1), x0, y0):
                    item = {"text": tidy(q["text"]), "rect": rect(q["px"]), "cell": [n, r, col], "review": q["review"]}
                    if q["spots"] and not angle and len(item["text"].split()) == len(q["spots"]):
                        item["wb"] = [[round(a / W0, 5), round(b / W0, 5)] for a, b in q["spots"]]
                    items.append(item)
        parts.append((ys[0], 0, items))
    # أسطر متجاورة بنفس الارتفاع تقريباً: من اليمين
    parts.sort(key=lambda p: (round(p[0] / 25), p[1]))
    for _, _, items in parts:
        out += items
    return out


def binary_crop(gray, x0, y0, x1, y1):
    crop = gray[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
    return crop < 150 if crop.size else np.zeros((1, 1), bool)


def warm():
    """النماذج تتحمل قبل أول نسخ."""
    img = np.full((120, 700), 255, np.uint8)
    cv2.putText(img, "2026", (200, 80), cv2.FONT_HERSHEY_SIMPLEX, 2, 0, 4)
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        for lang in ("ara", "eng"):
            se.tess_words(img, d, lang, 7)
        if waraqa_reader.active():
            waraqa_reader.reader().recognize([img], split=False)
    import lexicon
    lexicon.loose_table()
    lexicon.candidates("المطلوية")


def prepare(gray):
    """شغل مرة وحدة للصفحة قبل النسخ: تنظيف الخلفية، وتعديل الميلان، وأماكن الجداول."""
    gray = sp.normalize_uneven_bg(gray)
    flat, skew = se.deskew(gray)
    return {"gray": gray, "flat": flat, "skew": skew, "grids": se.grid_structure(flat, .05)}


def area(ready, rows, cache):
    """نص المحدد بس وهو ينتظره المستخدم: السطر سطر، وخلايا الجدول بينها Tab. يرجّع (النص، فيه شي يحتاج مراجعة)."""
    gray, flat, grids = ready["gray"], ready["flat"], ready["grids"]
    H, W = gray.shape
    cache = Path(cache)
    inside, plain = {}, []
    turned = cv2.getRotationMatrix2D((W / 2, H / 2), ready["skew"], 1) if ready["skew"] else None
    for r in rows:
        x0, y0, x1, y1 = r[0] * W, r[1] * H, r[2] * W, r[3] * H
        if turned is not None:
            cx, cy = turned @ np.array([(x0 + x1) / 2, (y0 + y1) / 2, 1.0])
            x0, x1, y0, y1 = cx - (x1 - x0) / 2, cx + (x1 - x0) / 2, cy - (y1 - y0) / 2, cy + (y1 - y0) / 2
        cy = (y0 + y1) / 2
        n = next((i for i, g in enumerate(grids) if g["ys"][0] <= cy <= g["ys"][-1] and g["xs"][0] - 9 <= (x0 + x1) / 2 <= g["xs"][-1] + 9), None)
        if n is None:
            plain.append(r)
            continue
        g = grids[n]
        for r0, c0, r1, c1 in g["spans"]:
            a, b, c, d = g["xs"][c0], g["ys"][r0], g["xs"][c1 + 1], g["ys"][r1 + 1]
            if min(d, y1) - max(b, y0) > .4 * min(y1 - y0, d - b) and min(c, x1) - max(a, x0) > min(12, .5 * (x1 - x0)):
                inside[(n, r0, c0)] = (a, b, c, d)
    out, doubt = [], False
    if plain:
        got = sp.read_area_lines(gray, plain, cache)
        for l in got:
            out.append((l["y"], tidy(l["text"])))
            doubt |= bool(l.get("review"))
    if inside:
        keys = list(inside)
        crops = [flat[b + 6:d - 6, a + 6:c - 6] for a, b, c, d in (inside[k] for k in keys)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            cells = list(pool.map(turn.keep(lambda c: table_ocr.ocr_cell(c, cache / "cells")), crops))
        cells = [{"text": c["text"], "lines": c["text"].splitlines(), "review": bool(c.get("issues"))} for c in cells]
        waraqa_reader.improve_cells(crops, cells)
        ar = len(ARABIC.findall("".join(c["text"] for c in cells))) >= len(re.findall("[A-Za-z]", "".join(c["text"] for c in cells)))
        lines = {}
        for k, c in zip(keys, cells):
            lines.setdefault(k[:2], []).append((-k[2] if ar else k[2], tidy(" ".join(c["text"].split()))))
            doubt |= bool(c.get("review"))
        for (n, r), cs in lines.items():
            out.append((grids[n]["ys"][r], "\t".join(t for _, t in sorted(cs))))
    out.sort(key=lambda q: q[0])
    return "\n".join(t for _, t in out if t.strip()), doubt
