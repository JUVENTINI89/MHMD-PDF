# -*- coding: utf-8 -*-
"""MHMD — قراءة صفحات PDF الرقمية (المكتوبة بالكمبيوتر) بدون OCR.

النص موجود داخل الملف، فلا داعي لقراءته كصورة: نأخذ كل حرف مع موقعه (pdfium)،
نجمع الحروف في أسطر، نرتّبها ترتيباً عربياً صحيحاً (bidi_text)، ثم نبني فقرات وجداول.
النتيجة مطابقة للأصل حرفاً بحرف، مع الخط والحجم والعريض والمحاذاة.
"""

import ctypes
import re
import statistics

import os

import bidi_text as bt
import layout
import text_check


DEBUG = bool(os.environ.get("MHMD_DEBUG"))
ALEFS = set("اأإآٱ")
COMMON_EXTENDED = {0x67E, 0x686, 0x698, 0x6A4, 0x6A9, 0x6AF, 0x6CC}
NON_JOINING = set("اأإآٱدذرزوؤةىء\u0640")


# ---------------------------------------------------------------- chars

def page_chars(textpage):
    """حروف الصفحة: نص، صندوق (x0, top, x1, bottom) بإحداثيات من أعلى الصفحة، حجم، وزن، اسم الخط."""
    import pypdfium2.raw as R
    tp = textpage.raw
    count = R.FPDFText_CountChars(tp)
    out = []
    l, r, b, t = (ctypes.c_double() for _ in range(4))
    buf = ctypes.create_string_buffer(256)
    flags = ctypes.c_int()
    names = {}
    objects, lost = _space_objects(textpage, count)
    for i in range(count):
        code = R.FPDFText_GetUnicode(tp, i)
        if code == 2:
            code = 0x2D                           # pdfium يحوّل شرطة آخر السطر إلى رمز داخلي
        elif code == 0xA0:
            code = 0x20                           # مسافة نسخة القراءة المصححة (glyph_fix)
        if code in (10, 13):                      # نهاية سطر: تقطع الكلمة الجارية
            out.append({"c": "\n", "x0": 0.0, "x1": 0.0, "y0": 0.0, "y1": 0.0, "ink": 0.0, "iy0": 0.0, "iy1": 0.0,
                        "size": 0.0, "weight": -1, "font": "", "generated": True, "bad": False})
            continue
        if code in (0, 0xFFFE, 0xFFFF) or code < 32 and code != 9:
            continue
        ch = chr(code)
        if not R.FPDFText_GetCharBox(tp, i, l, r, b, t):
            continue
        loose = R.FS_RECTF()
        ly0, ly1 = b.value, t.value
        if R.FPDFText_GetLooseCharBox(tp, i, loose):
            ly0, ly1 = min(loose.bottom, loose.top), max(loose.bottom, loose.top)
        size = R.FPDFText_GetFontSize(tp, i)
        try:
            weight = R.FPDFText_GetFontWeight(tp, i)
        except Exception:
            weight = -1
        n = R.FPDFText_GetFontInfo(tp, i, buf, 256, flags)
        raw = buf.raw[:max(0, n - 1)] if n else b""
        name = names.setdefault(raw, raw.decode("utf-8", "replace"))
        out.append({"obj": objects.get(i, -1), "c": ch, "x0": l.value, "x1": r.value, "y0": ly0, "y1": ly1, "ink": abs(t.value - b.value),
                    "iy0": min(t.value, b.value), "iy1": max(t.value, b.value),
                    "size": size, "weight": weight, "font": name,
                    "generated": bool(R.FPDFText_IsGenerated(tp, i)),
                    "bad": bool(R.FPDFText_HasUnicodeMapError(tp, i))})
    if lost:
        out = _put_spaces(out, lost)
    for c in out:                                  # رمز خاطئ بلا حبر = مسافة خط العناوين
        if c["c"].strip() and not c["generated"] and c["ink"] < 0.2 and suspicious(c["c"]):
            c["c"] = " "
    return drop_duplicates(out)


def _space_objects(textpage, count):
    """pdfium يحذف المسافة إذا الحرف اللي بعدها راكب عليها (وورد يضبط السطر بالتطويل ويقرّب الكلمات):
    «هو مذكور» تطلع «هومذكور». كل حرف في ملفات وورد كائن نص لحاله، فالمسافة المحذوفة = كائن نص
    بلا رسمة (عرضه صفر) وما طلع منه أي حرف. نرجّعها مسافة بمكانها وبترتيبها.
    يرجّع (رقم كائن كل حرف، [(رقم الكائن، x، y، الحجم)] للمسافات المحذوفة)."""
    import pypdfium2.raw as R
    page = getattr(textpage, "page", None)
    if page is None:
        return {}, []
    try:
        tp, raw = textpage.raw, page.raw
        index = {}
        n = R.FPDFPage_CountObjects(raw)
        for k in range(n):
            o = R.FPDFPage_GetObject(raw, k)
            index[ctypes.cast(o, ctypes.c_void_p).value] = k
        objects, used = {}, set()
        for i in range(count):
            o = R.FPDFText_GetTextObject(tp, i)
            k = index.get(ctypes.cast(o, ctypes.c_void_p).value, -1) if o else -1
            objects[i] = k
            used.add(k)
        lost = []
        l, b, r, t = (ctypes.c_float() for _ in range(4))
        size = ctypes.c_float()
        for k in range(n):
            if k in used:
                continue
            o = R.FPDFPage_GetObject(raw, k)
            if R.FPDFPageObj_GetType(o) != R.FPDF_PAGEOBJ_TEXT or not R.FPDFPageObj_GetBounds(o, l, b, r, t):
                continue
            if r.value - l.value > 0.3 or t.value - b.value > 0.3:
                continue                                   # فيه رسمة: مو مسافة (نسخة مكررة حذفها pdfium عمداً)
            if not R.FPDFTextObj_GetFontSize(o, ctypes.byref(size)):
                continue
            m = R.FS_MATRIX()
            scale = size.value
            if R.FPDFPageObj_GetMatrix(o, ctypes.byref(m)):
                scale *= (abs(m.a * m.d - m.b * m.c)) ** 0.5 or 1
            if scale > 0.5:
                lost.append((k, l.value, b.value, scale))
        return objects, lost
    except Exception:
        return {}, []


def _put_spaces(chars, lost):
    """يدخل كل مسافة محذوفة بجانب حرف الكائن اللي قبلها أو بعدها في الملف (pdfium يرتب حروف العربي
    من اليمين، فترتيب الكائنات مو نفس ترتيب الحروف)."""
    first, last = {}, {}
    for i, c in enumerate(chars):
        o = c.get("obj", -1)
        first.setdefault(o, i)
        last[o] = i
    after = {}
    for k, x, y, size in lost:
        if k - 1 in last and k + 1 in first and last[k - 1] + 1 == first[k + 1]:
            pos = first[k + 1]                   # بين آخر حرف قبلها وأول حرف بعدها
        elif k + 1 in last and k - 1 in first and last[k + 1] + 1 == first[k - 1]:
            pos = first[k - 1]                   # pdfium قلب الترتيب (عربي)
        elif k - 1 in last:
            pos = last[k - 1] + 1
        elif k + 1 in first:
            pos = first[k + 1]
        else:
            continue
        # بين حرفين/رقمين بس (أو بعد فاصلة): المسافة جنب «.» «:» «)» غالباً مسافة آخر السطر اللي وورد يحطها
        # بمكان ثاني بالعرض، فما نرجعها
        i0 = pos - 1
        while i0 >= 0 and chars[i0]["generated"]:
            i0 -= 1
        i1 = pos
        while i1 < len(chars) and chars[i1]["generated"]:
            i1 += 1
        near = [chars[i] for i in (i0, i1) if 0 <= i < len(chars)]
        if len(near) < 2 or not all(c["c"].isalnum() or c["c"] in "\u0640\u060c," for c in near):
            continue
        a, b = near
        if abs((a["y0"] + a["y1"]) / 2 - (b["y0"] + b["y1"]) / 2) > 0.5 * size:
            continue                             # الجارين مو بنفس السطر
        lo, hi = sorted(((a["x0"] + a["x1"]) / 2, (b["x0"] + b["x1"]) / 2))
        if not lo <= x <= hi:
            continue                             # المسافة لازم تكون بين الحرفين بالعرض
        w = 0.15 * size
        after.setdefault(pos, []).append({"c": " ", "restored": True, "x0": x, "x1": x + w, "y0": y - 0.25 * size, "y1": y + 0.75 * size,
                                          "ink": 0.0, "iy0": y, "iy1": y, "size": size, "weight": -1, "font": "",
                                          "generated": False, "bad": False})
    out = []
    for i, c in enumerate(chars):
        out += after.get(i, [])
        out.append(c)
    out += after.get(len(chars), [])
    return out


def drop_duplicates(chars):
    """يحذف ما رُسم مرتين في نفس المكان:
    - «اً» التي ترسمها بعض البرامج مرة ثانية كعلامة صغيرة فوق الألف الحقيقية؛
    - العريض المصطنع (النص مرسوماً مرتين بإزاحة بسيطة)؛
    - جزء حرف (همزة) مخزّن كحرف كامل ثانٍ داخل صندوق الأول."""
    solid = [c for c in chars if c["c"].strip() and not c["generated"]]
    by_char = {}
    for c in solid:
        by_char.setdefault(c["c"], []).append(c)
    drop = set()
    for i, c in enumerate(chars):
        if c["c"] not in ALEFS or c["ink"] >= 0.3 * max(c["size"], 1):
            continue
        size = max(c["size"], 1)
        for o in by_char.get(c["c"], ()):               # ألف حقيقية بجانبها = هذه نسخة العلامة
            # النسخة الصغيرة تجلس فوق رأس الألف الحقيقية مباشرة (لا ألف السطر المجاور)
            if o is c or o["ink"] < 0.3 * size or c["iy0"] < o["iy0"] or c["iy1"] > o["iy1"] + 0.35 * size:
                continue
            if min(c["x1"], o["x1"]) - max(c["x0"], o["x0"]) > 0:
                drop.add(id(c))
                if i + 1 < len(chars) and bt.is_mark(chars[i + 1]["c"]):
                    drop.add(id(chars[i + 1]))
                break
    chars = [c for c in chars if id(c) not in drop]
    seen, keep, order, run, last = {}, [], 0, 0, None
    for c in chars:
        if not c["c"].strip():
            keep.append(c)
            continue
        if not bt.is_mark(c["c"]):
            order += 1
        # حروف متتالية بنفس الصندوق = حرف مركّب واحد («الا»)، وليست تكراراً
        if last is None or abs(last["x0"] - c["x0"]) > 0.05 or abs(last["x1"] - c["x1"]) > 0.05:
            run += 1
        last = c
        cy, w = (c["y0"] + c["y1"]) / 2, c["x1"] - c["x0"]
        size = max(c["size"], 1)
        dup = False
        for o in seen.get(c["c"], ()):
            apart = abs(o["cy"] - cy)
            if apart > size * 0.8:
                continue
            gap = order - o["order"]
            same_box = abs(o["x0"] - c["x0"]) < 0.06 * size and abs(o["x1"] - c["x1"]) < 0.06 * size
            inside = ((c["x0"] >= o["x0"] - 0.3 and c["x1"] <= o["x1"] + 0.3 and w < 0.6 * o["w"])
                      or (o["x0"] >= c["x0"] - 0.3 and o["x1"] <= c["x1"] + 0.3 and o["w"] < 0.6 * w))
            # المتجاوران في الملف حرفان حقيقيان (مثل «لل» المركّبة)، فلا يُحذف إلا البعيد في ترتيب الملف
            if (same_box and gap >= 2 and w > 0.5 and apart < size * 0.3 and o["run"] != run) or (inside and gap >= 5):
                dup = True
                break
        if dup:
            continue
        seen.setdefault(c["c"], []).append({"x0": c["x0"], "x1": c["x1"], "cy": cy, "w": w, "order": order, "run": run})
        keep.append(c)
    return keep


def usable_text(chars):
    """هل في الصفحة طبقة نص أصلاً؟ (الرموز الخاطئة تُعالج لاحقاً بالإصلاح)"""
    real = [c for c in chars if c["c"].strip() and not c["generated"]]
    if len(real) < 15:
        return False
    return sum(1 for c in real if c["c"] == "\ufffd") / len(real) < 0.10


# ---------------------------------------------------------------- damaged text layers

def suspicious(text):
    """حرف لا يُتوقع في مستند عربي/إنجليزي = الملف خزّن شكل الحرف برمز خاطئ.
    يحدث مع «Microsoft Print to PDF» وبعض الخطوط: «لجنة» تُخزَّن «ݍݨنة»، وخط العناوين كله رموز خاصة."""
    o = ord(text[0])
    if 0x600 <= o <= 0x6FF:      # داخل العربي: علامات نادرة لا تظهر في المراسلات (؅ ؈ ...) = رمز خاطئ
        if 0x671 <= o <= 0x6D5:  # حروف لغات أخرى: المألوف منها فقط (پ چ ژ ک گ ی ڤ ...) يُقبل
            return o not in COMMON_EXTENDED
        return (o <= 0x60B or 0x60D <= o <= 0x60F or 0x61C <= o <= 0x61E or 0x656 <= o <= 0x65F or 0x6D6 <= o <= 0x6EF
                or o == 0x66D)             # «٭» لا تُكتب في المراسلات
    return not (o < 0x180 or 0xFB50 <= o <= 0xFDFF or 0xFE70 <= o <= 0xFEFF
                or 0x2000 <= o <= 0x22FF or 0x25A0 <= o <= 0x27BF or 0x300 <= o <= 0x36F)


def assign_words(tokens, words):
    """يربط كل كلمة من الصورة بالوحدة المتضررة التي تغطيها أكثر. يعيد {id(token): [كلمات]}."""
    damaged = [t for t in tokens if t.get("bad")]
    out = {}
    for w in words:
        wc = (w["top"] + w["bottom"]) / 2
        best, score, total = None, 0.0, 0.0
        for t in damaged:
            if not (t.get("itop", t["top"]) - 2 <= wc <= t.get("ibot", t["bottom"]) + 2):
                continue
            share = (min(w["x1"], t["x1"]) - max(w["x0"], t["x0"])) / max(0.5, w["x1"] - w["x0"])
            if share > 0:
                total += share
                if share > score:
                    best, score = t, share
        if best is not None and total >= 0.5:        # (الكلمة قد تغطي عدة وحدات متضررة متجاورة)
            out.setdefault(id(best), []).append(w)
    return out


def units_of(text):
    """نص الكلمة → وحدات [نص، متضررة؟، الحرف الأساسي]. الوحدة حرف مع تشكيله.
    الرمز الخاطئ يضم ما قبله مباشرة من تشكيل: بعض الخطوط ترسم «ته» تشكيلاً + رمزاً («سْڈا» = «ستها»)."""
    units = []
    for ch in text:
        if bt.is_mark(ch) and units:
            units[-1][0] += ch
            if suspicious(ch):                       # علامة برمز خاطئ: الحرف تحتها مخزّن خطأ
                units[-1][1] = True
            continue
        units.append([ch, suspicious(ch), ch])
    for k in range(1, len(units)):
        prev = units[k - 1]
        if units[k][1] and not prev[1] and len(prev[0]) > 1 and any(bt.is_mark(c) for c in prev[0][1:]):
            marks = prev[0][1:]
            prev[0] = prev[0][0]
            units[k][0] = marks + units[k][0]
    return units


def _ocr_letters(ws):
    text = "".join(w["t"] for w in sorted(ws, key=lambda w: -w["x0"]))
    return re.sub(r"[ً-ْـ\s]", "", text)


def _same(a, b):
    return a == b or {a, b} <= ALEFS or {a, b} <= set("هة") or {a, b} <= set("يى")


def align_units(units, ocr):
    """يحاذي وحدات الكلمة المخزّنة مع قراءتها من الصورة. يعيد [(بداية، نهاية، مفتاح، قيمة)] لكل موضع متضرر:
    المفتاح = سلسلة الرموز الخاطئة (وقد تضم الحرف السليم بعدها)، القيمة = ما يقابلها في الصورة.
    يعيد None إن لم تتطابق الحروف السليمة بما يكفي للثقة."""
    import difflib
    fold = lambda c: "ا" if c in ALEFS else "ه" if c == "ة" else "ي" if c == "ى" else c
    pos, seq = [], []                                  # الترقيم داخل الكلمة («،») لا يدخل المحاذاة
    for k, (text, bad, base) in enumerate(units):
        if bad or "\u0621" <= base <= "\u064A":
            pos.append(k)
            seq.append(chr(0xE100 + k) if bad else fold(base))
    folded = [fold(c) for c in ocr]
    clean = sum(1 for k in pos if not units[k][1])
    if clean < 2:
        return None
    sm = difflib.SequenceMatcher(None, seq, folded, autojunk=False)
    matched = sum(b.size for b in sm.get_matching_blocks())
    out, absorbed = [], 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        ks = pos[i1:i2]
        bad = [k for k in ks if units[k][1]]
        if not bad:
            continue
        run = 0
        while run < len(ks) and units[ks[run]][1]:
            run += 1
        # المقبول: سلسلة رموز خاطئة متتالية، وقد يتبعها حرف سليم واحد أفسده الشكل المركّب قبله
        if units[ks[0]][1] is False or len(bad) != run or len(ks) - run > 1 or len(ks) > 4 \
                or not 1 <= j2 - j1 <= 2 * len(ks) + 1 or ks[-1] - ks[0] != len(ks) - 1:
            return None
        absorbed += len(ks) - run
        value = ocr[j1:j2]
        if not all("\u0621" <= c <= "\u064A" for c in value):
            return None
        out.append((ks[0], ks[-1] + 1, "".join(units[k][0] for k in ks), value))
    if matched + absorbed < 0.8 * clean or matched < 1:
        return None
    return out


def learn_glyphs(tokens, assigned, votes):
    return _learn(tokens, assigned, votes)


def _weight(ws):
    conf = min((w["c"] for w in ws), default=0)
    return 1.0 if conf >= 85 else 0.6 if conf >= 70 else 0.35


def _learn(tokens, assigned, votes):
    """يتعلم من المستند نفسه: الرمز الخاطئ → الحروف الصحيحة، بمحاذاة الكلمة المخزّنة مع قراءتها من الصورة.
    الرمز ثابت لكل شكل في الخط وأخطاء القراءة متفرقة، فالتصويت عبر المستند يعطي الصحيح."""
    table = votes.setdefault("units", {})
    for t in tokens:
        ws = assigned.get(id(t))
        if not ws or not t.get("bad"):
            continue
        units = units_of(t["text"])
        if all(u[1] for u in units):
            continue
        span = max(w["x1"] for w in ws) - min(w["x0"] for w in ws)
        if span > 1.3 * max(0.5, t["x1"] - t["x0"]) + 2:
            continue                                    # كلمة الصورة تشمل كلمة مجاورة: لا نتعلم منها
        found = align_units(units, _ocr_letters(ws))
        weight = _weight(ws)                            # قراءة واضحة تُحسب صوتاً كاملاً، والضعيفة جزءاً منه
        for i1, i2, key, value in found or ():
            v = table.setdefault(key, {})
            v[value] = v.get(value, 0) + weight
            if i2 - i1 > 1 and len(value) == i2 - i1:      # حرف مقابل حرف: كل رمز يتعلم وحده أيضاً
                for k, ch in zip(range(i1, i2), value):
                    v = table.setdefault(units[k][0], {})
                    v[ch] = v.get(ch, 0) + weight


def glyph_map(votes):
    out = {}
    for key, v in votes.get("units", {}).items():
        best = max(v, key=v.get)
        if v[best] >= 0.95 and v[best] >= 0.7 * sum(v.values()):
            out[key] = best
    return out, {}


def replace_font_lines(tokens, words, used, bad_fonts):
    """خط كل حروفه رموز (خط العناوين): أسطره تؤخذ كاملة من الصورة، بكلماتها وأرقامها ومواضعها."""
    gone = [t for t in tokens if t["font"] in bad_fonts and t["text"].strip()]
    if not gone:
        return tokens
    rows = []
    for t in sorted(gone, key=lambda t: t["itop"]):
        cy = (t["itop"] + t["ibot"]) / 2
        row = next((r for r in rows if r["top"] <= cy <= r["bottom"]), None)
        if row is None:
            rows.append({"top": t["itop"], "bottom": t["ibot"], "x0": t["x0"], "x1": t["x1"], "t": t, "words": [],
                         "spans": [(t["x0"], t["x1"])]})
        else:
            row.update(top=min(row["top"], t["itop"]), bottom=max(row["bottom"], t["ibot"]),
                       x0=min(row["x0"], t["x0"]), x1=max(row["x1"], t["x1"]))
            row["spans"].append((t["x0"], t["x1"]))
    for t in tokens:         # ما في السطر بخطوط أخرى (أرقامه) جزء من نصه أيضاً
        if t["text"].strip() and t["font"] not in bad_fonts:
            cy = (t.get("itop", t["top"]) + t.get("ibot", t["bottom"])) / 2
            for r in rows:
                if r["top"] <= cy <= r["bottom"] and r["x0"] - 1 <= t["x0"] and t["x1"] <= r["x1"] + 1:
                    r["spans"].append((t["x0"], t["x1"]))
    for w in words:
        if id(w) in used:
            continue
        wc = (w["top"] + w["bottom"]) / 2

        def on_text(r):      # الكلمة فوق حروف هذا الخط فعلاً (لا نص ترويسة صغير يمر بين كلماته)
            hit = sum(max(0.0, min(w["x1"], b) - max(w["x0"], a)) for a, b in r["spans"])
            return hit >= 0.3 * max(0.5, w["x1"] - w["x0"])
        row = next((r for r in rows if r["top"] - 1 <= wc <= r["bottom"] + 1 and on_text(r)), None)
        if row is not None:
            used.add(id(w))
            row["words"].append(w)

    def in_read_row(t):      # ما تغطيه كلمات الصورة في السطر (بأي خط: أرقامه ومسافاته) تشمله تلك الكلمات
        cy = (t.get("itop", t["top"]) + t.get("ibot", t["bottom"])) / 2
        for r in rows:
            if r["words"] and r["top"] - 1 <= cy <= r["bottom"] + 1:
                if t["font"] in bad_fonts or not t["text"].strip() and r["x0"] <= t["x0"] <= r["x1"]:
                    return True
                if any(min(w["x1"], t["x1"]) - max(w["x0"], t["x0"]) >= 0.6 * max(0.3, t["x1"] - t["x0"]) for w in r["words"]):
                    return True
        return False

    keep = [({**t, "review": True} if t["font"] in bad_fonts and t["text"].strip() else t)
            for t in tokens if not in_read_row(t)]
    for row in rows:
        t = row["t"]
        for w in row["words"]:
            keep.append({"text": w["t"], "arabic": bool(AR_CLASS.search(w["t"])), "x0": w["x0"], "x1": w["x1"],
                         "top": t["top"], "bottom": t["bottom"], "itop": row["top"], "ibot": row["bottom"],
                         "size": t["size"], "font": t["font"], "weight": t["weight"], "n": len(w["t"]),
                         "review": w["c"] < 60, "ocr": True})
    return keep


def fill_between(indexes, known, value):
    """known: {موضع: حرف معروف}. يوزع حروف value على المجهول بين المعروف (المعروف يغلب دائماً،
    وإن غاب من قراءة الصورة فهي التي أخطأت). None إن لم يوجد حرف معروف يُثبّت المحاذاة."""
    out, cursor, waiting, anchored = {}, 0, [], False
    for j in indexes:
        if j in known:
            k = value.find(known[j], cursor)
            out[j] = known[j]
            if k < 0:
                continue
            if waiting:
                if len(waiting) != 1 or k == cursor:
                    return None
                out[waiting[0]] = value[cursor:k]
                waiting = []
            anchored = True
            cursor = k + len(known[j])
        else:
            if waiting:
                return None
            waiting.append(j)
    if waiting:
        if cursor >= len(value) or not anchored and len(value) > 3:
            return None
        out[waiting[0]] = value[cursor:cursor + 2] if anchored else value
    return out if anchored or not waiting else None


def repair_tokens(tokens, words, used, mapping=None, pair_map=None, reread=None, memo=None):
    """يصلح الوحدات التي فيها رموز خاطئة، بالترتيب: ما تعلّمناه من المستند كله، ثم محاذاة الكلمة مع
    قراءتها من الصورة (الحروف السليمة تبقى من الملف)، ثم كلمة الصورة كاملة. ما بقي يُعلَّم للمراجعة."""
    mapping = mapping or {}
    memo = memo if memo is not None else {}
    assigned = assign_words(tokens, [w for w in words if id(w) not in used])
    out, taken = [], []
    for t in tokens:
        if not t.get("bad"):
            out.append(t)
            continue
        if t["text"] in memo and memo[t["text"]][1] >= 80:   # نفس الكلمة المتضررة صُححت بثقة في موضع آخر
            for w in assigned.get(id(t)) or ():
                used.add(id(w))
            out.append({**t, "text": memo[t["text"]][0], "bad": 0, "review": False, "fixed": True})
            continue
        units = units_of(t["text"])
        texts = [u[0] for u in units]
        mapped = set()
        pending = []
        k = 0
        while k < len(units):
            if not units[k][1]:
                k += 1
                continue
            # أطول مفتاح متعلَّم يبدأ هنا (سلسلة رموز، وقد تضم الحرف السليم بعدها)
            for n in (4, 3, 2, 1):
                if k + n > len(units) or any(not units[j][1] for j in range(k, k + n - 1)):
                    continue
                key = "".join(texts[k:k + n])
                if key in mapping:
                    texts[k] = mapping[key]
                    for j in range(k + 1, k + n):
                        texts[j] = ""
                    mapped.update(range(k, k + n))
                    k += n
                    break
            else:
                pending.append(k)
                k += 1
        ws = assigned.get(id(t))
        conf = min((w["c"] for w in ws), default=0) if ws else 0
        review = False
        # كلمة الصورة أعرض بكثير من الكلمة المخزّنة = قُرئت مع كلمة مجاورة؛ لا تصلح للمحاذاة
        if ws:
            span = max(w["x1"] for w in ws) - min(w["x0"] for w in ws)
            if span > 1.3 * max(0.5, t["x1"] - t["x0"]) + 2:
                conf = min(conf, 40)
        found = align_units(units, _ocr_letters(ws)) if pending and ws and conf > 40 else None
        letters2, conf2 = "", 0.0
        # قراءة الكلمة وحدها مكبّرة من الصورة: عند الشك، أو للتحقق من كلمة لم تُرَ في قراءة السطر
        risky = any(u[1] and i + 1 < len(units) and not units[i + 1][1] for i, u in enumerate(units))
        if reread and ((pending and (found is None or conf < 70)) or not ws or conf <= 40 or (risky and conf < 80)):
            try:
                text2, conf2 = reread((t["x0"], t.get("itop", t["top"]), t["x1"], t.get("ibot", t["bottom"])))
            except Exception:
                text2, conf2 = "", 0.0
            letters2 = re.sub(r"[\u064B-\u0652\u0640\s.،,:؛]", "", text2)
            if DEBUG:
                print("REREAD", repr(t["text"]), "->", text2, int(conf2))
            found2 = align_units(units, letters2) if letters2 and pending else None
            if found2 is not None and (found is None or conf2 > conf):
                found, conf = found2, conf2
        if pending and found is not None:
            for i1, i2, key, value in found:
                if not any(j in pending for j in range(i1, i2)):
                    continue
                known = {j: mapping[units[j][0]] for j in range(i1, i2) if units[j][1] and units[j][0] in mapping}
                if known and len(value) == i2 - i1:
                    # حرف مقابل حرف: المعروف من المستند يبقى، والمجهول من الصورة
                    for off, j in enumerate(range(i1, i2)):
                        texts[j] = known.get(j, value[off])
                elif known:
                    # المعروف يبقى، ويُستنتج المجهول مما بين حروفه في قراءة الصورة
                    filled = fill_between(range(i1, i2), known, value)
                    if filled is None:
                        continue                       # الصورة تناقض ما تعلّمناه: لا نثق بها هنا
                    for j, txt in filled.items():
                        texts[j] = txt
                else:
                    texts[i1] = value
                    for j in range(i1 + 1, i2):
                        texts[j] = ""
                pending = [j for j in pending if not i1 <= j < i2]
                review = review or conf < 75
        if pending:
            if not ws:
                out.append({**t, "review": True})
                continue
            tail = re.search(r"[،؛؟.!:]+$", t["text"])
            if tail:                                   # ترقيم الكلمة الأصلية (مثل «،،،») يبقى من الملف
                out.append({**t, "text": tail.group(0), "arabic": False, "x0": t["x0"] - 0.2, "x1": t["x0"],
                            "bad": 0, "n": 1, "fixed": True})
            if DEBUG:
                print("WHOLE ", repr(t["text"]), "->", [(w["t"], int(w["c"])) for w in ws], "| pending", pending)
            for w in ws:                               # الكلمة كاملة من الصورة، كل كلمة بموضعها
                used.add(id(w))
                taken.append((w, t))
                w = {**w, "t": w["t"].strip(".،,:؛") or w["t"]}      # الترقيم موجود في الملف أصلاً
                out.append({"text": w["t"], "arabic": bool(AR_CLASS.search(w["t"])), "x0": w["x0"], "x1": w["x1"],
                            "top": t["top"], "bottom": t["bottom"], "size": t["size"], "font": t["font"],
                            "weight": t["weight"], "n": len(w["t"]), "review": w["c"] < 80, "ocr": True})
            continue
        for w in ws or ():
            used.add(id(w))
        fixed = "".join(texts)
        fixed = "".join(c for c in fixed if not (bt.is_mark(c) and suspicious(c)))
        # تحقق أخير بقراءة واضحة للكلمة: نفس الحروف بترتيب آخر (شكل مركّب مخزّن معكوساً)،
        # أو اختلاف في حرف واحد بجوار رمز خاطئ (شكل مركّب أفسد الحرف بعده) → الصورة أصح
        best_conf, best = max((conf, _ocr_letters(ws) if ws else ""), (conf2, letters2))
        mine = re.sub(r"[^\u0621-\u064A]", "", fixed)
        if best_conf >= 55 and best and best != mine and len(best) == len(mine):
            # المواضع المشكوك فيها: ما حُلّ من الصورة (لا مما تعلّمناه)، والحرف السليم بعد رمز خاطئ
            near_bad = set()
            pos = 0
            for idx, (u, txt) in enumerate(zip(units, texts)):
                n = len(re.sub(r"[^\u0621-\u064A]", "", txt))
                if u[1] and idx not in mapped:
                    near_bad.update(range(pos, pos + n))
                if u[1] and idx + 1 < len(units) and not units[idx + 1][1]:
                    near_bad.add(pos + n)
                pos += n
            diff = [i for i, (x, y) in enumerate(zip(mine, best)) if not _same(x, y)]
            swap = len(diff) == 2 and diff[1] == diff[0] + 1 and mine[diff[0]] == best[diff[1]] and mine[diff[1]] == best[diff[0]]
            if (swap and best_conf >= 60) or (len(diff) == 1 and diff[0] in near_bad):
                marks = "".join(c for c in fixed if bt.is_mark(c))
                tail = re.search(r"[^\u0621-\u064A\u064B-\u0652]+$", fixed)
                fixed = best + (marks if marks in ("\u064b",) else "") + (tail.group(0) if tail else "")
        # الصورة أكدت التصحيح: يُحفظ لنفس الكلمة في كل المستند (والأوضح قراءةً يغلب)
        if best and re.sub(r"[^\u0621-\u064A]", "", fixed) == best and len(best) >= 2 and best_conf >= 55:
            prev = memo.get(t["text"])
            if prev is None or best_conf > prev[1]:
                memo[t["text"]] = (fixed, best_conf if best_conf >= 80 or not prev else best_conf)
            # تأكيد بقراءتين مستقلتين متفقتين يعادل قراءة واضحة
            if prev and prev[0] == fixed and prev[1] < 80:
                memo[t["text"]] = (fixed, 80)
        if DEBUG:
            print("REPAIR", repr(t["text"]), "->", fixed, "| ocr", [(w["t"], int(w["c"])) for w in ws or []], "| found", found)
        out.append({**t, "text": fixed, "bad": 0, "review": review, "fixed": True})

    def covered(t):      # وحدة تقع داخل كلمة أُخذت من الصورة لوحدة أخرى: الكلمة تشملها أصلاً
        if t.get("ocr") or t.get("fixed"):
            return False
        cy = (t["top"] + t["bottom"]) / 2
        for w, host in taken:
            if host is not t and host["top"] - 2 <= cy <= host["bottom"] + 2:
                inter = min(w["x1"], t["x1"]) - max(w["x0"], t["x0"])
                if inter < 0.7 * max(0.3, t["x1"] - t["x0"]):
                    continue
                if t["text"].strip() == "" or t.get("bad"):
                    return True
                # كلمة سليمة تُحذف فقط إن كانت كلمة الصورة تحتويها فعلاً (لا لمجرد التداخل)
                mine = re.sub(r"[^\u0621-\u064A]", "", t["text"])
                if t["arabic"] and mine and mine in re.sub(r"[^\u0621-\u064A]", "", w["t"]):
                    return True
        return False
    return [t for t in out if not covered(t)]


def word_gap(chars):
    """إن كانت كلمات الصفحة ملتصقة (الملف لم يخزّن بعض المسافات) نعيد عتبة الفراغ بين الكلمات
    نسبةً لحجم الخط. وإلا 0 (المسافات المخزّنة كافية)."""
    tokens = make_tokens([c for c in chars if not c.get("restored")])     # بدون المسافات المسترجعة: نفس قرار قبل
    long_words = sum(1 for t in tokens if t["arabic"] and t["n"] >= 15)
    # 0.125: الفراغ داخل الكلمة بعد حرف لا يتصل (ا د ر و) يوصل في بعض الخطوط 0.12 من حجم الخط
    # (IBM Plex، Calibri، Sakkal)، والفراغ بين كلمتين بلا مسافة مخزّنة 0.13 فأكثر
    return 0.125 if long_words >= 2 else 0.0


# ---------------------------------------------------------------- tokens & lines

AR_PUNCT = set("\u060c\u061b\u061f\u066a\u066b\u066c\u066d\u06d4")   # ، ؛ ؟ ٪ ٫ ٬ ٭ ۔: ترقيم لا يلتصق بالكلمة
AR_CLASS = re.compile(r"[؀-ٟٮ-ۯۺ-ࣿﭐ-﷿ﹰ-ﻼ]")


def ligature_groups(chars):
    """يجمع الحروف المتتالية التي لها نفس الصندوق تماماً (حرف مركّب واحد في الخط مثل «لا» أو «ين»)."""
    groups = []
    for c in chars:
        g = groups[-1] if groups else None
        if (g and not bt.is_mark(c["c"]) and not bt.is_mark(g[-1]["c"])
                and abs(g[-1]["x0"] - c["x0"]) < 0.05 and abs(g[-1]["x1"] - c["x1"]) < 0.05 and c["x1"] - c["x0"] > 0.5):
            g.append(c)
        else:
            groups.append([c])
    return groups


def ligature_vote(chars):
    """+1 لكل «لا» مخزّنة معكوسة (ألف ثم لام في حرف مركّب واحد)، -1 لكل واحدة سليمة."""
    vote = 0
    for g in ligature_groups([c for c in chars if not c["generated"]]):
        if len(g) == 2:
            a, b = g[0]["c"], g[1]["c"]
            if a in ALEFS and b == "ل":
                vote += 1
            elif a == "ل" and b in ALEFS:
                vote -= 1
    return vote


def arabic_word_text(chars, flip_ligatures=False):
    """حروف كلمة عربية بترتيب الملف → نصها المنطقي.
    الملف يكتب الكلمة غالباً من أول حرف (اليمين)؛ بعض الملفات تعكسها، فنكشف ذلك من المواقع.
    لا نرتّب بالمواقع داخل الكلمة: الحروف المركّبة (لم، لح، لا) تتراكب فوق بعضها."""
    groups = ligature_groups(chars)
    solid = [g for g in groups if not bt.is_mark(g[0]["c"])]
    if not solid:
        return "".join(c["c"] for c in chars)
    centers = [(g[0]["x0"] + g[0]["x1"]) / 2 for g in solid]
    down = sum(1 for a, b in zip(centers, centers[1:]) if b < a - 0.01)
    up = sum(1 for a, b in zip(centers, centers[1:]) if b > a + 0.01)
    reversed_word = up > down
    # بعض الملفات (طباعة Chrome) تخلط داخل الكلمة: جزء بترتيب القراءة وجزء بترتيب الشاشة («ل» ثم «محوّ»).
    # علامتها قفزة لليمين بطول أغلب الكلمة؛ هنا نرتّب الحروف بمواقعها (الحروف المتراكبة لا تقفز هالقفزة)
    width = max(g[0]["x1"] for g in solid) - min(g[0]["x0"] for g in solid)
    mixed = (not reversed_word and down and width > 0 and
             any(b - a > 0.5 * width for a, b in zip(centers, centers[1:])))
    if mixed:
        order = sorted(range(len(solid)), key=lambda k: -centers[k])
        solid = [solid[k] for k in order][::-1]     # الفرع التالي يعكسها: النتيجة من اليمين لليسار
        reversed_word = True

    def text_of(g):
        # حرف مركّب: بعض البرامج (LibreOffice) تخزّن حروفه معكوسة؛ «لا» دائماً لام ثم ألف
        if len(g) > 1:
            cs = [c["c"] for c in g]
            if len(g) == 2 and {cs[0], cs[1]} & ALEFS and "ل" in cs:
                return "ل" + (cs[0] if cs[0] in ALEFS else cs[1])
            if flip_ligatures != reversed_word:
                cs = cs[::-1]
            return "".join(cs)
        return g[0]["c"]

    if reversed_word:
        marks = [g for g in groups if bt.is_mark(g[0]["c"])]
        solid = solid[::-1]
        parts = [text_of(g) if not mixed else "".join(c["c"] for c in g) for g in solid]
        for m in marks:                       # التشكيل يعود لأقرب حرف تحته/فوقه
            mx = (m[0]["x0"] + m[0]["x1"]) / 2
            i = min(range(len(solid)), key=lambda k: 0 if solid[k][0]["x0"] <= mx <= solid[k][0]["x1"]
                    else min(abs(mx - solid[k][0]["x0"]), abs(mx - solid[k][0]["x1"])))
            parts[i] += m[0]["c"]
        return "".join(parts)
    return "".join(text_of(g) for g in groups)     # ترتيب الملف سليم: الحرف ثم تشكيله


ARTICLE_HEADS = {"ا", "وا", "فا", "با", "كا", "وبا", "فبا", "وكا", "فكا", "أا"}


def make_tokens(chars, flip_ligatures=False, split_gap=0.0):
    """حروف الصفحة (بترتيب الملف) → وحدات: كلمة عربية كاملة، أو حرف مفرد (رقم/لاتيني/ترقيم/مسافة)."""
    tokens, cur = [], []

    def close():
        if cur:
            # (التطويل «ـ» لضبط السطر فقط: يبقى أثناء التقطيع حتى لا يُحسب فراغاً، ويُحذف من النص)
            tokens.append({"text": bt.normalize(arabic_word_text(cur, flip_ligatures)).replace("\u0640", ""), "arabic": True,
                           "x0": min(c["x0"] for c in cur), "x1": max(c["x1"] for c in cur),
                           "top": min(c["top"] for c in cur), "bottom": max(c["bottom"] for c in cur),
                           "size": max(c["size"] for c in cur), "font": cur[0]["font"], "weight": cur[0]["weight"],
                           "n": len(cur), "itop": min(c.get("itop", c["top"]) for c in cur),
                           "ibot": max(c.get("ibot", c["bottom"]) for c in cur),
                           "bad": sum(1 for c in cur if suspicious(c["c"]))})
            cur.clear()

    spaces = []                                   # مسافات شوهدت منذ آخر حرف في الكلمة الجارية
    for c in chars:
        if c["generated"]:
            close()
            spaces = []
            continue
        if not c["c"].strip():
            # المسافة لا تقطع الكلمة بترتيب الملف (بعض البرامج تكتبها قبل تنوين الكلمة نفسها)؛ يحسمها موقعها
            tokens.append({"text": " ", "arabic": False, "x0": c["x0"], "x1": c["x1"], "top": c["top"],
                           "bottom": c["bottom"], "size": c["size"], "font": c["font"], "weight": c["weight"], "n": 1})
            spaces.append(((c["x0"] + c["x1"]) / 2, c["x1"] - c["x0"]))
            continue
        if (AR_CLASS.match(c["c"]) and c["c"] not in AR_PUNCT) or suspicious(c["c"]) or (bt.is_mark(c["c"]) and cur):
            if cur:
                size = max(c["size"], 1)
                wx0, wx1 = min(k["x0"] for k in cur), max(k["x1"] for k in cur)
                gap = max(c["x0"] - wx1, wx0 - c["x1"])
                wy = statistics.median((k["top"] + k["bottom"]) / 2 for k in cur)
                other_line = abs((c["top"] + c["bottom"]) / 2 - wy) > size * 0.75
                cc = (c["x0"] + c["x1"]) / 2
                edge = wx0 if cc < (wx0 + wx1) / 2 else wx1          # طرف الكلمة الأقرب للحرف الجديد
                lo, hi = min(cc, edge), max(cc, edge)
                # مسافة حقيقية بين الحرف والكلمة تفصلهما؛ المسافة بلا عرض تُحتسب فقط مع فراغ ظاهر
                # (المسافة قد تتراكب مع ذيل الحرف الأخير، فنقارن امتدادها لا مركزها)
                spaced = any(x - w / 2 - 0.3 <= hi and x + w / 2 + 0.3 >= lo and (w > 0.05 or gap > 0.1 * size)
                             for x, w in spaces)
                if not spaced and split_gap:
                    # لا مسافة مخزّنة: الحرف الذي يتصل بما بعده لا يترك فراغاً داخل الكلمة أبداً،
                    # والذي لا يتصل (ا د ر و ...) يترك فراغاً صغيراً؛ الأكبر منه فراغ بين كلمتين
                    # الحرف اللي قبل الفراغ بترتيب القراءة: بعض الملفات تخزّن الكلمة بترتيب الشاشة (يسار ← يمين)،
                    # فالحرف الجديد يجي يمين الكلمة لا يسارها؛ نحدده بالموقع لا بترتيب الملف
                    letters = [k for k in cur if not bt.is_mark(k["c"])]
                    if cc < (wx0 + wx1) / 2:                # الحرف الجديد يسار الكلمة: يجي بعدها بالقراءة
                        before = min(letters, key=lambda k: k["x0"])["c"][-1] if letters else ""
                        after = c["c"]
                        head = "".join(k["c"] for k in sorted(letters, key=lambda k: -k["x1"]))
                    else:                                    # يمينها: يجي قبلها بالقراءة
                        before = c["c"]
                        after = max(letters, key=lambda k: k["x1"])["c"][:1] if letters else ""
                        head = c["c"]
                    limit = split_gap if before in NON_JOINING else split_gap * 0.55
                    spaced = gap > limit * size
                    # «ال» التعريف لا تنفصل: ألف في أول الكلمة (بعد و/ف/ب/ك إن وُجدت) يليها لام = نفس الكلمة
                    # (وإلا يطلع «ا لملف» و«با لعربي» في الخطوط التي تترك فراغاً واسعاً بعد الألف)
                    if spaced and after == "\u0644" and head in ARTICLE_HEADS and gap < size * 0.3:
                        spaced = False
                if gap > size * 1.2 or other_line or spaced:
                    close()
            cur.append(c)
            spaces = []
            continue
        close()
        spaces = []
        tokens.append({"text": c["c"], "arabic": False, "itop": c.get("itop", c["top"]), "ibot": c.get("ibot", c["bottom"]),
                       "x0": c["x0"], "x1": c["x1"], "top": c["top"], "bottom": c["bottom"],
                       "size": c["size"], "font": c["font"], "weight": c["weight"], "n": 1})
    close()
    return tokens


def group_lines(tokens):
    """يجمع الوحدات في أسطر حسب خط الكتابة."""
    solid = [t for t in tokens if t["text"].strip()]
    for t in tokens:
        t["cy"] = (t["top"] + t["bottom"]) / 2
    lines = []
    for t in sorted(solid, key=lambda t: t["cy"]):
        line = next((l for l in reversed(lines[-4:]) if abs(l["cy"] - t["cy"]) <= max(l["size"], t["size"]) * 0.5), None)
        if line is None:
            lines.append({"tokens": [t], "cy": t["cy"], "size": t["size"] or 10})
        else:
            line["tokens"].append(t)
            ys = sorted(x["cy"] for x in line["tokens"])
            line["cy"] = ys[len(ys) // 2]
            line["size"] = max(line["size"], t["size"] or 0)
    for line in lines:                          # المسافات الحقيقية داخل حدود السطر
        x0 = min(t["x0"] for t in line["tokens"]); x1 = max(t["x1"] for t in line["tokens"])
        line["tokens"] += [t for t in tokens if not t["text"].strip()
                           and abs(t["cy"] - line["cy"]) <= line["size"] * 0.5 and x0 < (t["x0"] + t["x1"]) / 2 < x1]
    return lines


def space_limit(left, right, split_gap):
    """أصغر فراغ (نسبةً لحجم الخط) يُعد مسافة بين وحدتين متجاورتين لا مسافة مخزّنة بينهما."""
    if left["text"].isdigit() and right["text"].isdigit():
        return 0.5
    if (left["text"] in ",." and right["text"].isdigit()) or (right["text"] in ",." and left["text"].isdigit()):
        return 0.5                                 # فاصلة الآلاف والعلامة العشرية داخل الرقم
    if not split_gap or not (left["arabic"] or right["arabic"]):
        return 0.28
    if len(left["text"]) == 1 and left["text"] in "،.:؛,;" or len(right["text"]) == 1 and right["text"] in "،.:؛,;":
        return 0.28                                # الترقيم يلتصق بكلمته
    if right["arabic"]:                            # الكلمة اليمنى تُقرأ أولاً: آخر حروفها يتصل أم لا؟
        last = next((ch for ch in reversed(right["text"]) if not bt.is_mark(ch)), "")
        return split_gap if last in NON_JOINING else split_gap * 0.55
    return split_gap


def build_line(tokens, force_rtl=False, split_gap=0.0):
    """سطر كامل: نص منطقي + صندوق + خط."""
    toks = sorted(tokens, key=lambda t: ((t["x0"] + t["x1"]) / 2, t["x0"]))
    units, last_solid, pending = [], None, None      # pending: مسافة بين وحدتين (عرضها) لم تُحسم بعد
    digit = lambda t: t["text"].isdigit()
    for t in toks:
        if not t["text"].strip():
            if last_solid is not None:
                pending = max(pending or 0.0, t["x1"] - t["x0"])
            continue
        if last_solid is not None:
            size = max(t["size"], last_solid["size"], 1)
            gap = t["x0"] - last_solid["x1"]
            if gap > size * 2.0:
                units.append("\t")                   # فراغ واسع (ولو كُتب بمسافات كثيرة) = جدولة
            elif pending is not None:
                # مسافة حقيقية لها عرض = مسافة. مسافة بلا عرض (تكتبها بعض البرامج عند تغيّر الاتجاه
                # حتى داخل «و500») تُحتسب فقط إن كان بين الوحدتين فراغ ظاهر.
                if pending > 0.05 or gap > size * 0.09:
                    units.append(" ")
            elif (t.get("ocr") or last_solid.get("ocr")) and gap > size * 0.03:
                units.append(" ")                    # كلمة من الصورة: كلمة كاملة
            elif gap > size * space_limit(last_solid, t, split_gap):
                units.append(" ")                    # لا مسافة في الملف: تُستنتج من الفراغ
        # الكلمة غير المؤكدة تُحاط بعلامتين خفيتين ليُظلَّل موضعها هي فقط في Word
        units.append(f"\ue000{t['text']}\ue001" if t.get("review") else t["text"])
        last_solid, pending = t, None
    marked, rtl, vote = bt.visual_to_logical(units, force_rtl)
    solid = [t for t in toks if t["text"].strip()]
    sizes = [t["size"] for t in solid if t["size"]]
    fonts = {}
    for t in solid:
        key = (t["font"], t["weight"])
        fonts[key] = fonts.get(key, 0) + t["n"]
    (font, weight) = max(fonts, key=fonts.get) if fonts else ("", -1)
    return {"marked": marked, "rtl": rtl, "vote": bt.bracket_vote(marked), "tokens": tokens,
            "samples": [[t["text"], round(t["x1"] - t["x0"], 2), t["size"]] for t in solid
                        if t["arabic"] and not t.get("ocr") and not t.get("fixed") and 4 <= t["n"] <= 12][:6],
            "review": any(t.get("review") for t in solid),
            "latin": any(not t["arabic"] and t["text"].isalpha() for t in solid),
            "x0": min(t["x0"] for t in solid), "x1": max(t["x1"] for t in solid),
            "top": min(t["top"] for t in solid), "bottom": max(t["bottom"] for t in solid),
            "size": statistics.median(sizes) if sizes else 12.0, "pdf_font": font, "weight": weight}


def split_by_gaps(tokens, size):
    """أجزاء السطر المفصولة بفراغ كبير (أعمدة جدول، رقم صفحة بالفهرس): كل جزء لحاله."""
    toks = sorted(tokens, key=lambda t: t["x0"])
    groups, cur = [], []
    for t in toks:
        solid = [k for k in cur if k["text"].strip()]
        if t["text"].strip() and solid and t["x0"] - max(k["x1"] for k in solid) > 1.6 * max(size, 6):
            groups.append(cur)
            cur = []
        cur.append(t)
    groups.append(cur)
    return [g for g in groups if any(t["text"].strip() for t in g)]


def quick_lines(pdfium_page, state=None, ocr_words=None, segments=False):
    """قراءة سريعة لأسطر الصفحة (للبحث): بدون جداول ولا خطوط.
    مع state و ocr_words تُصلَّح الرموز الخاطئة كما في التحويل (لنافذة «تعديل النص»).
    يعيد (أسطر [{text, rect}] بنسب من حجم الصفحة، نسبة الحروف المتضررة) أو (None, 0) إن لم يكن فيها نص."""
    if state is not None and ocr_words is not None:
        chars, words, bad, total = prepare(pdfium_page, state, ocr_words, learn=not state.get("prepass"))
    else:
        textpage = pdfium_page.get_textpage()
        try:
            chars = page_chars(textpage)
        finally:
            textpage.close()
        words, bad = [], 0
    if not usable_text(chars):
        return None, 0.0
    height, width = pdfium_page.get_height(), pdfium_page.get_width()
    if state is None or ocr_words is None:
        for c in chars:
            c["top"], c["bottom"] = height - c["y1"], height - c["y0"]
            c["itop"], c["ibot"] = height - c["iy1"], height - c["iy0"]
    solid = [c for c in chars if c["c"].strip() and not c["generated"]]
    damaged = sum(1 for c in solid if suspicious(c["c"])) / max(1, len(solid))
    flip = ligature_vote(chars) > 0
    gap = word_gap(chars)
    tokens = make_tokens(chars, flip, gap)
    if bad and words:
        mapping, pair_map = glyph_map(state.get("glyph_votes", {}))
        per_font = {}
        for c in solid:
            f = per_font.setdefault(c["font"], [0, 0])
            f[0] += 1
            f[1] += suspicious(c["c"])
        bad_fonts = {name for name, (n, b) in per_font.items() if b > 0.5 * n}
        used = set()
        tokens = replace_font_lines(tokens, words, used, bad_fonts)
        tokens = repair_tokens(tokens, words, used, mapping, pair_map,
                               lambda box: ocr_words(None, box), state.setdefault("memo", {}))
    out = []
    for line in group_lines(tokens):
        # segments: لطبقة التحديد — كل جزء من السطر بمكانه (تمديد سطر كامل فوق أعمدة الجدول يزيّح التحديد)
        for part in (split_by_gaps(line["tokens"], line["size"]) if segments else [line["tokens"]]):
            built = build_line(part, False, gap)
            text = text_check.rejoin(bt.balance_brackets(bt.tidy_native(bt.finish(built["marked"], bt.bracket_vote(built["marked"]) > 0))))
            text = text.replace("\ue000", "").replace("\ue001", "").replace("\t", " ")
            if segments:
                text = " ".join(text.split())
            if text:
                item = {"text": text, "rect": [built["x0"] / width, built["top"] / height,
                                               built["x1"] / width, built["bottom"] / height]}
                if segments:                 # مواضع الكلمات: التحديد والتظليل على الكلمة نفسها
                    boxes = text_check.word_boxes(text, [(t["text"], t["x0"], t["x1"]) for t in part if t["text"].strip()],
                                                  built["rtl"])
                    item["wb"] = [[round(b[0] / width, 5), round(b[1] / width, 5)] if b else None for b in boxes]
                out.append(item)
    return out, damaged



def phrases(pdfium_page):
    """عبارات الصفحة (للتسميات: «الاسم الكامل»، «الرقم المدني»...): كل سطر يُقسم عند الفراغات الكبيرة.
    يعيد [{text, x0, x1, top, bottom}] بإحداثيات الصفحة (من الأعلى، بلا تدوير العرض)."""
    textpage = pdfium_page.get_textpage()
    try:
        chars = page_chars(textpage)
    finally:
        textpage.close()
    if not usable_text(chars):
        return []
    height = pdfium_page.get_height()
    for c in chars:
        c["top"], c["bottom"] = height - c["y1"], height - c["y0"]
        c["itop"], c["ibot"] = height - c["iy1"], height - c["iy0"]
    flip = ligature_vote(chars) > 0
    gap = word_gap(chars)
    out = []
    for line in group_lines(make_tokens(chars, flip, gap)):
        toks = sorted(line["tokens"], key=lambda t: t["x0"])
        groups, cur = [], []
        for t in toks:
            solid = [k for k in cur if k["text"].strip()]
            if t["text"].strip() and solid and t["x0"] - max(k["x1"] for k in solid) > 1.6 * max(line["size"], 6):
                groups.append(cur)
                cur = []
            cur.append(t)
        groups.append(cur)
        for g in groups:
            solid = [t for t in g if t["text"].strip()]
            if not solid:
                continue
            built = build_line(g, False, gap)
            text = text_check.rejoin(bt.tidy_native(bt.finish(built["marked"], bt.bracket_vote(built["marked"]) > 0)))
            text = " ".join(text.replace("\ue000", "").replace("\ue001", "").split())
            if text:
                out.append({"text": text, "x0": min(t["x0"] for t in solid), "x1": max(t["x1"] for t in solid),
                            "top": min(t["top"] for t in solid), "bottom": max(t["bottom"] for t in solid)})
    return out

# ---------------------------------------------------------------- tables

def find_tables(mu_page):
    """جداول الصفحة. كل جدول: حدود الأعمدة والصفوف + مستطيلات الخلايا (بالنقاط).
    الحدود تُكشف من صورة الصفحة (تلتقط الخطوط السميكة والمزدوجة كما تُرى)، وما لا تلتقطه
    الصورة من جداول صغيرة يُؤخذ من رسم الملف."""
    tables = []
    try:
        import pymupdf as fitz
        import numpy as np
        import scan_extract
        dpi = 300
        pix = mu_page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
        gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
        k = 72.0 / dpi
        verticals = vector_verticals(mu_page)
        for g in scan_extract.grid_structure(gray, .04):          # جدول صغير ارتفاعه ~7% من الصفحة
            xs, ys = [x * k for x in g["xs"]], [y * k for y in g["ys"]]
            spans = merge_by_vectors(g["spans"], xs, ys, verticals)
            # حد عمود ما توقف عنده ولا خلية (كل الصفوف مدموجة عبره) = خط وهمي من حروف عريضة: يُشال
            used = {c1 + 1 for _r0, _c0, _r1, c1 in spans}
            drop = [b for b in range(1, len(xs) - 1) if b not in used]
            if drop and spans is not g["spans"]:
                shift = lambda c: c - sum(1 for b in drop if b <= c)
                spans = sorted({(r0, shift(c0), r1, shift(c1 + 1) - 1) for r0, c0, r1, c1 in spans})
                xs = [x for i, x in enumerate(xs) if i not in drop]
            cells = [(xs[c0], ys[r0], xs[c1 + 1], ys[r1 + 1]) for r0, c0, r1, c1 in spans]
            tables.append({"bbox": [xs[0], ys[0], xs[-1], ys[-1]], "xs": xs, "ys": ys, "cells": cells})
    except (MemoryError, RuntimeError, ValueError):
        tables = []
    try:
        split_by_fills(mu_page, tables)
    except Exception:
        pass

    def overlaps(b):
        return any(min(b[2], t["bbox"][2]) > max(b[0], t["bbox"][0]) and min(b[3], t["bbox"][3]) > max(b[1], t["bbox"][1])
                   for t in tables)
    try:
        found = mu_page.find_tables(strategy="lines_strict").tables
    except Exception:
        found = []
    for t in found:
        cells = [c for c in t.cells if c]
        if len(cells) < 2 or t.row_count < 1 or t.col_count < 2 or overlaps(t.bbox):
            continue
        xs = cluster([v for c in cells for v in (c[0], c[2])])
        ys = cluster([v for c in cells for v in (c[1], c[3])])
        if len(xs) < 3 or len(ys) < 2:
            continue
        tables.append({"bbox": list(t.bbox), "xs": xs, "ys": ys, "cells": cells})
    return tables


def vector_verticals(mu_page):
    """الخطوط العمودية المرسومة بالملف: [(x، y0، y1)] (خطوط ومستطيلات رفيعة)."""
    out = []
    try:
        for d in mu_page.get_drawings():
            for it in d["items"]:
                if it[0] == "l":
                    a, b = it[1], it[2]
                    if abs(a.x - b.x) < 0.6 and abs(a.y - b.y) > 2:
                        out.append(((a.x + b.x) / 2, min(a.y, b.y), max(a.y, b.y)))
                elif it[0] == "re":
                    r = it[1]
                    if r.width < 2.5 and r.height > 2:
                        out.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
    except Exception:
        return []
    return out


def merge_by_vectors(spans, xs, ys, verticals):
    """صورة الصفحة تشوف حروف العنوان العريض (ا ل) على حد العمود كأنها خط، فينقسم العنوان المدموج
    («جدول ال | كميات والأسعار – العر | ض رقم (1)»). بالملف الرقمي الخطوط مرسومة: إذا خطوط باقي الجدول
    موجودة بالرسم وبين خليتين بنفس الصف ما فيه خط مرسوم، نرجعهم خلية وحدة."""
    if not verticals or len(xs) < 3:
        return spans

    def ruled(x, y0, y1):
        h = max(1e-6, y1 - y0)
        segs = sorted((max(a, y0), min(b, y1)) for vx, a, b in verticals if abs(vx - x) <= 2.0 and b > y0 and a < y1)
        cov, end = 0.0, y0
        for a, b in segs:
            if b > end:
                cov += b - max(a, end)
                end = b
        return cov / h >= 0.6

    # الرسم يأكد خطوط الجدول؟ (حدود الخلايا اللي الصورة شافتها)
    seen = hits = 0
    for r0, c0, r1, c1 in spans:
        if c1 + 1 < len(xs) - 1:
            seen += 1
            hits += ruled(xs[c1 + 1], ys[r0], ys[r1 + 1])
    if seen < 4 or hits < 0.8 * seen:
        return spans
    out, cur = [], None
    by_row = {}
    for sp in spans:
        by_row.setdefault(sp[0], []).append(sp)
    for r in sorted(by_row):
        row = sorted(by_row[r], key=lambda sp: sp[1])
        merged = []
        for sp in row:
            prev = merged[-1] if merged else None
            if (prev and prev[0] == prev[2] == sp[0] == sp[2] and prev[3] + 1 == sp[1]
                    and not ruled(xs[sp[1]], ys[sp[0]], ys[sp[0] + 1])):
                merged[-1] = (prev[0], prev[1], prev[2], sp[3])
            else:
                merged.append(sp)
        out += merged
    return sorted(out)


def split_by_fills(mu_page, tables):
    """صف العنوان الملوّن وتحته خط منقّط أو ما فيه خط: الصورة ما تشوف حد الصف، فينلزق العنوان بأول صف بيانات
    («القسم / القسم الأول» بخلية وحدة). حد التظليل (مستطيلات معبّاة بعرض الخلايا) يعتبر حد صف
    إذا يغطي نص عرض الجدول أو أكثر. يعدّل ys والخلايا بمكانها."""
    if not tables:
        return
    fills = [d["rect"] for d in mu_page.get_drawings() if d.get("fill") is not None and d["rect"].height >= 6]
    for t in tables:
        xs, ys = t["xs"], t["ys"]
        width = xs[-1] - xs[0]
        near_x = lambda v: min(abs(v - x) for x in xs) <= 3.0
        edges = {}
        for r in fills:
            if r.x0 < xs[0] - 3 or r.x1 > xs[-1] + 3 or not near_x(r.x0) or not near_x(r.x1):
                continue                                    # تظليل داخل الخلية (حول النص) مو حد صف
            for y in (r.y0, r.y1):
                if ys[0] + 6 < y < ys[-1] - 6 and min(abs(y - v) for v in ys) > 6:
                    key = next((k for k in edges if abs(k - y) <= 1.5), y)
                    edges[key] = edges.get(key, 0) + (r.x1 - r.x0)
        new = sorted(y for y, w in edges.items() if w >= 0.5 * width)
        if not new:
            continue
        cells = []
        for (x0, y0, x1, y1) in t["cells"]:
            cuts = [y for y in new if y0 + 4 < y < y1 - 4]
            for a, b in zip([y0] + cuts, cuts + [y1]):
                cells.append((x0, a, x1, b))
        t["ys"] = sorted(ys + new)
        t["cells"] = cells


def cluster(values, tol=2.5):
    out = []
    for v in sorted(values):
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(g) / len(g) for g in out]


def nearest(grid, v):
    return min(range(len(grid)), key=lambda i: abs(grid[i] - v))


# ---------------------------------------------------------------- page

def damaged_bands(chars):
    """نطاقات رأسية (من أعلى الصفحة) للأسطر التي فيها رموز خاطئة — نقرأ صورتها فقط لا الصفحة كلها.
    كل نطاق: [أعلى، أسفل، كامل؟] — «كامل» = سطر كل حروفه رموز (يُقرأ بعناية أكبر لأنه يؤخذ من الصورة كله)."""
    rows = []
    for c in chars:
        if not c["c"].strip() or c["generated"]:
            continue
        cy = (c["top"] + c["bottom"]) / 2
        row = next((r for r in rows if r[0] - 1 <= cy <= r[1] + 1), None)
        if row is None:
            rows.append([c["top"], c["bottom"], 0, 0])
            row = rows[-1]
        row[0], row[1] = min(row[0], c["top"]), max(row[1], c["bottom"])
        row[2] += 1
        row[3] += suspicious(c["c"])
    bands = sorted([r[0] - 3, r[1] + 3, r[3] > 0.5 * r[2]] for r in rows if r[3])
    merged = []
    for a, b, full in bands:
        # المتداخلة تُدمج دائماً (وإلا قُرئت الكلمات مرتين)؛ والمتقاربة الجزئية تُقرأ صورةً واحدة
        if merged and (a <= merged[-1][1] or (a <= merged[-1][1] + 30 and not full and not merged[-1][2])):
            merged[-1][1] = max(merged[-1][1], b)
            merged[-1][2] = merged[-1][2] or full
        else:
            merged.append([a, b, full])
    return merged


def damage_bands(pdfium_page):
    """نطاقات الأسطر التي فيها رموز خاطئة (فارغة إن كانت الصفحة سليمة أو كلها صورة)."""
    textpage = pdfium_page.get_textpage()
    try:
        chars = page_chars(textpage)
    finally:
        textpage.close()
    if not usable_text(chars):
        return []
    height = pdfium_page.get_height()
    for c in chars:
        c["top"], c["bottom"] = height - c["y1"], height - c["y0"]
    solid = [c for c in chars if c["c"].strip() and not c["generated"]]
    damaged = sum(1 for c in solid if suspicious(c["c"]))
    if not damaged or damaged > 0.5 * len(solid):
        return []
    return damaged_bands(chars)


def broken_fonts(pdfium_page):
    """خطوط طبقة نصها مكسورة: بعض الخطوط (مثل Sakkal Majalla مع ضبط السطر بالتطويل) تخزّن التطويل «ا»
    وتسقط حروفاً كاملة، فيطلع «بالإشااااع علااااا». علامتها ثلاث ألفات متتالية، وهذا لا يحدث في العربي.
    الحروف الناقصة لا تُستعاد من الملف، فصفحاتها تُقرأ من الصورة."""
    textpage = pdfium_page.get_textpage()
    try:
        chars = page_chars(textpage)
    finally:
        textpage.close()
    per = {}
    for c in chars:
        if not c["generated"] and c["c"].strip():
            per[c["font"]] = per.get(c["font"], "") + c["c"]
    return {name for name, text in per.items() if text.count("ااا") >= 2}


def page_broken_share(pdfium_page, fonts):
    """مثل broken_share لصفحة pdfium."""
    if not fonts:
        return 0.0
    textpage = pdfium_page.get_textpage()
    try:
        chars = page_chars(textpage)
    finally:
        textpage.close()
    return broken_share(chars, fonts)


def broken_share(chars, fonts):
    """نسبة حروف الصفحة المكتوبة بخط طبقة نصه مكسورة."""
    if not fonts:
        return 0.0
    solid = [c for c in chars if c["c"].strip() and not c["generated"]]
    return sum(1 for c in solid if c["font"] in fonts) / max(1, len(solid))


def prepare(pdfium_page, state, ocr_words, learn=True):
    """حروف الصفحة جاهزة + كلمات الصورة للأسطر المتضررة. يضيف أصوات «رمز خاطئ → حرف» إلى state."""
    textpage = pdfium_page.get_textpage()
    try:
        chars = page_chars(textpage)
    finally:
        textpage.close()
    height = pdfium_page.get_height()
    for c in chars:                      # إلى إحداثيات من أعلى الصفحة (مثل PyMuPDF)
        c["top"], c["bottom"] = height - c["y1"], height - c["y0"]
        c["itop"], c["ibot"] = height - c["iy1"], height - c["iy0"]      # حدود الحبر الفعلية
    solid = [c for c in chars if c["c"].strip() and not c["generated"]]
    damaged = sum(1 for c in solid if suspicious(c["c"]))
    words = []
    if damaged and ocr_words is not None and damaged <= 0.5 * len(solid) and usable_text(chars):
        words = ocr_words(damaged_bands(chars))
        if not learn:
            return chars, words, damaged, len(solid)
        flip = state.get("flip_ligatures", False)
        trial = make_tokens(chars, flip, word_gap(chars))
        learn_glyphs(trial, assign_words(trial, words), state.setdefault("glyph_votes", {}))
    return chars, words, damaged, len(solid)


def extract_page(pdfium_page, mu_page, resolve_font, state=None, ocr_words=None, tolerate=False):
    """صفحة رقمية → قائمة كتل (فقرات/عناوين/جداول) بترتيب القراءة، أو None إن لم تصلح طبقة النص."""
    state = state if state is not None else {}
    # (إن سبق مرور التعلّم على المستند كله، لا نصوّت مرة ثانية على نفس الكلمات)
    chars, words, damaged, total = prepare(pdfium_page, state, ocr_words, learn=not state.get("prepass"))
    if not usable_text(chars):
        return None
    if broken_share(chars, state.get("broken_fonts") or broken_fonts(pdfium_page)) > 0.05:
        return None                      # حروف ناقصة من الملف نفسه: الصفحة تُقرأ كصورة
    vote = ligature_vote(chars)
    if vote:
        state["flip_ligatures"] = vote > 0
    flip = state.get("flip_ligatures", False)
    height = pdfium_page.get_height()
    width = pdfium_page.get_width()
    used = set()
    if damaged:
        # طبقة نص متضررة: الرموز التي تعلّمنا حرفها الصحيح تُصلَّح بدقة، والباقي تُستبدل كلمته بقراءة الصورة
        if damaged > 0.5 * total or (ocr_words is None and damaged > 0.02 * total and not tolerate):
            return None                  # تُقرأ الصفحة كلها كصورة
        state["repaired"] = state.get("repaired", 0) + 1
    mapping, pair_map = glyph_map(state.get("glyph_votes", {}))
    per_font = {}
    for c in chars:
        if c["c"].strip() and not c["generated"]:
            f = per_font.setdefault(c["font"], [0, 0])
            f[0] += 1
            f[1] += suspicious(c["c"])
    bad_fonts = {name for name, (n, bad) in per_font.items() if bad > 0.5 * n}
    split_gap = word_gap(chars)

    def tokens_of(some):
        tokens = make_tokens(some, flip, split_gap)
        if damaged:
            tokens = replace_font_lines(tokens, words, used, bad_fonts)
            reread = (lambda box: ocr_words(None, box)) if ocr_words else None
            tokens = repair_tokens(tokens, words, used, mapping, pair_map, reread, state.setdefault("memo", {}))
        if state.get("damaged_doc") and ocr_words:
            # حروف غلط تبدو عربية سليمة لا يكشفها فحص الرموز: نراجع الكلمات غير المعروفة على الصورة
            tokens = text_check.check_tokens(tokens, words, lambda box: ocr_words(None, box),
                                             state.setdefault("checked", {}))
        return tokens

    tables = find_tables(mu_page)
    inside = {}
    free = []
    for c in chars:
        cx, cy = (c["x0"] + c["x1"]) / 2, (c["top"] + c["bottom"]) / 2
        hit = next((i for i, t in enumerate(tables)
                    if t["bbox"][0] - 1 <= cx <= t["bbox"][2] + 1 and t["bbox"][1] - 1 <= cy <= t["bbox"][3] + 1), None)
        if hit is None:
            free.append(c)
        else:
            inside.setdefault(hit, []).append(c)

    items = []          # (top, block)
    votes = 0
    all_lines = []
    for line in group_lines(tokens_of(free)):
        all_lines.append(build_line(line["tokens"], False, split_gap))
    # سطر بلا حروف عربية (أرقام/رموز) ملتصق بالهامش الأيمن في صفحة عربية = تكملة فقرة عربية
    if all_lines:
        page_rtl = sum(1 for l in all_lines if l["rtl"]) * 2 >= len(all_lines)
        lx, rx = min(l["x0"] for l in all_lines), max(l["x1"] for l in all_lines)
        w = max(1.0, rx - lx)
        for i, l in enumerate(all_lines):
            if page_rtl and not l["rtl"] and rx - l["x1"] < w * 0.06 and l["x0"] - lx > w * 0.06:
                all_lines[i] = build_line(l["tokens"], True, split_gap)
    votes += sum(l["vote"] for l in all_lines)

    page_is_rtl = not all_lines or sum(1 for l in all_lines if l["rtl"]) * 2 >= len(all_lines)
    table_blocks = []
    for i, t in enumerate(tables):
        rows, cols = len(t["ys"]) - 1, len(t["xs"]) - 1
        grid = [[{"lines": [], "raw": []} for _ in range(cols)] for _ in range(rows)]
        merges = []
        owner = {}
        for cell in t["cells"]:
            c0, c1 = nearest(t["xs"], cell[0]), nearest(t["xs"], cell[2]) - 1
            r0, r1 = nearest(t["ys"], cell[1]), nearest(t["ys"], cell[3]) - 1
            if c1 < c0 or r1 < r0:
                continue
            if c1 > c0 or r1 > r0:
                merges.append((r0, c0, r1, c1))
            for r in range(r0, r1 + 1):
                for c in range(c0, c1 + 1):
                    owner[(r, c)] = (r0, c0)
        for c in inside.get(i, []):
            cx, cy = (c["x0"] + c["x1"]) / 2, (c["top"] + c["bottom"]) / 2
            col = max(0, min(cols - 1, sum(1 for x in t["xs"][1:-1] if cx > x)))
            row = max(0, min(rows - 1, sum(1 for y in t["ys"][1:-1] if cy > y)))
            r, cc = owner.get((row, col), (row, col))
            grid[r][cc]["raw"].append(c)
        sizes, fonts = [], {}
        for r in range(rows):
            for c in range(cols):
                cell_lines = [build_line(line["tokens"], False, split_gap) for line in group_lines(tokens_of(grid[r][c]["raw"]))]
                if any(l["rtl"] for l in cell_lines):      # خلية عربية: كل أسطرها عربية الاتجاه
                    cell_lines = [l if l["rtl"] else build_line(l["tokens"], True, split_gap) for l in cell_lines]
                for built in cell_lines:
                    votes += built["vote"]
                    grid[r][c]["lines"].append(built)
                    sizes.append(built["size"])
                    key = (built["pdf_font"], built["weight"])
                    fonts[key] = fonts.get(key, 0) + len(built["marked"])
        table_blocks.append((t, grid, merges, sizes, fonts))

    swap = votes > 0

    # ---- فقرات
    for l in all_lines:
        l["mtext"] = text_check.rejoin(bt.tidy_native(bt.finish(l["marked"], swap)))
        l["text"] = l["mtext"].replace("\ue000", "").replace("\ue001", "")
        if re.fullmatch(r"[-–\s]*\d{1,3}[-–\s]*", l["text"]) and (l["top"] > height * 0.9 or l["bottom"] < height * 0.07):
            l["text"] = ""                               # رقم الصفحة في الهامش
        l["font"], l["bold"] = resolve_font(l["pdf_font"], l["weight"], l["text"], l["x1"] - l["x0"], l["size"])
        l["method"], l["confidence"] = "embedded", 1.0
    for block in layout.assemble(all_lines, width):
        items.append((block["bbox"][1], block))

    # ---- جداول
    for index, (t, grid, merges, sizes, fonts) in enumerate(table_blocks, 1):
        rows, cols = len(grid), len(grid[0])
        rtl_votes = sum(1 for r in grid for c in r for l in c["lines"] if l["rtl"])
        latin_votes = sum(1 for r in grid for c in r for l in c["lines"] if not l["rtl"] and l["latin"])
        any_lines = sum(1 for r in grid for c in r for l in c["lines"])
        rtl = rtl_votes >= latin_votes and (rtl_votes > 0 or page_is_rtl)      # الأرقام لا تصوّت
        out_rows = []
        for r in range(rows):
            row = []
            for c in range(cols):
                lines = sorted(grid[r][c]["lines"], key=lambda l: l["top"])
                texts = [text_check.rejoin(bt.balance_brackets(bt.tidy_native(bt.finish(l["marked"], swap).replace("\t", " ")))
                                           .replace("\ue000", "").replace("\ue001", "")) for l in lines]
                texts = [x for x in texts if x]
                if len(texts) > 1 and all(re.fullmatch(r"[\d.,%\-+]+", x) for x in texts):
                    texts = ["".join(texts)]              # مبلغ طويل انكسر على سطرين داخل الخلية
                row.append({"text": " ".join(texts), "lines": texts, "review": any(l.get("review") for l in lines),
                            "bold": bool(lines) and all(is_bold(l) for l in lines),
                            "_top": lines[0]["top"] if lines else None, "_size": lines[0]["size"] if lines else None})
            out_rows.append(list(reversed(row)) if rtl else row)
        if rtl:
            merges = [(r0, cols - 1 - c1, r1, cols - 1 - c0) for r0, c0, r1, c1 in merges]
        merges = join_split_cells(out_rows, merges)
        (pf, pw) = max(fonts, key=fonts.get) if fonts else ("", -1)
        fam, bold = resolve_font(pf, pw, "", 0, 12)
        cell_samples = [x for r in grid for c in r for l in c["lines"] if l["pdf_font"] == pf for x in l["samples"]][:40]
        for row in out_rows:
            for cell in row:
                cell.pop("_top", None)
                cell.pop("_size", None)
        header_rows = 1 if rows > 1 else 0
        block = {"type": "table", "index": index, "columns": cols, "rtl": rtl,
                 "header_rows": header_rows, "merges": [list(m) for m in merges], "rows": out_rows,
                 "widths": [t["xs"][i + 1] - t["xs"][i] for i in range(cols)][::-1 if rtl else 1],
                 "style": {"font": fam, "bold": False, "size": round(statistics.median(sizes) * 2) / 2 if sizes else 11,
                           "method": "embedded", "confidence": 1.0, "lines": any_lines, "chars": 0,
                           "pdf_font": pf, "samples": cell_samples},
                 "bbox": t["bbox"]}
        items.append((t["bbox"][1], block))
    items.sort(key=lambda x: x[0])
    return [b for _, b in items]


def is_bold(line):
    return line["weight"] >= 600 or "bold" in line["pdf_font"].lower()

def join_split_cells(rows, merges):
    """عنوان مدموج على أكثر من عمود والملف ما سجّل الدمج: السطر نفسه ينقسم عند خط العمود («…المراجعة ع | لى الخطوط…»).
    إذا خليتين جنب بعض أول سطر فيهم بنفس الارتفاع، وآخر كلمة بالأولى + أول كلمة بالثانية = كلمة معروفة
    وما وحدة منهم كلمة لحالها، نرجعهم خلية وحدة مدموجة. rows بالترتيب المنطقي (أول عمود = اليمين للعربي)."""
    import lexicon
    merges = list(merges)
    covered = lambda r, c: any(r0 <= r <= r1 and c0 <= c <= c1 for r0, c0, r1, c1 in merges)
    for r, row in enumerate(rows):
        c = 0
        while c + 1 < len(row):
            a, b = row[c], row[c + 1]
            if (a["lines"] and b["lines"] and a["_top"] is not None and b["_top"] is not None
                    and abs(a["_top"] - b["_top"]) <= 0.35 * (a["_size"] or 10) and not covered(r, c) and not covered(r, c + 1)):
                left, right = a["lines"][0].split(), b["lines"][0].split()
                if left and right:
                    w1, w2 = lexicon.core(left[-1]), lexicon.core(right[0])
                    if w1 and w2 and not w1[2] and not w2[0]:
                        joined = lexicon.zipf(w1[1] + w2[1])
                        broken = min(lexicon.zipf(w1[1]), lexicon.zipf(w2[1])) < 2.0 or min(len(w1[1]), len(w2[1])) == 1
                        if joined >= 2.5 and broken:
                            first = a["lines"][0] + b["lines"][0]
                            lines = [first] + a["lines"][1:] + b["lines"][1:]
                            a.update(text=" ".join(lines), lines=lines, review=a["review"] or b["review"],
                                     bold=a["bold"] and b["bold"])
                            row[c + 1] = {**b, "text": "", "lines": [], "review": False}
                            merges.append((r, c, r, c + 1))
                            c += 2
                            continue
            c += 1
    return merges
