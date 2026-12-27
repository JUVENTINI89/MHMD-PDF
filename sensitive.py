# -*- coding: utf-8 -*-
"""MHMD — اكتشاف البيانات الحساسة في نص الصفحة: الرقم المدني، الهواتف، الآيبان، البريد، البطاقات.
يعمل على كلمات الصفحة بمواضعها (من PDF الرقمي)، فيعيد مستطيل كل تطابق لإخفائه نهائياً."""
import re

# الأرقام العربية والفارسية تُقرأ كأرقام عادية (الحرف بحرف، فتبقى المواضع كما هي)
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

KINDS = {
    "civil": "الرقم المدني",
    "phone": "أرقام الهواتف",
    "iban": "أرقام الحسابات (IBAN)",
    "email": "البريد الإلكتروني",
    "card": "أرقام البطاقات البنكية",
}

PATTERNS = {
    # الرقم المدني الكويتي: قرن (2 أو 3) + تاريخ الميلاد YYMMDD + خمسة أرقام
    "civil": re.compile(r"(?<![\dA-Za-z])[23]\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{5}(?![\dA-Za-z])"),
    # هاتف كويتي (8 أرقام تبدأ بـ 2 أو 4 أو 5 أو 6 أو 9) مع مفتاح الدولة اختيارياً
    # (ليس جزءاً من سلسلة أرقام أطول مفصولة بمسافات مثل رقم بطاقة، ولا من رمز مثل «ABCDE2+41234567»)
    "phone": re.compile(r"(?<![\dA-Za-z])(?<!\d[\s-])(?:(?:\+|00)?965[\s-]?|(?<![+/_.#]))"
                        r"[24569]\d{3}[\s-]?\d{4}(?![\s-]?\d)(?![A-Za-z])"),
    "iban": re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,4})?(?![A-Za-z0-9])"),
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "card": re.compile(r"(?<!\d)(?:\d{4}[\s-]?){3}\d{4}(?!\d)"),
}


def _luhn(number):
    digits = [int(c) for c in number if c.isdigit()]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _iban_ok(text):
    """فحص رقم IBAN الرسمي (mod 97)، فلا يُخفى أي رمز إنجليزي يشبهه بالصدفة."""
    s = text.replace(" ", "").upper()
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    try:
        return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1
    except ValueError:
        return False


def find(text, kinds=None):
    """[(kind, start, end, matched_text)] في نص واحد. التطابقات لا تتداخل (الأطول والأدق أولاً)."""
    kinds = [k for k in (kinds or KINDS) if k in PATTERNS]
    plain = (text or "").translate(_DIGITS)
    hits = []
    for kind in ("iban", "card", "email", "civil", "phone"):
        if kind not in kinds:
            continue
        for m in PATTERNS[kind].finditer(plain):
            value = m.group(0)
            if kind == "card" and not _luhn(value):
                continue
            if kind == "iban" and not _iban_ok(value):
                continue
            if any(m.start() < e and s < m.end() for _, s, e, _ in hits):
                continue
            hits.append((kind, m.start(), m.end(), text[m.start():m.end()]))
    return sorted(hits, key=lambda h: h[1])


def mask(value):
    """عرض مختصر للنتيجة في الواجهة بدون كشف الرقم كاملاً."""
    v = value.strip()
    if len(v) <= 6:
        return "•" * len(v)
    return v[:3] + "•" * max(3, len(v) - 6) + v[-3:]


def page_hits(words, kinds=None):
    """words: كلمات الصفحة من PyMuPDF (x0, y0, x1, y1, text, block, line, word).
    يجمع كلمات كل سطر في نص واحد (فيلقى «5555 1234» حتى لو انقسم على كلمتين)،
    ويعيد [{kind, text, rect:(x0,y0,x1,y1)}] بمستطيل الكلمات التي يغطيها التطابق."""
    lines = {}
    for w in words:
        lines.setdefault((w[5], w[6]), []).append(w)
    out = []
    for key in sorted(lines):
        ws = sorted(lines[key], key=lambda w: w[7])
        text, spans = "", []
        for w in ws:
            if text:
                text += " "
            spans.append((len(text), len(text) + len(w[4]), w))
            text += w[4]
        for kind, s, e, value in find(text, kinds):
            covered = [w for a, b, w in spans if a < e and s < b]
            if not covered:
                continue
            out.append({"kind": kind, "text": value,
                        "rect": (min(w[0] for w in covered), min(w[1] for w in covered),
                                 max(w[2] for w in covered), max(w[3] for w in covered))})
    return out
