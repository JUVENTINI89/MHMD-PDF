# -*- coding: utf-8 -*-
"""MHMD — طبقة نص مخفية فوق صفحات السكانر (PDF قابل للبحث والنسخ).

النص المقروء (OCR) يُكتب فوق صورة الصفحة بوضع «غير مرئي» (render_mode=3): الصفحة تبقى كما هي
تماماً، لكن البحث (Ctrl+F) والتحديد والنسخ تعمل في أي قارئ PDF.

ملاحظتان:
- الحروف تُكتب بترتيب العرض (من اليسار لليمين) كما تفعل ملفات PDF العربية العادية، فيعيد القارئ
  ترتيبها للقراءة.
- خريطة Unicode للخط تُصحَّح: أشكال العرض (ﻝ ﺍ ﻻ) تُكتب حروفاً عادية (ل ا لا)، وإلا لن يجد البحث شيئاً.
"""

import re
import unicodedata

FONT_NAME = "MHMDOCR"
LTR = re.compile(r"[A-Za-z0-9٠-٩](?:[A-Za-z0-9٠-٩.,/:\-_%@+]*[A-Za-z0-9٠-٩%])?")
MIRROR = str.maketrans("()[]{}<>«»", ")(][}{><»«")


def visual(text):
    """سطر عربي بترتيب القراءة → ترتيب العرض من اليسار لليمين (الأرقام والإنجليزي تبقى كما هي)."""
    parts, pos = [], 0
    for m in LTR.finditer(text):
        if m.start() > pos:
            parts.append((False, text[pos:m.start()]))
        parts.append((True, m.group()))
        pos = m.end()
    if pos < len(text):
        parts.append((False, text[pos:]))
    return "".join(s if ltr else s[::-1].translate(MIRROR) for ltr, s in reversed(parts))


def _write(page, lines, fontfile):
    """يكتب الأسطر على صفحة غير مدوّرة بمقاس الصفحة كما تظهر."""
    import pymupdf as fitz
    font = fitz.Font(fontfile=fontfile)
    W, H = page.rect.width, page.rect.height
    count = 0
    for l in lines:
        text = (l.get("text") or "").strip()
        if not text:
            continue
        x0, y0, x1, y1 = l["rect"]
        r = fitz.Rect(x0 * W, y0 * H, x1 * W, y1 * H)
        if r.width < 2 or r.height < 2:
            continue
        v = visual(text)
        size = max(4.0, r.height * 0.82)
        width = font.text_length(v, size)
        if width <= 0:
            continue
        # خط الأساس قرب أسفل السطر، والعرض يُمدّ ليطابق عرض السطر في الصورة
        try:
            page.insert_text((r.x0, r.y1 - r.height * 0.2), v, fontname=FONT_NAME, fontfile=fontfile, fontsize=size,
                             render_mode=3, morph=(fitz.Point(r.x0, r.y1), fitz.Matrix(r.width / width, 1)))
            count += 1
        except Exception:
            continue
    return count


def add_lines(page, lines, fontfile):
    """lines: [{text, rect}] والمستطيل نسب من الصفحة كما تظهر (بتدويرها). يعيد عدد الأسطر المكتوبة.
    الطبقة تُبنى على صفحة مستقيمة ثم تُركّب فوق الصفحة بنفس تدويرها، فتطابق الصورة في كل الاتجاهات."""
    import pymupdf as fitz
    layer = fitz.open()
    try:
        lp = layer.new_page(width=page.rect.width, height=page.rect.height)
        count = _write(lp, lines, fontfile)
        if count:
            page.show_pdf_page(fitz.Rect(0, 0, page.cropbox.width, page.cropbox.height), layer, 0,
                               rotate=page.rotation, overlay=True, keep_proportion=False)
        return count
    finally:
        layer.close()


def _utf16(hexstr):
    return bytes.fromhex(hexstr).decode("utf-16-be", "replace")


def fix_unicode_maps(doc):
    """بعد subset_fonts: خرائط Unicode لخط الطبقة المخفية تصبح حروفاً عربية عادية."""
    done = set()
    for page in doc:
        for xref, _ext, _type, _base, name, _enc in page.get_fonts():
            if name != FONT_NAME or xref in done:
                continue
            done.add(xref)
            m = re.search(r"/ToUnicode\s+(\d+)\s+0\s+R", doc.xref_object(xref))
            if not m:
                continue
            tx = int(m.group(1))
            src = doc.xref_stream(tx).decode("latin-1")
            pairs = {}
            for block in re.findall(r"beginbfchar(.*?)endbfchar", src, re.S):
                for a, b in re.findall(r"<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>", block):
                    pairs[int(a, 16)] = _utf16(b)
            for block in re.findall(r"beginbfrange(.*?)endbfrange", src, re.S):
                for a, b, c in re.findall(r"<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>", block):
                    a, b, c = int(a, 16), int(b, 16), int(c, 16)
                    for i in range(b - a + 1):
                        pairs[a + i] = chr(c + i)
            if "endcodespacerange" not in src or not pairs:
                continue
            out = []
            for code, u in sorted(pairs.items()):
                if any(0xFB50 <= ord(ch) <= 0xFEFC for ch in u):
                    u = unicodedata.normalize("NFKC", u)
                out.append(f"<{code:04x}> <{u.encode('utf-16-be').hex()}>")
            body = "".join(f"{min(100, len(out) - i)} beginbfchar\n" + "\n".join(out[i:i + 100]) + "\nendbfchar\n"
                           for i in range(0, len(out), 100))
            head = src[:src.index("endcodespacerange") + len("endcodespacerange")] + "\n"
            tail = "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
            doc.update_stream(tx, (head + body + tail).encode("latin-1"))
