# -*- coding: utf-8 -*-
"""ورقة: قارئ ثاني لكلمات السكانر (شغال تلقائي، ينطفي من الإعدادات). كله على الجهاز.

القياس على 1034 سطر وخلية (9 خطوط): كلماته أدق من Tesseract بالخطوط الصعبة، وأرقامه أضعف وبثقة عالية
(«300010512345» ← «380010512345»). لذلك:
- الأرقام والإنجليزي تبقى من قراءتنا دايماً؛ ولا رقم ينكتب من ورقة.
- كلمة كلمة: كلمة معروفة بالقاموس مكان كلمة مقابلة غير معروفة، والباقي (والعلامات والأقواس) مثل ما هو.
- إذا قرت رقم غير رقمنا وهي واثقة: السطر يتعلّم للمراجعة.
"""

import collections
import difflib
import os
import re

import turn
import threading
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL = HERE / "models" / "waraqa-v1.onnx"
ENABLED = False
_LOCK = threading.Lock()
_READER = None
_FAILED = ""
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,")
_MARKS = re.compile("[\u0640\u064b-\u065f\u0670\u200e\u200f]")


def available():
    """النموذج ومكتبة onnxruntime موجودين؟"""
    if not MODEL.is_file():
        return False
    import importlib.util
    return importlib.util.find_spec("onnxruntime") is not None


def reader():
    global _READER, _FAILED
    with _LOCK:
        if _READER is None and not _FAILED:
            try:
                from waraqa_lite.ocr import Waraqa
                _READER = Waraqa(MODEL, threads=max(1, min(4, (os.cpu_count() or 2) // 2)))
            except Exception as error:                 # الخيار يطيح لحاله، والتحويل يكمل بقراءتنا
                _FAILED = str(error)
        return _READER


def active():
    return ENABLED and MODEL.is_file() and reader() is not None


def plain(s):
    return _MARKS.sub("", unicodedata.normalize("NFKC", s)).translate(_DIGITS)


def numbers(s):
    """أرقام النص بشكلها (الفواصل والكسور جزء منها)، وترتيب أجزاء التاريخ ما يهم."""
    out = collections.Counter()
    for n in re.findall(r"\d[\d,.]*(?:/\d[\d,.]*)*", plain(s)):
        out["/".join(sorted(n.rstrip(".,").split("/")))] += 1
    return out


def _letters(s):
    return len(re.findall("[ء-ي]", s))


def _known(word):
    import lexicon
    w = re.sub("[^ء-ي]", "", plain(word))
    if len(w) > 1:
        return lexicon.zipf(w)
    return 3.0 if w and w in "وبم" else 0.0


def _core(word):
    return re.sub("[^ء-ي]", "", plain(word))


def _fixed(token):
    """رقم أو إنجليزي أو علامة لحالها أو فراغ جدولة: يبقى منا بمكانه."""
    return not _core(token) or bool(re.search(r"[\dA-Za-z]", plain(token)))


def merge(ours, other, confidence):
    """(النص المعتمد، يحتاج مراجعة؟). كلمة كلمة بس: أخذ السطر كامل كان يقلب «(3-2)» إلى «(2- 3)»."""
    a, b = _letters(ours), _letters(other)
    if confidence < 0.8 or b < 2:
        return ours, False
    tokens = [t for t in re.sub(r" *\t+ *", " \t", ours).split(" ") if t]      # الجدولة تلزق بالكلمة اللي بعدها
    words = other.split()
    key = lambda w: "#" if _fixed(w) else _core(w)
    out = []
    for op, i, j, k, l in difflib.SequenceMatcher(None, [key(t) for t in tokens], [key(w) for w in words],
                                                  autojunk=False).get_opcodes():
        old, new = tokens[i:j], words[k:l]
        ok = op == "replace" and not any(_fixed(w) for w in old + new)
        if ok:
            ok = (all(_known(w) >= 2 for w in new)
                  and (min(_known(w) for w in old) < 2
                       or (len(old) == len(new) and all(_known(q) > _known(p) + 1 for p, q in zip(old, new))))
                  and difflib.SequenceMatcher(None, "".join(old), "".join(new)).ratio() >= 0.5)
            new = ["\t" + new[0]] + new[1:] if old[0].startswith("\t") else new
            ok = ok and not any(t.startswith("\t") for t in old[1:])
        out += new if ok else old
    text = ours if out == tokens else " ".join(out).replace(" \t", "\t")
    close = abs(a - b) <= max(4, 0.35 * max(a, b))
    latin = re.search("[A-Za-z]", ours + other)
    return text, bool(close and numbers(ours) != numbers(other) and not latin and confidence >= 0.95)


def _sync_words(line, before, after):
    """كلمات السطر بمواضعها (للتحديد والبحث) تاخذ النص الجديد إذا المقابلة كلمة بكلمة."""
    a, b = before.split(), after.split()
    for op, i, j, k, l in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "replace" or j - i != l - k:
            continue
        for old, new in zip(a[i:j], b[k:l]):
            w = next((w for w in line.get("words") or [] if w and w["t"].strip() == old), None)
            if w is not None:
                w["t"] = new


def improve_lines(gray, lines):
    """أسطر المتن: يعدّل النص و«review» في مكانه."""
    todo = [l for l in lines if l.get("text") and not l.get("noise") and _letters(l["text"]) >= 2]
    if not todo or not active():
        return
    crops = []
    for l in todo:
        x0, y0, x1, y1 = (int(v) for v in l["px"])
        h = max(4, y1 - y0)
        crops.append(gray[max(0, y0 - h // 5):y1 + h // 5, max(0, x0 - 14):x1 + 14])
    try:
        turn.give_way()
        got = reader().recognize(crops, split=False)
    except Exception:
        return
    for l, r in zip(todo, got):
        text, doubt = merge(l["text"], r.text, r.confidence)
        if text != l["text"]:
            _sync_words(l, l["text"], text)
            l["text"] = text
        if doubt:
            l["review"] = True


def improve_cells(crops, cells):
    """خلايا الجدول: {text, lines, review}. الخلية الفاضية اللي فيها كلام تنعبّى وتتعلّم للمراجعة."""
    pairs = [(c, d) for c, d in zip(crops, cells) if c.size and min(c.shape[:2]) >= 12
             and (_letters(d["text"]) >= 2 or not d["text"].strip())]
    if not pairs or not active():
        return
    try:
        turn.give_way()
        got = reader().recognize([c for c, _ in pairs])
    except Exception:
        return
    for (_, d), r in zip(pairs, got):
        other = r.text.strip()
        if not d["text"].strip():
            if r.confidence >= 0.9 and 2 <= _letters(other) and not numbers(other) and all(_known(w) >= 2 for w in other.split()):
                d.update(text=" ".join(other.split()), lines=other.splitlines(), review=True)
            continue
        text, doubt = merge(d["text"], other, r.confidence)
        if text != d["text"]:
            rows = [x.strip() for x in text.splitlines() if x.strip()]
            d.update(text=" ".join(rows), lines=rows)
        if doubt:
            d["review"] = True
