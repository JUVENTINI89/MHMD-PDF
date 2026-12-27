# -*- coding: utf-8 -*-
"""MHMD — قراءة الصفحات الممسوحة (سكانر) بـTesseract.

ما تغيّر عن الإصدارات السابقة:
- المتن يُقرأ بالنموذج العربي وحده. الخلط «عربي+إنجليزي» كان يحوّل كلمات عربية إلى حروف
  إنجليزية عشوائية (CFA, XE dls ...).
- الأرقام والتواريخ والمبالغ والرموز الإنجليزية (cm) تُقرأ بقراءة ثانية مستقلة من نفس
  الصورة، ولا تُعتمد إلا إذا اتفقت قراءتان؛ وإلا يُعلَّم السطر للمراجعة.
- الصفحة تُعدَّل استقامتها قبل القراءة، والجداول تُقرأ خلية خلية (table_ocr).
- لا يُصحَّح أي رقم بالتخمين.
"""

import contextlib
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

import bidi_text as bt
import layout
import table_ocr
import tess_api
import turn

DPI = 300
REREAD_BELOW = 82
TESSDATA = Path(__file__).resolve().parent / "tessdata"
NUMBER = re.compile(r"\(?[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?\)?|\(?\d{1,4}(?:[/\-.]\d{1,4}){1,3}\)?")
GLUED = re.compile(r"\d{1,4}(?:[/\-.]\d{1,4}){1,3}|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9\-/.]{0,14}")
ARABIC = re.compile(r"[ء-ي]")
# أخطاء قراءة معروفة لكلمات شائعة في الكتب الرسمية — كلمة كاملة فقط
COMMON = {
    "الاستميضاح": "الاستيضاح",
    "الاسمتيضاح": "الاستيضاح", "المطلوية": "المطلوبة", "مواصنات": "مواصفات", "المواصطفات": "المواصفات",
    "الأفضبلية": "الأفضلية", "المننج": "المنتج", "صبفحة": "صفحة", "صفبحة": "صفحة", "بتاربخ": "بتاريخ",
}


def tesseract_exe():
    exe = os.environ.get("MHMD_TESSERACT_PATH") or shutil.which("tesseract")
    if not exe:
        raise RuntimeError("Tesseract غير مثبت")
    return exe


def tess_words(gray, cache, lang="ara", psm=6):
    """كلمات Tesseract مع صناديقها وثقتها. النتيجة تُحفظ ببصمة الصورة فلا تُعاد القراءة."""
    if gray.size == 0:
        return []
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(gray.tobytes() + f"{gray.shape}:{lang}:{psm}:v1".encode()).hexdigest()
    hit = cache / (key + ".words.json")
    if hit.exists():
        try:
            return json.loads(hit.read_text(encoding="utf-8"))
        except Exception:
            pass
    turn.give_way()                                  # نسخ المستخدم يمشي قبل قراءة الخلفية
    exe = tesseract_exe()
    res = tess_api.recognize(
        gray, TESSDATA, lang=lang, psm=psm, dpi=DPI,
        preserve_interword_spaces=True, want_text=False, exe_path=exe,
    )
    if res is not None:
        tsv_text = res["tsv"]
    else:
        ok, buf = cv2.imencode(".bmp", gray)
        if not ok:
            raise RuntimeError(f"imencode failed shape={gray.shape} dtype={gray.dtype}")
        cmd = [exe, "stdin", "stdout", "--tessdata-dir", str(TESSDATA), "-l", lang,
               "--psm", str(psm), "--dpi", str(DPI), "-c", "tessedit_create_tsv=1",
               "-c", "preserve_interword_spaces=1"]
        r = subprocess.run(cmd, input=buf.tobytes(), capture_output=True, timeout=600,
                           env={**os.environ, "OMP_THREAD_LIMIT": "1"},
                           creationflags=0x08000000 if os.name == "nt" else 0)
        if r.returncode:
            raise RuntimeError(f"Tesseract {gray.shape}: " + r.stderr.decode("utf-8", "replace")[-400:])
        tsv_text = r.stdout.decode("utf-8", "replace")
    words = []
    for row in csv.DictReader(io.StringIO(tsv_text), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row.get("level") == "5" and (row.get("text") or "").strip():
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            words.append({"t": row["text"].strip(), "c": float(row["conf"]), "x0": x, "y0": y, "x1": x + w, "y1": y + h,
                          "line": f"{row['block_num']}.{row['par_num']}.{row['line_num']}"})
    hit.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    return words


def deskew(gray):
    """يعدّل ميل المسح (حتى ±5°). يعيد الصورة والزاوية."""
    small = cv2.resize(gray, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    ink = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    if ink.mean() < 0.5:
        return gray, 0.0
    h, w = ink.shape

    def score(angle):
        m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
        rows = cv2.warpAffine(ink, m, (w, h), flags=cv2.INTER_NEAREST).sum(axis=1, dtype=np.float64)
        return float(((rows[1:] - rows[:-1]) ** 2).sum())

    best = max(np.arange(-5, 5.01, 0.5), key=score)
    best = max(np.arange(best - 0.5, best + 0.51, 0.1), key=score)
    if abs(best) < 0.15:
        return gray, 0.0
    H, W = gray.shape
    m = cv2.getRotationMatrix2D((W / 2, H / 2), float(best), 1)
    return cv2.warpAffine(gray, m, (W, H), flags=cv2.INTER_CUBIC, borderValue=255), float(best)


def group_word_lines(words):
    lines = {}
    for w in words:
        lines.setdefault(w["line"], []).append(w)
    out = []
    for ws in sorted(lines.values(), key=lambda ws: min(w["y0"] for w in ws)):
        cur = {"words": ws, "x0": min(w["x0"] for w in ws), "x1": max(w["x1"] for w in ws),
               "y0": min(w["y0"] for w in ws), "y1": max(w["y1"] for w in ws)}
        # جزءان على نفس السطر (مثل «السيد/ ...» و«المحترم» في طرفي السطر) = سطر واحد
        same = next((o for o in out[-3:] if min(o["y1"], cur["y1"]) - max(o["y0"], cur["y0"])
                     > 0.6 * min(o["y1"] - o["y0"], cur["y1"] - cur["y0"])
                     and (cur["x1"] < o["x0"] or cur["x0"] > o["x1"])), None)
        if same:
            same["words"] += ws
            for k, f in (("x0", min), ("y0", min), ("x1", max), ("y1", max)):
                same[k] = f(same[k], cur[k])
        else:
            out.append(cur)
    return sorted(out, key=lambda l: l["y0"])


def overlap(a, b):
    """نسبة تغطية الصندوق a بالصندوق b أفقياً، بشرط تقاطعهما رأسياً."""
    if min(a["y1"], b["y1"]) - max(a["y0"], b["y0"]) < 0.4 * min(a["y1"] - a["y0"], b["y1"] - b["y0"]):
        return 0.0
    inter = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
    return max(0.0, inter) / max(1, a["x1"] - a["x0"])


def split_edges(text):
    """«(XYZ» → ("(", "XYZ", "") — أقواس وترقيم الأطراف تُفصل عن لبّ الكلمة."""
    m = re.fullmatch(r"([(\[{.,،:;]*)(.*?)([)\]}.,،:;]*)", text.strip())
    return m.group(1), m.group(2), m.group(3)


def strict_number(text):
    t = text.strip().strip("،.:;")
    if t.startswith("%") and not t.endswith("%"):
        t = t[1:] + "%"                               # النسبة مرسومة على يسار الرقم
    return t if NUMBER.fullmatch(t) and sum(ch.isdigit() for ch in t) >= 2 else None


def reread(gray, box, cache, lang, pad=6, scale=2.0):
    x0, y0, x1, y1 = box
    crop = gray[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad]
    if crop.size == 0:
        return "", 0.0
    crop = cv2.copyMakeBorder(crop, 14, 14, 14, 14, cv2.BORDER_CONSTANT, value=255)
    crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    ws = tess_words(crop, cache, lang, 7)
    if not ws:
        return "", 0.0
    order = sorted(ws, key=lambda w: w["x0"], reverse=(lang == "ara"))
    return " ".join(w["t"] for w in order), sum(w["c"] for w in ws) / len(ws)


def percent_parts(gray, box):
    """علامة % من شكلها في صندوق كلمة: شرطة مايلة طويلة معاها دائرتين صغار (فوق يسار، تحت يمين).
    يرجّع (x0، x1 العلامة، فيه فاصلة على يسارها؟) بالبكسل، أو None."""
    x0, y0, x1, y1 = (int(v) for v in box)
    x0, y0 = max(0, x0 - 4), max(0, y0 - 6)
    crop = gray[y0:y1 + 6, x0:x1 + 4]
    if crop.size == 0:
        return None
    t, _ = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    count, _, stats, _ = cv2.connectedComponentsWithStats((crop <= min(t, 200)).astype(np.uint8), connectivity=8)
    parts = [tuple(int(v) for v in stats[i][:4]) for i in range(1, count) if stats[i][4] >= 6]
    if len(parts) < 3:
        return None
    tall = max(h for _, _, _, h in parts)
    for sx, sy, sw, sh in parts:
        if sh < .7 * tall or not .25 * sh <= sw <= 1.1 * sh:
            continue
        rings = [q for q in parts if q != (sx, sy, sw, sh) and .3 * sh <= q[3] <= .72 * sh and .2 * sh <= q[2] <= .7 * sh]
        up = [q for q in rings if q[0] < sx + .45 * sw and q[1] + q[3] / 2 < sy + .45 * sh and sx - q[0] < .75 * sh]
        down = [q for q in rings if q[0] + q[2] > sx + .55 * sw and q[1] + q[3] / 2 > sy + .55 * sh and q[0] - sx - sw < .5 * sh]
        if len(up) != 1 or len(down) != 1:
            continue
        a, b = min(up[0][0], sx), max(down[0][0] + down[0][2], sx + sw)
        comma = any(q[0] + q[2] <= a + 2 and q[3] < .5 * sh for q in parts)
        return x0 + a, x0 + b, comma
    return None


def digits_fit(gray, box, number):
    """شكل الأرقام يطابق القراءة؟ عدد فتحات كل رقم ومكانها: 0 فتحة بطول الرقم، 6 تحت، 9 فوق، 8 فتحتين،
    و1 2 3 5 7 بلا فتحة. (4 تختلف بالخطوط فما نحكم عليها)."""
    x0, y0, x1, y1 = (int(v) for v in box)
    crop = gray[max(0, y0 - 6):y1 + 6, max(0, x0):x1 + 4]
    if crop.size == 0:
        return False
    crop = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    t, _ = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    ink = cv2.copyMakeBorder((crop <= t).astype(np.uint8), 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=0)
    contours, tree = cv2.findContours(ink, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)[-2:]
    if tree is None:
        return False
    tree = tree[0]
    rect = [cv2.boundingRect(c) for c in contours]
    tall = max(r[3] for r in rect)
    outer = sorted((k for k in range(len(contours)) if tree[k][3] < 0 and rect[k][3] >= .75 * tall), key=lambda k: rect[k][0])
    digits = [c for c in number if c.isdigit()]
    if len(outer) != len(digits):
        return False
    for k, d in zip(outer, digits):
        x, y, w, h = rect[k]
        holes = [rect[q] for q in range(len(contours)) if tree[q][3] == k and rect[q][3] >= .1 * h]
        if d == "4":
            continue
        if len(holes) != {"0": 1, "6": 1, "9": 1, "8": 2}.get(d, 0):
            return False
        if d in "069":
            hx, hy, hw, hh = holes[0]
            mid = (hy + hh / 2 - y) / h
            if d == "0" and not (hh >= .5 * h and .4 <= mid <= .6):
                return False
            if d == "6" and not (hh < .6 * h and mid > .56):
                return False
            if d == "9" and not (hh < .6 * h and mid < .44):
                return False
    return True


def fix_percent(gray, line, cache):
    """«%15» تنقرا «9615» (العلامة تشبه 96) بثقة عالية: رقم غلط وشكله عادي. إذا شكل العلامة موجود بالصورة،
    نقرأ الرقم لحاله بتكبيرين، ويُقبل فقط إن اتفقا. وإلا يُعلَّم للمراجعة. يعيد عدد غير المؤكد."""
    doubt = 0
    for i, w in enumerate(line["words"]):
        if not w or not re.search(r"[\d%]", w["t"]) or len(w["t"]) > 12 or re.fullmatch(r"\(?\d[\d.,]*%\)?", w["t"]) and w.get("ltr"):
            continue
        sign = percent_parts(gray, (w["x0"], w["y0"], w["x1"], w["y1"]))
        if not sign:
            continue
        a, b, comma = sign
        left = a - w["x0"] > w["x1"] - b                     # العلامة يمين الرقم
        box = (w["x0"], w["y0"], a - 1, w["y1"]) if left else (b + 1, w["y0"], w["x1"], w["y1"])
        if box[2] - box[0] < 6:
            continue
        got = []
        for scale in (2.0, 3.0, 4.0):
            text, _ = reread(gray, box, cache, "eng", pad=0, scale=scale)
            m = re.fullmatch(r"\D*?(\d{1,3}(?:[.,]\d{1,3})?)\D*", text.replace(" ", ""))
            if m:
                got.append(m.group(1))
        # يُقبل اللي يطابق شكل أرقامه (6 و0 يختلطون بثقة عالية)؛ ولازم تكرر أو يكون الوحيد اللي شكله صحيح
        fits = [g for g in got if digits_fit(gray, box, g)]
        best = fits[0] if fits and len(set(fits)) == 1 else None
        if best and (fits.count(best) >= 2 or len(got) == 3):
            line["words"][i] = {**w, "t": best + "%" + ("،" if comma and not left else ""), "c": 90.0, "ltr": True}
        else:
            doubt += 1
    return doubt


def fix_swallowed_numbers(gray, line, cache):
    """النموذج العربي قد يقرأ مبلغاً كاملاً رقماً أو رقمين وبثقة عالية («125,480.500» ← «0»).
    علامته: صندوق عريض جداً بالنسبة لعدد أرقامه. نعيد قراءته بالإنجليزي بتكبيرين، ويُقبل فقط إن اتفقا،
    وإلا يُعلَّم للمراجعة. يعيد عدد المواضع غير المؤكدة."""
    doubt = 0
    for i, w in enumerate(line["words"]):
        if not w or w.get("ltr") or not re.fullmatch(r"\d{1,2}", w["t"]):
            continue
        if w["x1"] - w["x0"] <= 1.6 * len(w["t"]) * max(1, w["y1"] - w["y0"]):
            continue
        box = (w["x0"], w["y0"], w["x1"], w["y1"])
        (a, ca), (b, cb) = (reread(gray, box, cache, "eng", scale=scale) for scale in (2.0, 3.0))
        number = strict_number(a)
        if number and number == strict_number(b) and sum(c.isdigit() for c in number) >= 4 and min(ca, cb) >= 75:
            line["words"][i] = {**w, "t": number, "c": min(ca, cb), "ltr": True}
        else:
            line["words"][i] = {**w, "c": min(w["c"], 30)}
            doubt += 1
    return doubt


def fix_ltr_tokens(gray, line, eng_words, cache):
    """يستبدل قراءة النموذج العربي للأرقام/اللاتيني بقراءة مستقلة عند الاتفاق. يعيد عدد المواضع غير المؤكدة."""
    doubt = 0
    used = set()
    done = []
    # رقم/تاريخ ملتصق بحروف مقروءة خطأ («3¥1:2026/01/15»): نقتطعه ونتأكد منه بقراءتين مكبرتين
    extra = []
    for e in eng_words:
        if overlap(e, {"x0": line["x0"], "x1": line["x1"], "y0": line["y0"], "y1": line["y1"]}) < 0.6:
            continue
        t = e["t"]
        if strict_number(t):
            continue
        for m in GLUED.finditer(t):
            num = strict_number(m.group(0))
            if not num or sum(ch.isdigit() for ch in num) < 4:
                continue
            w = e["x1"] - e["x0"]
            a = e["x0"] + w * m.start() / max(1, len(t))
            b = e["x0"] + w * m.end() / max(1, len(t))
            box = (int(a) - 6, e["y0"], int(b) + 6, e["y1"])
            # قراءتان مكبرتان للصندوق (وأوسع منه قليلاً)، والرقم نفسه يجب أن يظهر في الاثنتين
            got = []
            for bx, sc in ((box, 2.0), ((box[0] - 40, box[1], box[2] + 10, box[3]), 3.0)):
                r, _ = reread(gray, bx, cache, "eng", scale=sc)
                found = [strict_number(x.group(0)) for x in GLUED.finditer(r)]
                got.append(num if num in found else None)
            if got[0] and got[0] == got[1]:
                extra.append({**e, "t": num, "c": 90.0, "x0": box[0], "x1": box[2]})
    eng_words = list(eng_words) + extra
    for e in sorted(eng_words, key=lambda e: -e["c"]):
        if overlap(e, {"x0": line["x0"], "x1": line["x1"], "y0": line["y0"], "y1": line["y1"]}) < 0.6:
            continue
        if any(overlap(e, d) > 0.3 or overlap(d, e) > 0.3 for d in done):
            continue                                        # نفس الموضع قُرئ مرتين (psm 6 و11)
        lead, core, trail = split_edges(e["t"])
        num = strict_number(e["t"])
        latin = None
        if not num and LATIN.fullmatch(core) and (len(re.findall(r"[A-Za-z]", core)) >= 3 or core.lower() in bt.UNITS):
            latin = lead + core + trail
        if not num and not latin:
            digits = sum(ch.isdigit() for ch in e["t"])
            if digits >= 4 and digits >= 0.6 * len(e["t"]) and re.fullmatch(r"[\d.,/%()\-:]+", e["t"]):
                # رقم طويل لم تتضح قراءته: نعيد قراءته مكبّراً مرتين، ويُقبل فقط إن اتفقتا
                a, _ = reread(gray, (e["x0"], e["y0"], e["x1"], e["y1"]), cache, "eng", scale=2.0)
                b, _ = reread(gray, (e["x0"], e["y0"], e["x1"], e["y1"]), cache, "eng", scale=3.0)
                if strict_number(a) and strict_number(a) == strict_number(b):
                    num = strict_number(a)
                    e = {**e, "t": num, "c": 90.0}
                else:
                    here = [w for w in line["words"] if w and overlap(w, e) >= 0.5]
                    text_here = " ".join(w["t"] for w in here)
                    clean_arabic = here and ARABIC.search(text_here) and min(w["c"] for w in here) >= 80
                    if not strict_number(text_here) and not clean_arabic:
                        doubt += 1
                    continue
            else:
                continue
        done.append(e)
        if any(w.get("ltr") and (overlap(w, e) >= 0.3 or overlap(e, w) >= 0.3) for w in line["words"] if w):
            continue
        targets = [i for i, w in enumerate(line["words"]) if w and i not in used and overlap(w, e) >= 0.5]
        if num and e["c"] >= 85:
            # صندوق كلمة عربية قد يبتلع الرقم المجاور (المتضمن + التاريخ): كلمة نصفها فقط داخل الرقم
            # تبقى كما هي، والهدف ما يقع معظمه داخل الرقم
            inner = [i for i in targets if overlap(line["words"][i], e) >= 0.75]
            if inner and len(inner) < len(targets):
                outer = [i for i in targets if i not in inner]
                if all(ARABIC.search(line["words"][i]["t"]) and not re.search(r"\d", line["words"][i]["t"]) for i in outer):
                    for i in outer:            # نقص الصندوق حتى لا يتداخل مع الرقم
                        w = line["words"][i]
                        if w["x1"] - e["x1"] > e["x0"] - w["x0"]:
                            line["words"][i] = {**w, "x0": max(w["x0"], e["x1"])}
                        else:
                            line["words"][i] = {**w, "x1": min(w["x1"], e["x0"])}
                    targets = inner
        if not targets:
            # النموذج العربي لم يرَ شيئاً هنا إطلاقاً: نضيف الرقم إن كان مؤكداً
            if num and e["c"] >= 85:
                again, _ = reread(gray, (e["x0"], e["y0"], e["x1"], e["y1"]), cache, "eng")
                if strict_number(again) == num:
                    line["words"].append({**e, "t": num, "c": e["c"], "ltr": True})
            continue
        targets = [i for i in targets if line["words"][i]]
        if not targets:
            continue
        current = " ".join(line["words"][i]["t"] for i in sorted(targets, key=lambda i: line["words"][i]["x0"]))
        arabic_conf = min(line["words"][i]["c"] for i in targets)
        if num:
            if strict_number(current) == num:
                for i in targets:
                    line["words"][i]["ltr"] = True
                continue
            # الهدف كلمات عربية سليمة؟ إذن قراءة الإنجليزي هي الخاطئة
            if ARABIC.search(current) and not re.search(r"\d", current) and arabic_conf >= 80:
                continue
            if ARABIC.search(current) and re.search(r"\d", current):
                # حرف عربي ملتصق برقم («و500»): نبقي القراءة العربية، ونعلّم إن اختلفت الأرقام
                if re.sub(r"\D", "", current) not in re.sub(r"\D", "", num):
                    doubt += 1
                continue
            again, _ = reread(gray, (e["x0"], e["y0"], e["x1"], e["y1"]), cache, "eng")
            votes = [v for v in (num if e["c"] >= 60 else None, strict_number(again), strict_number(current)) if v]
            winner = next((v for v in votes if votes.count(v) >= 2), None)
            if winner is None:
                doubt += 1
                if e["c"] >= 88 and not strict_number(current):
                    winner = num
                else:
                    continue
        else:
            # رمز لاتيني (cm, ABC): يُقبل فقط إن كانت القراءة العربية لنفس الموضع ضعيفة وغير نظيفة
            messy = arabic_conf < 75 or re.search(r"[^ء-يً-ْ\s]", current) is not None
            if e["c"] < 80 or not messy or (ARABIC.search(current) and arabic_conf >= 80):
                continue
            again, conf = reread(gray, (e["x0"], e["y0"], e["x1"], e["y1"]), cache, "eng")
            if again.strip() != latin:
                continue
            winner = latin
        first = min(targets, key=lambda i: line["words"][i]["x0"])
        line["words"][first] = {**line["words"][first], "t": winner, "c": max(e["c"], 80), "ltr": True,
                                "x0": min(line["words"][i]["x0"] for i in targets),
                                "x1": max(line["words"][i]["x1"] for i in targets)}
        for i in targets:
            if i != first:
                line["words"][i] = None
                used.add(i)
        used.add(first)
    line["words"] = [w for w in line["words"] if w]
    for i, w in enumerate(line["words"]):
        if w.get("ltr") or w["c"] >= 45 or not re.search(r"[\dA-Za-z()]", w["t"]):
            continue
        # كلمة «عربية» شبه مقروءة فيها أرقام أو أقواس: غالباً لاتيني/أرقام، نقرؤها بالإنجليزي
        text, conf = reread(gray, (w["x0"], w["y0"], w["x1"], w["y1"]), cache, "eng", scale=2.0)
        latinish = sum(ch.isascii() and (ch.isalnum() or ch in "()/.-%, ") for ch in text)
        if text and conf >= 75 and latinish >= 0.85 * len(text) and re.search(r"[A-Za-z0-9]", text):
            again, _ = reread(gray, (w["x0"], w["y0"], w["x1"], w["y1"]), cache, "eng", scale=3.0)
            if again.replace(" ", "") == text.replace(" ", ""):
                parts = split_latin(text)
                span = (w["x1"] - w["x0"]) / max(1, sum(len(p) for p in parts))
                x, new = w["x0"], []
                for part in parts:           # كلمات متتالية من اليسار لليمين (هكذا تُقرأ اللاتينية)
                    new.append({**w, "t": part, "c": conf, "ltr": True, "x0": int(x), "x1": int(x + span * len(part))})
                    x += span * len(part)
                line["words"][i] = new
    flat = []
    for w in line["words"]:
        flat.extend(w if isinstance(w, list) else [w])
    line["words"] = flat
    # أخيراً، ولما بقي فقط: المسار السابق أدق متى نجح، فلا نسبقه
    return doubt + fix_swallowed_numbers(gray, line, cache)


def split_latin(text):
    """«(USER GUIDE)(2)» → كلمات منفصلة؛ كل زوج أقواس متلاصق «)(» حد بين كلمتين."""
    out = []
    for tok in text.split():
        out.extend(p for p in re.split(r"(?<=\))(?=\()", tok) if p)
    return out


def clean_text(text):
    text = bt.normalize(text)
    text = text.replace("‏", "").replace("‎", "")
    # علامات اقتباس بلا قرين وسط نص عربي = فاصلة عربية أساءت القراءة
    if "»" in text and "«" not in text:
        text = text.replace("»", "،")
    text = re.sub(r"(?<=[\u0621-\u064A]),", "،", text)           # فاصلة لاتينية بعد حرف عربي
    text = re.sub(r"\s*[,،.؛\"'»*:)(]*[,،؛\"»][,،.؛\"'»*:)(]+$", "،،،", text) if re.search(r"[,،؛\"»][,،.؛\"'»*:)(]+$|[,،.؛\"'»*:)(]+[,،؛\"»]$", text) and not text.rstrip().endswith((").", ")،")) else text
    text = re.sub(r"\s+([،؛؟:.])", r"\1", text)
    text = re.sub(r"(?<=\d)\s*([.,])\s*(?=\d)", r"\1", text)
    text = re.sub(r"(?<=\d)/\s+(?=\d)|(?<=\d)\s+/(?=\d)", " / ", text)
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\s+\)", ")", text)
    text = re.sub(r"ذ\s*\.\s*م\s*\.\s*م", "ذ.م.م", text)
    # نقطة بين كلمتين عربيتين = فاصلة عربية (السكانر يقرأ «،» نقطة)
    text = re.sub(r"(?<=[\u0621-\u064A])\.(?=\s+[\u0621-\u064A])", "،", text)
    text = re.sub(r"(تحية\s+طيبة\s+)و[يىن]عد", r"\1وبعد", text)
    # «،،» بعد التحية/الختام كثيراً ما تُقرأ رقماً أو رمزاً
    text = re.sub(r"(وبعد|التمنيات|التقدير|الاحترام|التحية)\s*(?=\S*[0-9٠-٩])[0-9٠-٩,،.;؛:'\"]{1,4}\s*$", r"\1 ،،", text)
    for bad, good in COMMON.items():
        text = re.sub(rf"(?<![ء-ي]){bad}(?![ء-ي])", good, text)
    return bt.tidy(text)


def line_text(line):
    """كلمات السطر → نص منطقي. كل كلمة وحدة لا تنقلب من الداخل؛ ترتيب الكلمات يُحسب بعكس خوارزمية
    الاتجاهين. أقواس الكلمات اللاتينية/الأرقام المقروءة بالنموذج الإنجليزي مخزّنة بشكلها المرسوم،
    فتُفصل لتُحسم بموقعها (الأيمن فتح، الأيسر إغلاق)."""
    ws = sorted(line["words"], key=lambda w: w["x0"])
    if not any(ARABIC.search(w["t"]) for w in ws):
        return " ".join(w["t"] for w in ws), False
    units = []
    for i, w in enumerate(ws):
        if i:
            units.append(" ")
        t = w["t"]
        if ARABIC.search(t) or not re.search(r"[A-Za-z]", t):
            units.append(t)                       # عربي (أقواسه منطقية أصلاً) أو رقم متناظر الأقواس
            continue
        lead = re.match(r"[(\[{]*", t).group(0)
        trail = re.search(r"[)\]}]*$", t[len(lead):]).group(0)
        core = t[len(lead):len(t) - len(trail)] if trail else t[len(lead):]
        units += list(lead) + ([core] if core else []) + list(trail)
    marked, rtl, _ = bt.visual_to_logical(units)
    return bt.balance_brackets(bt.finish(marked, True)), rtl


def read_body(gray, cache, keep_noise=False):
    """أسطر المتن (خارج الجداول) مع نصها وثقتها."""
    # الثلاث قراءات مستقلة: مع بعض بدل ورا بعض
    with ThreadPoolExecutor(max_workers=turn.workers(3)) as pool:
        ara, eng, sparse = pool.map(turn.keep(lambda q: tess_words(gray, cache, *q)), (("ara", 6), ("eng", 6), ("eng", 11)))
    eng = eng + sparse
    lines = group_word_lines(ara)
    out = []
    for line in lines:
        height = line["y1"] - line["y0"]
        if height < 12 or not line["words"]:
            continue
        conf = sum(w["c"] * len(w["t"]) for w in line["words"]) / max(1, sum(len(w["t"]) for w in line["words"]))
        # سطر ضعيف: قراءة ثانية للسطر وحده مكبّراً، ونأخذ الأوضح
        if conf < REREAD_BELOW or min(w["c"] for w in line["words"]) < 60:
            box = (line["x0"], line["y0"], line["x1"], line["y1"])
            crop = gray[max(0, box[1] - 8):box[3] + 8, max(0, box[0] - 12):box[2] + 12]
            crop = cv2.copyMakeBorder(crop, 16, 16, 16, 16, cv2.BORDER_CONSTANT, value=255)
            big = cv2.resize(crop, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
            ws = tess_words(big, cache, "ara", 7)
            if ws:
                c2 = sum(w["c"] * len(w["t"]) for w in ws) / max(1, sum(len(w["t"]) for w in ws))
                if c2 > conf + 3 and abs(len(ws) - len(line["words"])) <= max(2, len(line["words"]) // 3):
                    ox, oy = max(0, box[0] - 12) - 16 / 1.0, max(0, box[1] - 8) - 16 / 1.0
                    for w in ws:
                        for k in ("x0", "x1"):
                            w[k] = int(w[k] / 1.5 + ox)
                        for k in ("y0", "y1"):
                            w[k] = int(w[k] / 1.5 + oy)
                    line["words"], conf = ws, c2
        doubt = fix_percent(gray, line, cache)
        doubt += fix_ltr_tokens(gray, line, eng, cache)
        text, rtl = line_text(line)
        text = clean_text(text)
        if not keep_noise:
            if not text or not re.search(r"[\wء-ي]", text):
                continue
            letters = sum(ch.isalnum() for ch in text)
            if letters / max(1, len(text.replace(" ", ""))) < 0.35 and len(text) >= 5:
                continue                                         # سطر ضجيج (ختم/توقيع/خط)
        out.append({"text": text, "rtl": rtl, "px": (line["x0"], line["y0"], line["x1"], line["y1"]),
                    "ocr_conf": conf, "review": bool(doubt) or conf < 70, "words": line["words"]})
    return out


@contextlib.contextmanager
def released(lock):
    """يفك قفل مكتبات PDF أثناء القراءة (Tesseract ما يحتاجه)، ويرجعه بنفس عمقه بعدها.
    كان القفل يظل ماسك وقت OCR الأسطر المتضررة، فيوقف عرض الصفحات والحفظ = «البرنامج علّق»."""
    owned = lock is not None and getattr(lock, "_is_owned", lambda: False)()
    if not owned:
        yield
        return
    saved = lock._release_save()
    try:
        yield
    finally:
        lock._acquire_restore(saved)


def word_at(mu_page, cache, box, lock=None):
    """يقرأ كلمة واحدة من صورة الصفحة بدقة عالية. box بالنقاط (x0, top, x1, bottom). يعيد (نص، ثقة)."""
    import contextlib
    import pymupdf as fitz
    x0, top, x1, bottom = box
    h = bottom - top
    clip = fitz.Rect(x0 - 1.5, top - 0.3 * h, x1 + 1.5, bottom + 0.3 * h) & mu_page.rect
    with lock if lock is not None else contextlib.nullcontext():
        pix = mu_page.get_pixmap(dpi=450, colorspace=fitz.csGRAY, clip=clip)
        gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
        del pix
    gray = cv2.copyMakeBorder(gray, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
    best = ("", 0.0)
    for psm in (8, 7):
        with released(lock):
            ws = tess_words(gray, cache, "ara", psm)
        if ws:
            conf = sum(w["c"] for w in ws) / len(ws)
            text = "".join(w["t"] for w in sorted(ws, key=lambda w: -w["x0"]))
            if conf > best[1]:
                best = (text, conf)
    return best


def band_crops(mu_page, bands=None, lock=None):
    """صور الأسطر المتضررة من الصفحة (بدقة 300). bands بالنقاط من أعلى الصفحة؛ None = الصفحة كلها.
    هذه الخطوة فقط تحتاج مكتبة PDF؛ القراءة بعدها تعمل بالتوازي."""
    import contextlib
    import pymupdf as fitz
    with lock if lock is not None else contextlib.nullcontext():
        pix = mu_page.get_pixmap(dpi=DPI, colorspace=fitz.csGRAY)
        gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
        del pix
    scale = 72.0 / DPI
    if bands is None:
        return [(0, gray, False, True)]
    out = []
    for band in bands:
        a, b = band[0], band[1]
        full = band[2] if len(band) > 2 else True
        y0, y1 = max(0, int(a / scale) - 6), min(gray.shape[0], int(b / scale) + 6)
        if y1 - y0 >= 16:
            # سطر عنوان لحاله بشريط ضيق يخلي القارئ يكرر الكلمات («نيس» داخل «رئيس»): نعطيه اللي حوله،
            # والكلمات اللي برا الشريط تنرمى بعد القراءة
            keep = (y0, y1)
            if full and len(bands) > 1:
                y0, y1 = max(0, y0 - 40), min(gray.shape[0], y1 + 1150)      # ربع صفحة تحته: نفس قراءة الصفحة الكاملة
            out.append((y0, gray[y0:y1].copy(), True, full, keep))
    return out


def inside_dropped(words):
    """يشيل الكلمة اللي معظمها داخل كلمة أعرض منها بنفس السطر (قراءة مكررة لجزء من الكلمة)."""
    words = [w for w in words if w]
    return [w for w in words if not any(
        o is not w and o["x1"] - o["x0"] > 1.5 * (w["x1"] - w["x0"])
        and min(o["x1"], w["x1"]) - max(o["x0"], w["x0"]) >= .8 * (w["x1"] - w["x0"])
        and o["c"] >= w["c"] - 10 and not re.search(r"\d", w["t"]) for o in words)]


def words_from_crops(crops, cache):
    """كلمات الصور العربية مع مواضعها بالنقاط (من أعلى الصفحة). قراءة خفيفة: الأرقام والإنجليزي
    سليمة في طبقة النص أصلاً، والمطلوب هنا الكلمات العربية المتضررة فقط."""
    scale = 72.0 / DPI
    words = []
    for y0, crop, padded, full, *rest in crops:
        keep = rest[0] if rest else None
        if padded:                       # هامش أبيض حتى يُقرأ السطر المفرد جيداً
            crop = cv2.copyMakeBorder(crop, 24, 24, 0, 0, cv2.BORDER_CONSTANT, value=255)
            y0 -= 24
        if full:                         # سطر يؤخذ كله من الصورة: قراءة كاملة مع تحقق الأرقام
            for line in read_body(crop, Path(cache) / "body"):
                for w in inside_dropped(line["words"]):
                    text = clean_text(w["t"])
                    if text and (keep is None or keep[0] <= (w["y0"] + w["y1"]) / 2 + y0 <= keep[1]):
                        words.append({"t": text, "x0": w["x0"] * scale, "x1": w["x1"] * scale,
                                      "top": (w["y0"] + y0) * scale, "bottom": (w["y1"] + y0) * scale, "c": w["c"]})
            continue
        for w in tess_words(crop, Path(cache) / "bands", "ara", 6):
            text = clean_text(w["t"])
            if text:
                words.append({"t": text, "x0": w["x0"] * scale, "x1": w["x1"] * scale,
                              "top": (w["y0"] + y0) * scale, "bottom": (w["y1"] + y0) * scale, "c": w["c"]})
    return words


def page_words(mu_page, cache, lock=None, bands=None, box=None):
    """كلمات من صورة الصفحة (أو من أسطرها المتضررة فقط)، أو كلمة واحدة إن أُعطي box."""
    if box is not None:
        return word_at(mu_page, Path(cache) / "words", box, lock)
    crops = band_crops(mu_page, bands, lock)
    with released(lock):
        return words_from_crops(crops, cache)


def ruled(covered):
    """هل يوجد خط بين خليتين؟ covered: لكل موضع على طول الحد، هل فيه حبر.
    الخط يصل إلى طرفي الخلية؛ أما نص خلية مدمجة متوسّط على الحد فيغطي الوسط ويترك الطرفين فارغين."""
    edge = max(3, len(covered) // 10)
    return bool(covered.mean() >= .5 and covered[:edge].mean() >= .3 and covered[-edge:].mean() >= .3)


def missing_rule(gray, x, ys, row):
    """الخط العمودي x مو مرسوم بهالصف وهو مرسوم بباقي الصفوف؟ (عنوان ممتد فوق الأعمدة: ألفات ولامات كلامه كانت
    تنحسب خط فينقسم «جدول ال | كميات»). المقارنة بنفس الخط: الجدول اللي خطوطه باهتة كله ما يتأثر."""
    def ink(r):
        strip = gray[ys[r] + 5:ys[r + 1] - 5, max(0, x - 8):x + 9]
        return float((strip < 200).any(axis=1).mean()) if strip.size else 0.0
    others = sorted(ink(r) for r in range(len(ys) - 1) if r != row)
    return len(others) >= 3 and others[len(others) // 4] >= .9 and ink(row) < .6


def grid_structure(gray, min_h=.09):
    """الجداول ذات الحدود في صورة الصفحة: خطوط الأعمدة والصفوف + مستطيل كل خلية (المدمجة خلية واحدة).
    min_h: أقل ارتفاع للجدول من الصفحة (الملف الرقمي يقبل جدول صغير بثلاث صفوف؛ الشرط إن الشبكة مقفلة)."""
    grids, rules = table_ocr.find_grids(gray, min_h)
    out = []
    for xs, ys in grids:
        rows, columns = len(ys) - 1, len(xs) - 1
        parents = list(range(rows * columns))

        def root(i):
            while parents[i] != i:
                parents[i] = parents[parents[i]]
                i = parents[i]
            return i

        for row in range(rows):
            for col in range(columns):
                if col + 1 < columns:
                    strip = rules[ys[row] + 5:ys[row + 1] - 5, xs[col + 1] - 8:xs[col + 1] + 9]
                    if strip.size and not (ruled((strip > 0).any(axis=1)) and not missing_rule(gray, xs[col + 1], ys, row)):
                        parents[root(row * columns + col + 1)] = root(row * columns + col)
                if row + 1 < rows:
                    strip = rules[ys[row + 1] - 8:ys[row + 1] + 9, xs[col] + 5:xs[col + 1] - 5]
                    if strip.size and not ruled((strip > 0).any(axis=0)):
                        parents[root((row + 1) * columns + col)] = root(row * columns + col)
        groups = {}
        for i in range(rows * columns):
            groups.setdefault(root(i), []).append(i)
        spans = []
        for slots in groups.values():
            rr, cc = [i // columns for i in slots], [i % columns for i in slots]
            if len(slots) == (max(rr) - min(rr) + 1) * (max(cc) - min(cc) + 1):
                spans.append((min(rr), min(cc), max(rr), max(cc)))
            else:                                    # دمج غير مستطيل: خلايا منفردة
                spans += [(r, c, r, c) for r, c in zip(rr, cc)]
        out.append({"xs": xs, "ys": ys, "spans": sorted(spans)})
    return out


def read_tables(gray, cache, page_no, debug_dir=None):
    """جداول الصفحة ذات الحدود: شبكة + نص كل خلية + الخلايا المدمجة + ما يحتاج مراجعة."""
    tables = []
    for index, g in enumerate(grid_structure(gray, .05), 1):     # جدول صغير ~7% من الصفحة
        xs, ys = g["xs"], g["ys"]
        rows, columns = len(ys) - 1, len(xs) - 1
        anchors, jobs, merges = [], [], []
        for r0, c0, r1, c1 in g["spans"]:
            if (r0, c0) != (r1, c1):
                merges.append((r0, c0, r1, c1))
            anchors.append(r0 * columns + c0)
            jobs.append(gray[ys[r0] + 6:ys[r1 + 1] - 6, xs[c0] + 6:xs[c1 + 1] - 6])
        with ThreadPoolExecutor(max_workers=max(2, turn.workers(4))) as pool:
            results = list(pool.map(turn.keep(lambda crop: table_ocr.ocr_cell(crop, Path(cache) / "cells")), jobs))
        grid = [[{"text": "", "lines": [], "review": False} for _ in range(columns)] for _ in range(rows)]
        reviews = []
        # جدول عربي فيه خلية خرجت حروفاً إنجليزية بلا أرقام = قراءة خاطئة: نعيدها بالعربي وحده مكبّرة
        arabic_cells = sum(1 for r in results if ARABIC.search(r["text"]))
        if arabic_cells * 2 >= sum(1 for r in results if re.search(r"[A-Za-z\u0621-\u064A]", r["text"])):
            for crop, res in zip(jobs, results):
                if ARABIC.search(res["text"]) or re.search(r"\d", res["text"]) or not re.search(r"[A-Za-z]", res["text"]):
                    continue
                tight = table_ocr.trim_borders(crop)
                options = [c for c in res["candidates"] if ARABIC.search(c.get("text", ""))]
                for scale in (2.0, 3.0):
                    big = cv2.resize(cv2.copyMakeBorder(tight, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=255),
                                     None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
                    obs = table_ocr.ocr_observation(big, Path(cache) / "cells", 6, "ara")
                    if ARABIC.search(obs["text"]):
                        options.append({"text": obs["text"].strip(), "confidence": obs["confidence"]})
                if options:
                    best = max(options, key=lambda c: c.get("confidence") or 0)
                    res["text"] = best["text"]
                    if (best.get("confidence") or 0) < 70:
                        res["issues"] = sorted(set(res["issues"]) | {"low_text_confidence"})
        for anchor, crop, res in zip(anchors, jobs, results):
            lines = [clean_text(table_ocr.normalize_observed_text(x)) for x in res["text"].splitlines() if x.strip()]
            lines = [x for x in lines if x]
            if any(ARABIC.search(x) for x in lines):          # «25 cm» تُرسم «cm 25» في الخلية العربية
                lines = [re.sub(r"^([A-Za-z]{1,4})\s+([\d.,]+)$", lambda m: f"{m.group(2)} {m.group(1)}"
                                if m.group(1).lower() in bt.UNITS else m.group(0), x) for x in lines]
            serious = [i for i in res["issues"] if i in SERIOUS]
            r, c = anchor // columns, anchor % columns
            grid[r][c] = {"text": " ".join(lines), "lines": lines, "review": bool(serious)}
            if serious:
                rec = {"page": page_no, "table": index, "row": r + 1, "column": c + 1,
                       "selected_text": res["text"], "issues": res["issues"]}
                if debug_dir is not None:
                    Path(debug_dir).mkdir(parents=True, exist_ok=True)
                    name = f"p{page_no}_t{index}_r{r + 1}_c{c + 1}.png"
                    cv2.imwrite(str(Path(debug_dir) / name), crop)
                    rec["crop_image"] = name
                reviews.append(rec)
        import waraqa_reader
        waraqa_reader.improve_cells(jobs, [grid[a // columns][a % columns] for a in anchors])
        for c,header in enumerate(grid[0]):
            if header["text"].strip(" .") not in {"م","مسلسل","التسلسل"}: continue
            for r in range(2,rows-1):
                prev,cell,nxt=grid[r-1][c]["text"],grid[r][c],grid[r+1][c]["text"]
                if not (prev.isdecimal() and nxt.isdecimal() and int(nxt)-int(prev)==2): continue
                expected=str(int(prev)+1)
                if cell["text"]==expected: continue
                crop=gray[ys[r]+6:ys[r+1]-6,xs[c]+6:xs[c+1]-6]
                if not crop.size: continue
                tight=table_ocr.trim_borders(crop)
                reads=[table_ocr.ocr_crop(im,Path(cache)/"cells",psm,"eng").strip()
                       for im,psm in [(tight,8),(cv2.resize(tight,None,fx=1.5,fy=1.5),7)]]
                if all(value==expected for value in reads):
                    cell.update(text=expected,lines=[expected])
                else:
                    cell["review"]=True
                    reviews.append(dict(page=page_no,table=index,row=r+1,column=c+1,
                                        selected_text=cell["text"],issues=["unexpected_sequence_number"]))
        tables.append({"xs": xs, "ys": ys, "grid": grid, "merges": merges, "reviews": reviews})
    return tables


SERIOUS = {"unreadable_cell", "single_numeric_reading", "low_text_confidence", "invalid_numeric_format", "numeric_disagreement", "possible_missing_lines", "unread_ink"}


def extract_page(mu_page, cache, page_no, font_predict=None, debug_dir=None, lock=None):
    """صفحة ممسوحة → كتل (فقرات/عناوين/جداول) + قائمة المراجعة.
    lock: قفل مشترك لمكتبة PDF (تحويل الصفحة لصورة فقط؛ القراءة نفسها خارج القفل)."""
    import contextlib
    import pymupdf as fitz
    with lock if lock is not None else contextlib.nullcontext():
        pix = mu_page.get_pixmap(dpi=DPI, colorspace=fitz.csGRAY)
        gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
        page_width = mu_page.rect.width
        del pix
    gray, angle = deskew(gray)
    scale = 72.0 / DPI
    tables = read_tables(gray, cache, page_no, debug_dir)
    body = gray.copy()
    for t in tables:
        body[max(0, t["ys"][0] - 10):t["ys"][-1] + 10, max(0, t["xs"][0] - 10):t["xs"][-1] + 10] = 255
    lines = []
    for l in read_body(body, Path(cache) / "body"):
        x0, y0, x1, y1 = l["px"]
        style = font_predict(gray[max(0, y0 - 2):y1 + 2, max(0, x0 - 2):x1 + 2]) if font_predict else None
        # «الحجم» هنا ارتفاع الحبر بالنقاط؛ المحرك يحوّله لحجم خط موحّد على مستوى المستند
        lines.append({"text": l["text"], "rtl": l["rtl"], "x0": x0 * scale, "x1": x1 * scale,
                      "top": y0 * scale, "bottom": y1 * scale, "size": float((y1 - y0) * scale),
                      "model_size": (style or {}).get("size"),
                      "font": (style or {}).get("font"), "bold": bool((style or {}).get("bold")),
                      "method": "matched", "confidence": float((style or {}).get("confidence", 0.0)),
                      "review": l["review"], "ink_pt": (y1 - y0) * scale})
    items = [(b["bbox"][1], b) for b in layout.assemble(lines, page_width)]
    reviews = []
    for index, t in enumerate(tables, 1):
        cols = len(t["xs"]) - 1
        texts = [c["text"] for r in t["grid"] for c in r if c["text"]]
        rtl = sum(1 for x in texts if ARABIC.search(x)) * 2 >= max(1, len(texts)) or True
        rows = [list(reversed(r)) for r in t["grid"]] if rtl else t["grid"]
        merges = [(r0, cols - 1 - c1, r1, cols - 1 - c0) for r0, c0, r1, c1 in t["merges"]] if rtl else t["merges"]
        widths = [(t["xs"][i + 1] - t["xs"][i]) * scale for i in range(cols)]
        block = {"type": "table", "index": index, "columns": cols, "rtl": rtl,
                 "header_rows": 1 if len(rows) > 1 else 0, "merges": [list(m) for m in merges], "rows": rows,
                 "widths": widths[::-1] if rtl else widths,
                 "bbox": [t["xs"][0] * scale, t["ys"][0] * scale, t["xs"][-1] * scale, t["ys"][-1] * scale]}
        items.append((block["bbox"][1], block))
        reviews += t["reviews"]
    items.sort(key=lambda x: x[0])
    blocks = [b for _, b in items]
    for b in blocks:
        if b["type"] != "table" and b.get("review"):
            reviews.append({"page": page_no, "text": b["text"][:120], "issues": ["uncertain_line"]})
    return blocks, reviews, {"deskew": round(angle, 2)}
