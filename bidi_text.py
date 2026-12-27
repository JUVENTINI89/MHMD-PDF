# -*- coding: utf-8 -*-
"""MHMD — إعادة بناء النص العربي بترتيبه المنطقي من مواقع الحروف على الصفحة.

ملفات PDF تخزّن الحروف بمواقعها المرسومة لا بترتيب القراءة. قراءة النص مباشرة من
المكتبات تبعثر الأرقام والأقواس والتنوين داخل السطر العربي. هنا نرتّب الحروف كما تظهر
على الصفحة (من اليسار إلى اليمين) ثم نعكس خوارزمية الاتجاهين (UAX #9) لنحصل على
ترتيب الكتابة الأصلي: العربي من اليمين، والأرقام والإنجليزي من اليسار.

لا يُحذف أي حرف ولا يُصحَّح؛ الترتيب فقط.
"""

import re
import unicodedata

ARABIC_LETTER = re.compile(r"[֐-ࣿיִ-﷿ﹰ-ﻼ]")
PRESENTATION = re.compile(r"[ﭐ-﷿ﹰ-ﻼ]")
DIGIT = re.compile(r"[0-9٠-٩۰-۹]")
NUM_INNER = set(",./:-٫٬")      # فواصل داخل الرقم: 125,480.500 و15/03/2025
NUM_EDGE = set("%٪$#°")               # تلتصق بالرقم: 17.17%
MIRROR = {"(": ")", ")": "(", "[": "]", "]": "[", "{": "}", "}": "{",
          "<": ">", ">": "<", "«": "»", "»": "«"}
OPENERS, CLOSERS = set("([{«"), set(")]}»")
# وحدات قياس تُكتب بعد الرقم: «25 cm» تظهر على الصفحة «cm 25» داخل السطر العربي
UNITS = {"kv", "v", "a", "ka", "kva", "mva", "va", "kw", "mw", "w", "kwh", "mwh", "hz", "mm", "cm", "m", "km",
         "mm2", "kg", "g", "ton", "kd", "usd", "kn", "bar", "c", "l", "ml", "no", "pcs", "nos", "db", "ohm", "ma"}


def normalize(text):
    """أشكال العرض (ﻻ ﷲ ﻛ ...) → حروف عربية عادية، بدون تغيير الترتيب."""
    if PRESENTATION.search(text):
        text = "".join(unicodedata.normalize("NFKC", ch) if PRESENTATION.match(ch) else ch for ch in text)
    return text.replace("­", "").replace("‎", "").replace("‏", "").replace("﻿", "")


def is_mark(ch):
    return unicodedata.category(ch) in ("Mn", "Me") or ch == "ـ" and False


def kind(text):
    """R عربي، L لاتيني، N رقم، S مسافة، O غير ذلك."""
    if not text.strip():
        return "S"                                   # المسافة والجدولة
    if ARABIC_LETTER.search(text) and not DIGIT.fullmatch(text):
        return "R"
    if DIGIT.search(text):
        return "N"
    if any(unicodedata.bidirectional(c) == "L" for c in text):
        return "L"
    return "O"


def has_arabic(text):
    return bool(re.search(r"[؀-ۿﭐ-﷿ﹰ-ﻼ]", text))


def ltr_levels(units):
    """يحدد أي الوحدات تُقرأ من اليسار (أرقام/لاتيني وما يتبعها) داخل سطر عربي.
    units: نصوص الوحدات بترتيب ظهورها من اليسار إلى اليمين."""
    kinds = [kind(u) for u in units]
    n = len(units)
    ltr = [k in ("L", "N") for k in kinds]
    i = 0
    while i < n:
        if not ltr[i]:
            i += 1
            continue
        latin = kinds[i] == "L"
        j = i
        while True:
            k = j + 1
            while k < n and kinds[k] in ("S", "O"):
                k += 1
            if k >= n or kinds[k] not in ("L", "N"):
                break
            gap = units[j + 1:k]
            if not gap:
                ok = True
            elif latin:
                # بعد حرف لاتيني: الفواصل والأرقام تتبعه، إلا «وحدة قياس ثم رقم» فهي رقم كُتب أولاً
                word = "".join(units[i:j + 1]).strip().lower()
                spaced = any(not g.strip() for g in gap)
                if kinds[k] == "N" and spaced:
                    # «Reports) 7» و«cm 25»: الرقم كُتب قبل الكلمة اللاتينية، وليس تابعاً لها
                    ok = not (any(g in MIRROR for g in gap) or (j - i < 5 and word in UNITS))
                else:
                    ok = True
            elif kinds[k] == "L":
                # رقم على يسار كلمة لاتينية بمسافة فقط («8 of 22»): مقطع إنجليزي واحد كُتب هكذا
                ok = all(not g.strip() for g in gap)
            else:                                           # رقم ثم رقم: فاصل واحد فقط بلا مسافات
                ok = kinds[k] == "N" and len(gap) == 1 and gap[0] in NUM_INNER
            if not ok:
                break
            for g in range(j + 1, k):
                ltr[g] = True
            latin = latin or kinds[k] == "L"
            j = k
        # علامة النسبة على يمين الرقم جزء منه؛ التي على يساره علامة عربية تأتي بعده في القراءة
        if j + 1 < n and units[j + 1] in NUM_EDGE:
            ltr[j + 1] = True
        i = j + 1
    return ltr


FAMILY = {"(": 0, ")": 0, "[": 1, "]": 1, "{": 2, "}": 2, "<": 3, ">": 3, "«": 4, "»": 4}
OPEN_OF = {0: "(", 1: "[", 2: "{", 3: "<", 4: "«"}
CLOSE_OF = {0: ")", 1: "]", 2: "}", 3: ">", 4: "»"}


def visual_to_logical(units, force_rtl=False):
    """وحدات بترتيبها المرئي (يسار→يمين) → (نص منطقي، هل السطر عربي، 0).
    الوحدة = كلمة عربية كاملة (بترتيبها المنطقي) أو حرف مفرد؛ لا تنقلب من الداخل.
    أقواس السياق العربي تُعلَّم (\\x00) ليُحسم لاحقاً هل هي مخزّنة بشكلها المرسوم أم بمعناها."""
    units = [normalize(u) for u in units]
    if not force_rtl and not any(kind(u) == "R" for u in units):
        return "".join(units), False, 0
    ltr = ltr_levels(units)
    out, i = [], len(units) - 1
    while i >= 0:
        if ltr[i]:
            j = i
            while j >= 0 and ltr[j]:
                j -= 1
            out.extend(units[j + 1:i + 1])
            i = j
        else:
            out.append(("\x00" + units[i]) if units[i] in MIRROR else units[i])
            i -= 1
    return "".join(out), True, 0


def balance_brackets(text):
    """بعض البرامج تخزّن قوساً بمعناه وآخر بشكله في نفس السطر، فيخرج «(شركة XYZ( ».
    إن لم تتوازن أقواس الفقرة نجعلها تتناوب: فتح ثم إغلاق. الفقرة المتوازنة لا تُمس."""
    for fam, (o, c) in enumerate(zip("([{", ")]}")):
        if o not in text and c not in text:
            continue
        depth, ok = 0, True
        for ch in text:
            if ch == o:
                depth += 1
            elif ch == c:
                depth -= 1
                if depth < 0:
                    ok = False
                    break
        if ok and depth == 0:
            continue
        out, opened = [], False
        for ch in text:
            if ch in (o, c):
                out.append(c if opened else o)
                opened = not opened
            else:
                out.append(ch)
        # فقرة تبدأ بإغلاق قوس فُتح في الصفحة السابقة أو تنتهي بقوس مفتوح: نترك الأصل
        if not opened:
            text = "".join(out)
    return text


def bracket_vote(marked):
    """+1 إن كانت الأقواس العربية بحاجة لقلب، -1 إن كانت سليمة، 0 بلا دليل."""
    seq = [c for prev, c in zip(marked, marked[1:]) if prev == "\x00"]
    first_open = next((i for i, c in enumerate(seq) if c in OPENERS), None)
    first_close = next((i for i, c in enumerate(seq) if c in CLOSERS), None)
    if first_open is None or first_close is None:
        return 0
    return 1 if first_close < first_open else -1


def finish(marked, swap):
    """يزيل علامات الأقواس، ويقلبها إن قرر التصويت ذلك."""
    if swap:
        marked = re.sub("\x00(.)", lambda m: MIRROR.get(m.group(1), m.group(1)), marked)
    return marked.replace("\x00", "")


_SPLIT_DATE = re.compile(r"(?<![\w/.,-])\d{1,4}(?:/ ?\d{1,4}){1,2}(?![\w/])")


def join_split_date(text):
    """تاريخ انقسم بفراغ بين أرقامه بالملف الرقمي، فانقلب ترتيب أجزائه: «02/2026/ 28» ← «28/02/2026»،
    «2026/ 2025» ← «2025/2026». بشرط فيه سنة (19xx/20xx)."""
    def fix(m):
        t = m.group(0)
        if "/ " not in t or not re.search(r"(?<!\d)(?:19|20)\d\d(?!\d)", t):
            return t
        return "/".join(reversed(t.split("/ ")))
    return _SPLIT_DATE.sub(fix, text)


def tidy(text):
    text = re.sub(r"[ \u00a0]*\t[ \u00a0\t]*", "\t", text)      # فراغ واسع في السطر (مثل «المحترم» آخره) يبقى جدولة
    text = re.sub(r"[ \u00a0]+", " ", text).strip(" \u00a0")
    # «%15» بالترتيب المنطقي = ترتيب العرض انقلب: النسبة تنكتب «15%» (وتنعرض «%15» من اليمين)
    text = re.sub(r"(?<![\w%.,])%(\d+(?:[.,\u066b]\d+)*)(?![\d%])", r"\1%", text)
    # « ،15% وتبين» = «15%، وتبين»: الفاصلة اللي بعد الرقم انعرضت قبله
    text = re.sub(r"(?<=\s)\u060c(\d[\d.,]*%?)(?=\s|$)", "\\1\u060c", text)
    return unicodedata.normalize("NFC", text)


def tidy_native(text):
    """tidy + التواريخ المقطوعة (نص الملف الرقمي بس؛ السكانر ينقرا بترتيبه)."""
    return join_split_date(tidy(text))
