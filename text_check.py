# -*- coding: utf-8 -*-
"""MHMD — مراجعة كلمات طبقة النص في الملفات المتضررة (v2.6.2).

بعض ملفات «Microsoft Print to PDF» تخزّن حرفاً غلطاً لكنه عربي عادي («البندسية» بدل «الهندسية»)،
فلا يكشفه فحص الرموز. هنا: الكلمة العربية غير الموجودة في القاموس تُقرأ من الصورة، وتُستبدل فقط
بقراءة قريبة وشائعة من الصورة، أو ببديل وحيد من القاموس لعطل معروف. وكل كلمة مشكوك فيها تُعلَّم للمراجعة.
الأرقام والإنجليزي والترقيم لا تُمس إطلاقاً.
"""

import re

import lexicon

ARABIC_RUN = re.compile(r"[ء-ي]+")
MIN_CONFIDENCE = 60
KNOWN_FLOOR = 1.0
CANDIDATE_FLOOR = 2.5


def bare(text):
    return lexicon.DIAC.sub("", text)


def _readings(token, words, reread):
    """قراءات الكلمة من الصورة: [(الحروف العربية، الثقة)]."""
    out = []
    if reread is not None:
        try:
            text, conf = reread((token["x0"], token.get("itop", token["top"]),
                                 token["x1"], token.get("ibot", token["bottom"])))
            out.append((text, conf))
        except Exception:
            pass
    mid = (token["x0"] + token["x1"]) / 2
    width = max(0.5, token["x1"] - token["x0"])
    for w in words or ():
        cy = (w["top"] + w["bottom"]) / 2
        if (token.get("itop", token["top"]) - 2 <= cy <= token.get("ibot", token["bottom"]) + 2
                and w["x0"] <= mid <= w["x1"] and w["x1"] - w["x0"] <= 1.3 * width + 2):
            out.append((w["t"], w["c"]))
    clean = []
    for text, conf in out:
        runs = ARABIC_RUN.findall(bare(text))
        if len(runs) == 1:                     # أكثر من كلمة = القراءة شملت الجار
            clean.append((runs[0], conf))
    return clean


def dots_only(a, b):
    """الفرق حرف واحد من نفس مجموعة الأشكال المتشابهة (ب/ه المتوسطة، ن/ئ ...)."""
    if len(a) != len(b):
        return False
    diff = [(x, y) for x, y in zip(a, b) if x != y]
    return len(diff) == 1 and diff[0][1] in lexicon.CONFUSE.get(diff[0][0], ())


def repaired_by_rule(word):
    """أعطال معروفة في هذه الملفات، والبديل الوحيد منها كلمة شائعة: «ال» مكررة، أو حرف مكرر.
    يعيد كلمة واحدة فقط، وإلا None."""
    options = set()
    if word.startswith("الال"):
        options.add(word[2:])
    if len(word) >= 5:
        for i in range(len(word) - 1):
            if word[i] == word[i + 1]:
                options.add(word[:i] + word[i + 1:])
    good = {w for w in options if lexicon.zipf(w) >= CANDIDATE_FLOOR}
    return good.pop() if len(good) == 1 else None


def swapped_tanween(text, word):
    """«يومايً» مخزّنة معكوسة: الأصل «يومياً»."""
    if "اي\u064b" in "".join(c for c in text) and word.endswith("اي"):
        fixed = word[:-2] + "يا"
        if lexicon.zipf(fixed) >= KNOWN_FLOOR:
            return fixed
    return None


def similar_letter(word):
    """بديل وحيد يختلف بحرف متشابه الشكل وشائع بوضوح («البندسية» ← «الهندسية»)."""
    good = [(w, z) for w, z in lexicon.candidates(word, limit=40) if dots_only(word, w) and z >= 3.0]
    good.sort(key=lambda x: -x[1])
    if good and (len(good) == 1 or good[0][1] - good[1][1] >= 1.0):
        return good[0][0]
    return None


def choose(word, readings):
    """البديل المقبول لكلمة غير معروفة، أو None. الأولوية لقراءة فعلية من الصورة."""
    limit = 1.5 if len(word) <= 4 else 2.0 if len(word) <= 6 else 2.6
    best = None
    for text, conf in readings:
        if conf < MIN_CONFIDENCE or text == word or len(text) != len(word):
            continue
        cost = lexicon.cost(word, text)
        if cost > limit or lexicon.zipf(text) < CANDIDATE_FLOOR:
            continue
        score = (-cost, conf)
        if best is None or score > best[0]:
            best = (score, text)
    if best:
        return best[1]
    return repaired_by_rule(word) or (similar_letter(word) if len(word) >= 6 else None)


def is_fragment(token, tokens):
    """قطعة من كلمة (ملاصقة لحروف عربية أخرى على نفس السطر): لا تُصحَّح وحدها."""
    gap = 0.07 * max(token.get("size") or 10, 1)
    cy = (token["top"] + token["bottom"]) / 2
    for o in tokens:
        if o is token or not o.get("arabic") or abs((o["top"] + o["bottom"]) / 2 - cy) > 0.4 * (token.get("size") or 10):
            continue
        if max(o["x0"] - token["x1"], token["x0"] - o["x1"]) < gap:
            return True
    return False


def _repaired(t):
    return bool(t.get("fixed") or t.get("ocr"))


def trim_repeats(tokens):
    """إصلاح قطعة من كلمة من الصورة قد يعيد معه حروف القطعة المجاورة السليمة، فتتكرر:
    «ال» + «التمنيات» = «الالتمنيات»، «ش» + «شركات» = «ششركات».
    نحذف المكرر فقط إن كانت الكلمة الملتصقة غير موجودة بالقاموس وبعد الحذف تصير كلمة شائعة."""
    arabic = [t for t in tokens if t.get("arabic") and t["text"].strip()]
    drop, change = set(), {}
    # قطعة مُصلَحة تقع داخل كلمة كاملة من الصورة وحروفها جزء منها = مكررة
    for a in arabic:
        for b in arabic:
            if a is b or id(b) in drop or not (_repaired(a) and _repaired(b)):
                continue
            width = max(0.3, a["x1"] - a["x0"])
            inside = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"]) >= 0.7 * width
            same_line = abs((a["top"] + a["bottom"]) - (b["top"] + b["bottom"])) <= (a.get("size") or 10)
            if inside and same_line and len(bare(a["text"])) < len(bare(b["text"])) and bare(a["text"]) in bare(b["text"]):
                drop.add(id(a))
                break
    for right in arabic:
        for left in arabic:
            if right is left or id(right) in drop or id(left) in drop or id(right) in change or id(left) in change:
                continue
            size = max(right.get("size") or 10, 1)
            same_line = abs((right["top"] + right["bottom"]) - (left["top"] + left["bottom"])) <= size
            if not same_line or not -0.12 * size <= right["x0"] - left["x1"] <= 0.07 * size:
                continue
            if not (_repaired(right) or _repaired(left)):
                continue
            first, second = bare(right["text"]), bare(left["text"])       # العربي يبدأ من اليمين
            if not (ARABIC_RUN.fullmatch(first) and ARABIC_RUN.fullmatch(second)):
                continue
            if lexicon.zipf(first + second) >= KNOWN_FLOOR:
                continue
            for k in range(min(len(first), len(second)), 0, -1):
                if first.endswith(second[:k]) and lexicon.zipf(first + second[k:]) >= CANDIDATE_FLOOR:
                    if second[k:]:
                        change[id(left)] = second[k:]
                    else:
                        drop.add(id(left))
                    break
    return [({**t, "text": change[id(t)], "review": True} if id(t) in change else t)
            for t in tokens if id(t) not in drop]


def check_tokens(tokens, words=None, reread=None, memo=None):
    memo = memo if memo is not None else {}
    tokens = trim_repeats(tokens)
    out = []
    for t in tokens:
        if not t.get("arabic"):
            out.append(t)
            continue
        plain = bare(t["text"])
        if "اي\u064b" in t["text"]:
            plain = t["text"]
        runs = ARABIC_RUN.findall(bare(plain))
        if len(runs) != 1 or len(runs[0]) < 3 or lexicon.zipf(runs[0]) >= KNOWN_FLOOR:
            out.append(t)
            continue
        word = runs[0]
        if is_fragment(t, tokens):
            out.append({**t, "review": True})
            continue
        key = ("fix", word)
        better = memo.get(key) or swapped_tanween(plain, word) or choose(word, _readings(t, words, reread))
        if better:
            memo[key] = better
            # المصحَّح يبقى معلَّماً: التصحيح اجتهاد وليس من الملف نفسه
            if "اي\u064b" in plain:
                text = bare(plain).replace(word, better, 1) + "\u064b"
            else:
                text = plain.replace(word, better, 1)
            out.append({**t, "text": text, "review": True, "fixed": True})
        else:
            out.append({**t, "review": True})
    return out


# ------------------------------------------------------------------ كلمات انقسمت بمسافة (2.8.1)
NON_JOINING = set("اأإآدذرزوؤةىء")
MARKERS = ""


def _core(tok):
    """(بداية ترقيم، الكلمة العربية بلا علامات المراجعة، نهاية ترقيم) أو None إذا مو كلمة عربية نظيفة."""
    c = lexicon.core(tok.replace("\ue000", "").replace("\ue001", ""))
    if not c or not re.fullmatch(r"[ء-ي]+", c[1]) or re.search(r"[^\W\d_]", c[0] + c[2]):
        return None                                   # حروف غريبة ملزوقة («أʟʻʔ»): مو شغلنا هني
    return c


def rejoin(text):
    """«برا مج» ← «برامج»، «أعما ل» ← «أعمال»، «الجو ا ئز» ← «الجوائز»، «ا لسيد» ← «السيد»، «ا لانتها ء» ← «الانتهاء».
    ملفات Word المضبوطة بالتطويل (وبعض الخطوط) تخلي فراغ بعد الحرف اللي ما يتصل باللي بعده، فيتقرا كأنه مسافة،
    وقراءة السكانر تفصل الألف عن «ال». الدمج بس إذا: فيه حرف مفرد ما يكون كلمة لحاله، أو الكلمة المدموجة
    أشيع بوضوح من أجزائها. الاختصارات («ص ب») ما تنمس. علامات المراجعة تبقى."""
    if not text or " " not in text:
        return small_fixes(text) if text else text
    toks = text.split(" ")
    cores = [_core(t) for t in toks]
    z = lexicon.zipf
    single = lambda c: c is not None and len(c[1]) == 1
    n = len(toks)
    # حرفين مفردين جنب بعض = اختصار («ص ب»): ما يدخلون بأي دمج
    abbrev = set()
    for i in range(n - 1):
        if single(cores[i]) and single(cores[i + 1]):
            abbrev.update((i, i + 1))
    cands = []
    for i in range(n):
        for span in (2, 3):
            j = i + span
            if j > n:
                break
            parts = cores[i:j]
            if any(c is None for c in parts) or any(k in abbrev for k in range(i, j)):
                break
            if any(c[1] == "و" for c in parts) or parts[0][2] or parts[-1][0] \
                    or any(c[0] or c[2] for c in parts[1:-1]) or any(c[2] for c in parts[:-1]) or any(c[0] for c in parts[1:]):
                break
            # كل فاصل لازم يكون بعد حرف ما يتصل باللي بعده (ا د ذ ر ز و ة ى ء): هني بس الفراغ يبين مسافة
            if not all(a[1][-1] in NON_JOINING for a, b in zip(parts, parts[1:])):
                continue
            word = "".join(c[1] for c in parts)
            score = z(word)
            if any(single(c) for c in parts):
                need = 1.5
            else:
                need = max(2.5, max(z(c[1]) for c in parts) + 0.8)
            if score >= need:
                cands.append((score + 0.01 * span, i, j, word))
    taken = [None] * n
    for score, i, j, word in sorted(cands, reverse=True):     # الأشيع أول، بدون تداخل
        if all(taken[k] is None for k in range(i, j)):
            for k in range(i, j):
                taken[k] = (i, j, word)
    out, i = [], 0
    while i < n:
        if taken[i] and taken[i][0] == i:
            _, j, word = taken[i]
            parts = toks[i:j]
            out.append(("\ue000" if any("\ue000" in p for p in parts) else "") + cores[i][0] + word
                       + cores[j - 1][2] + ("\ue001" if any("\ue001" in p for p in parts) else ""))
            i = j
        else:
            out.append(toks[i])
            i += 1
    return small_fixes(" ".join(out))


MONTHS = ["يناير", "فبراير", "مارس", "ابريل", "أبريل", "مايو", "يونيو", "يوليو", "اغسطس", "أغسطس", "سبتمبر",
          "اكتوبر", "أكتوبر", "نوفمبر", "ديسمبر"]


def _one_off(a, b):
    """حرف واحد مختلف (نفس الطول)."""
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def small_fixes(text):
    """تصحيحات أكيدة بعد القراءة:
    - «ء» بين حرفين بنص الكلمة جاية من التطويل («الموضـــوع» ← «الموضوءع»): تنشال إذا الكلمة بدونها معروفة وبها لا.
    - اسم شهر فيه حرف غلط («اغسطر») والسطر فيه شهر ثاني صحيح ← اسم الشهر."""
    toks = text.split(" ")
    cores = [lexicon.core(t.replace("\ue000", "").replace("\ue001", "")) for t in toks]
    has_month = any(c and c[1] in MONTHS for c in cores)
    for k, c in enumerate(cores):
        if not c or not re.fullmatch(r"[ء-ي]+", c[1]):
            continue
        w = c[1]
        fixed = None
        if "ء" in w[1:-1]:
            bare_w = re.sub(r"(?<=[ء-ي])ء(?=[ء-ي])", "", w)
            if bare_w != w and lexicon.zipf(bare_w) >= 2.5 and lexicon.zipf(w) < 1.0:
                fixed = bare_w
        if not fixed and has_month and w not in MONTHS and lexicon.zipf(w) < 2.0:
            near = [m for m in MONTHS if _one_off(w, m)]
            if len(near) == 1:
                fixed = near[0]
        if not fixed and w == "شي" and not c[0] and not c[2]:
            before = lexicon.core(toks[k - 1]) if k else None
            if not before or before[1] not in ("أي", "اي", "كل", "هذا", "ذا", "اللي", "اي", "بأي", "باي", "وأي", "واي"):
                fixed = "في"                           # «ف» تنقرا «ش» بخط المجلة؛ «شي» العامية ما تجي بالكتب الرسمية
        if fixed:
            toks[k] = toks[k].replace(w, fixed, 1)
    return " ".join(toks)


# ------------------------------------------------------------------ مواضع الكلمات (2.8.3)
_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي",
                       **{chr(0x660 + i): str(i) for i in range(10)}, **{chr(0x6F0 + i): str(i) for i in range(10)}})


def fold_word(s):
    """حروف الكلمة بس (بلا تشكيل ولا تطويل ولا ترقيم) للمطابقة بين نص السطر وقطعه المرسومة."""
    s = re.sub(r"[\u064b-\u065f\u0670\u0640\u200c-\u200f]", "", s or "").translate(_FOLD).lower()
    return re.sub(r"[\W_]", "", s)


def _runs_reversed(parts):
    """بسطر عربي: كل مجموعة متتالية من الأرقام/الإنجليزي ترجع لترتيبها من اليسار لليمين."""
    out, run = [], []
    for p in parts:
        if re.search(r"[\u0621-\u064a]", p):
            out += run[::-1] + [p]
            run = []
        else:
            run.append(p)
    return "".join(out + run[::-1])


def word_boxes(text, pieces, rtl):
    """مواضع كلمات السطر: text.split(" ") ← [x0, x1] لكل كلمة (أو None إذا ما انعرفت).
    pieces: قطع مرسومة [(نص، x0، x1)] بأي ترتيب (أحياناً حرف حرف للأرقام). الكلمة تطابق قطع متتالية
    بترتيب القراءة («برا»+«مج» = «برامج»)، والأرقام والإنجليزي بنص سطر عربي مرسومة من اليسار لليمين."""
    words = text.split(" ")
    items = [(fold_word(t), a, b) for t, a, b in sorted(pieces, key=lambda p: -p[2] if rtl else p[1])]
    items = [x for x in items if x[0]]
    used = [False] * len(items)
    boxes = [None] * len(words)
    j = 0

    def match(fw, k):
        size, m = 0, k
        while m < len(items) and not used[m] and size < len(fw):
            size += len(items[m][0])
            m += 1
            parts = [items[x][0] for x in range(k, m)]
            if size == len(fw) and (_runs_reversed(parts) if rtl else "".join(parts)) == fw:
                return m
        return None

    for wi, w in enumerate(words):
        fw = fold_word(w)
        if not fw:
            continue
        found = None
        for k in list(range(j, min(len(items), j + 8))) + list(range(len(items))):
            if not used[k]:
                m = match(fw, k)
                if m:
                    found = (k, m)
                    break
        if found:
            k, m = found
            boxes[wi] = [min(items[x][1] for x in range(k, m)), max(items[x][2] for x in range(k, m))]
            for x in range(k, m):
                used[x] = True
            j = max(j, m)
    return boxes
