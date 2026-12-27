# -*- coding: utf-8 -*-
"""MHMD — قاموس عربي بتكرار الكلمات لتصحيح قراءة السكانر.

المصدر: قائمة wordfreq العربية (384 ألف كلمة مع شيوعها، رخصة CC-BY-SA 4.0)
+ قاموس Tesseract العربي + كلمات الكتب الرسمية.
الشيوع بمقياس Zipf: 7 = «في»، 3 = كلمة عادية، 1 = نادرة جداً، 0 = غير موجودة.

كلمة مقروءة نادرة أو غير موجودة تُجرّب لها بدائل قريبة (حرف واحد مختلف/زائد/ناقص، أو حرفان متشابهان
بالنقاط)، ولا يُقبل بديل إلا إذا كان أشيع بوضوح ولا يقل شبهاً بصورة الكلمة.
"""

import functools
import gzip
import os
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
DIAC = re.compile(r"[ـً-ْٰ]")
ARABIC_WORD = re.compile(r"^[ء-ي]+$")
LETTERS = "ءآأؤإئابةتثجحخدذرزسشصضطظعغفقكلمنهوىي"
PREFIXES = ["وبال", "وكال", "وفال", "ولل", "وال", "فال", "بال", "كال", "لل", "وب", "ول", "وك", "فب", "فل", "و", "ف", "ب", "ل", "ك"]
GROUPS = ["بتثنيئ", "جحخ", "دذ", "رز", "سش", "صض", "طظ", "عغ", "فق", "هة", "ىي", "اأإآ", "وؤ", "همب"]
CONFUSE = {}
for g in GROUPS:
    for ch in g:
        CONFUSE.setdefault(ch, set()).update(c for c in g if c != ch)
DOMAIN = """
السيد السادة المدير المحترم المحترمين تحية طيبة وبعد الموضوع كتابكم كتابنا كتابهم بالإشارة الإشارة أعلاه نفيدكم علماً
مرفق المرفقات مرفقات التمنيات أطيب للتنسيق والمتابعة هاتف الوثيقة الوثائق المستند المستندات البند البنود
الشروط والمواصفات المواصفات ملحق الإضافية الواجب تقديمها بواسطة المتطلبات أعمال أسبوعين التعديلات بالتعديلات
تزويدكم واستكمال الإجراءات كالتالي المتضمن المتضمنة بتاريخ تاريخ رقم توريد وتركيب المتعلقة المنطقة السعر النهائي
الأسعار كشف شركة للتجارة التوصية استناداً لأحكام المادة قانون
""".split()


@functools.lru_cache(maxsize=1)
def table():
    out = {}
    path = HERE / "lexicon_ara.tsv.gz"
    if path.exists():
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                w, _, z = line.rstrip("\n").partition("\t")
                out[w] = float(z or 1)
    for w in DOMAIN:
        w = DIAC.sub("", w)
        out[w] = max(out.get(w, 0.0), 3.5)
    for w in glossary():
        out[w] = max(out.get(w, 0.0), 4.0)
    return out


def glossary_paths():
    """أماكن قاموس المستخدم: بجانب البرنامج، ومجلد بيانات المستخدم (يبقى بعد التحديث)."""
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "MHMD"
    return [HERE / "custom_glossary.txt", base / "custom_glossary.txt"]


def user_glossary_path():
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "MHMD"
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError:
        return HERE / "custom_glossary.txt"
    return base / "custom_glossary.txt"


def reload_glossary():
    """يعيد تحميل القاموس فوراً بدون إعادة تشغيل البرنامج."""
    glossary.cache_clear()
    table.cache_clear()
    loose_table.cache_clear()
    zipf.cache_clear()


def read_user_glossary():
    p = user_glossary_path()
    try:
        if p.exists():
            return p.read_text(encoding="utf-8-sig")
    except OSError:
        pass
    local = HERE / "custom_glossary.txt"
    if local.exists():
        return local.read_text(encoding="utf-8-sig")
    return "# اكتب كل كلمة أو اسم شركة أو مصطلح في سطر مستقل\n"


def write_user_glossary(text):
    p = user_glossary_path()
    p.write_text((text or "").replace("\r\n", "\n"), encoding="utf-8")
    reload_glossary()
    return len(glossary())


def add_glossary_term(term):
    term = (term or "").strip()
    if not term:
        return len(glossary())
    cur = read_user_glossary()
    existing = {line.split("#", 1)[0].strip() for line in cur.splitlines()}
    if term not in existing:
        sep = "" if not cur or cur.endswith("\n") else "\n"
        cur = f"{cur}{sep}{term}\n"
        return write_user_glossary(cur)
    reload_glossary()
    return len(glossary())


@functools.lru_cache(maxsize=1)
def glossary():
    """كلمات المستخدم (أسماء، شركات، مصطلحات): كل سطر كلمة أو عبارة، و# للتعليق.
    تُعامل ككلمات شائعة جداً: لا تُصحَّح إلى غيرها، ويُصحَّح إليها ما يشبهها."""
    words = set()
    for path in glossary_paths():
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            for w in line.split():
                w = DIAC.sub("", w.strip("،.؛:()[]\"'"))
                if ARABIC_WORD.match(w):
                    words.add(w)
    return frozenset(words)


_LOOSE = str.maketrans("أإآة", "اااه")


def loose(w):
    return w.translate(_LOOSE)


@functools.lru_cache(maxsize=1)
def loose_table():
    out = {}
    for w, z in table().items():
        k = loose(w)
        if z > out.get(k, -1):
            out[k] = z
    return out


@functools.lru_cache(maxsize=300000)
def zipf(word):
    """شيوع الكلمة (0 = غير موجودة). مع السوابق الشائعة إن لم توجد كاملة."""
    w = DIAC.sub("", word)
    t = table()
    if w in t:
        return t[w]
    z = loose_table().get(loose(w), 0.0)
    if z:
        return z - 0.3                 # همزة/تاء مربوطة مختلفة: أقل ثقة
    for p in PREFIXES:
        if w.startswith(p) and len(w) - len(p) >= 3:
            rest = w[len(p):]
            if rest in t:
                return max(0.5, t[rest] - 1.5)
            if p in ("ب", "ل", "ك", "و", "ف", "وب", "ول", "وك", "فب", "فل") and not rest.startswith("ا") and ("ال" + rest) in t:
                return max(0.5, t["ال" + rest] - 1.5)
    return 0.0


def known(word, floor=1.0):
    w = DIAC.sub("", word)
    if not w or not ARABIC_WORD.match(w) or len(w) <= 2:
        return True
    return zipf(w) >= floor


def core(text):
    """«(الشروط،» → ("(", "الشروط", "،")"""
    m = re.fullmatch(r"([^ء-ي]*)([ء-يـً-ْ]+)([^ء-ي]*)", text)
    return (m.group(1), m.group(2), m.group(3)) if m else None


def edits1(word):
    out = set()
    for i in range(len(word) + 1):
        for ch in LETTERS:
            out.add(word[:i] + ch + word[i:])                  # حرف ناقص
        if i < len(word):
            out.add(word[:i] + word[i + 1:])                   # حرف زائد
            for ch in LETTERS:
                out.add(word[:i] + ch + word[i + 1:])          # حرف خطأ
    out.discard(word)
    return out


def confusions2(word):
    out = set()
    chars = list(word)
    for i, a in enumerate(chars):
        for x in CONFUSE.get(a, ()):
            for j in range(i + 1, len(chars)):
                for y in CONFUSE.get(chars[j], ()):
                    c = chars[:]
                    c[i], c[j] = x, y
                    out.add("".join(c))
    return out


def candidates(word, limit=15):
    """بدائل أشيع بوضوح من الكلمة المقروءة: [(الكلمة، شيوعها)] من الأشيع. كلمات القاموس حرفياً فقط."""
    t = table()
    base = zipf(word)
    need = max(2.2, base + 1.5)
    found = {}
    for w in edits1(word):
        z = t.get(w, 0.0)
        if z >= need and len(w) >= 2:
            found[w] = z
    if len(word) >= 4:
        for w in confusions2(word):
            z = t.get(w, 0.0)
            if z >= need + 0.5:
                found[w] = z
    if not found and len(word) >= 5:
        # تغييران في أي حرفين (كلمة طويلة): البديل يجب أن يكون شائعاً
        for a in edits1(word):
            if abs(len(a) - len(word)) > 1:
                continue
            for w in edits1(a):
                z = t.get(w, 0.0)
                if z >= max(2.6, need + 0.3) and abs(len(w) - len(word)) <= 1:
                    found[w] = z
    return sorted(found.items(), key=lambda kv: -kv[1])[:limit]


SOFT = set("اوينهةى")


def cost(a, b):
    """تكلفة تحويل المقروء a إلى البديل b: حرف شبيه بالنقاط رخيص، حرف مختلف غالٍ، وزيادة/نقص حرف لين أرخص."""
    n, m = len(a), len(b)
    d = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        d[i][0] = d[i - 1][0] + (0.7 if a[i - 1] in SOFT else 1.0)
    for j in range(1, m + 1):
        d[0][j] = d[0][j - 1] + (0.7 if b[j - 1] in SOFT else 1.0)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            ca, cb = a[i - 1], b[j - 1]
            sub = 0.0 if ca == cb else (0.4 if cb in CONFUSE.get(ca, ()) else 1.0)
            d[i][j] = min(d[i - 1][j] + (0.7 if ca in SOFT else 1.0),
                          d[i][j - 1] + (0.7 if cb in SOFT else 1.0),
                          d[i - 1][j - 1] + sub)
    return d[n][m]


def best_fix(word, extra=None):
    """أفضل بديل لكلمة نادرة/غير موجودة: (البديل، التكلفة) أو None.
    extra: بدائل من قراءات أخرى للصورة {كلمة: أفضلية}."""
    z0 = zipf(word)
    pool = dict(candidates(word, limit=40))
    for w, bonus in (extra or {}).items():
        if w != word and zipf(w) >= 2.0:
            pool[w] = max(pool.get(w, 0.0), zipf(w)) + bonus
    k = 2.0 if len(word) <= 5 else (1.5 if len(word) <= 8 else 1.1)
    seen = set(extra or {})
    best = None
    for w, z in pool.items():
        c = cost(word, w)
        real = zipf(w)
        if w in seen:
            # بديل قرأناه فعلاً من الصورة: يكفي أن يكون شائعاً وقريباً
            ok = c <= 2.2 and real >= max(2.5, z0 + 1.0)
        else:
            ok = c <= 1.6 and (-k * c + 0.45 * z) > 0.45 * z0 + 0.3
        if not ok:
            continue
        score = -k * c + 0.45 * z
        if best is None or score > best[0]:
            best = (score, w, c)
    return (best[1], best[2]) if best else None
