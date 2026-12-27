# -*- coding: utf-8 -*-
"""MHMD — تصحيح جدول الحروف (ToUnicode) في ملفات Word العربية قبل قراءة النص.

وورد يحفظ مع الخط جدولاً يقول «هذا الشكل = هذا الحرف»، وفي ملفات كثيرة (خط المجلة مضبوط بالتطويل)
الجدول غلط: التطويل مسجّل «ا» («علاااااا»)، وأشكال حروف وسط الكلمة مسجّلة مسافة فتختفي.
الأشكال المرسومة نفسها صحيحة، فنعرف الحرف من الخط لا من الجدول:
  1) الخط المدمج في الملف فيه جدول cmap للأشكال الأساسية وأشكال العرض (FE8E = ألف نهائية...) — موثوق.
  2) الأشكال الباقية (ه وسطية، «لى»، ...) تُطابَق رسمتها نقطة بنقطة مع خط الجهاز الكامل
     (C:\\Windows\\Fonts) ومن قواعد GSUB فيه نعرف الحرف. لا يُقبل إلا تطابق تام للرسمة.
الشكل اللي ما انعرف يبقى كما هو بالجدول القديم (والإصلاح بالصورة يكمّل بعدين).
لا يغيّر ملف المستخدم: نصلّح نسخة القراءة فقط.
"""

import functools
import hashlib
import io
import re
import unicodedata

TATWEEL = "\u0640"
NBSP = " "                  # المسافة تبقى مسافة


def _norm(s):
    """أشكال العرض العربية (FB50–FDFF، FE70–FEFF) ← حروفها. الباقي كما هو («²» تبقى «²»)."""
    return "".join(unicodedata.normalize("NFKC", c) if "\ufb50" <= c <= "\ufdff" or "\ufe70" <= c <= "\ufeff" else c
                   for c in s)


def _arabic(t):
    return bool(t) and "\u0621" <= t[0] <= "\u064a"


def outline_key(glyf, name):
    g = glyf[name]
    if g.numberOfContours == 0:
        return None
    coords, ends, flags = g.getCoordinates(glyf)
    return hashlib.sha1(repr((list(coords), list(ends), [f & 1 for f in flags])).encode()).hexdigest()


def cmap_text(font):
    """gid → نص من cmap الخط (أشكال العرض تتحول لحروفها الأصلية)."""
    out = {}
    for table in getattr(font.get("cmap"), "tables", []) or []:
        if not table.isUnicode():
            continue
        for cp, name in table.cmap.items():
            if 0xE000 <= cp <= 0xF8FF or cp < 0x20:
                continue
            t = _norm(chr(cp))
            if not t:
                continue
            gid = font.getGlyphID(name)
            old = out.get(gid)
            if old is None or (_arabic(t) and not _arabic(old)) or (len(t) < len(old) and _arabic(t) == _arabic(old)):
                out[gid] = t
    return out


@functools.lru_cache(maxsize=16)
def full_font(path, index=0):
    """خط الجهاز الكامل: رسمة كل شكل → حرفه (من cmap ثم قواعد GSUB). رسمة مشتركة بين حرفين تُترك."""
    from fontTools.ttLib import TTFont
    f = TTFont(path, fontNumber=index) if str(path).lower().endswith(".ttc") else TTFont(path)
    if "glyf" not in f:
        return {}
    text = cmap_text(f)
    gid = f.getGlyphID
    gsub = f["GSUB"].table if "GSUB" in f else None
    changed = True
    while gsub is not None and gsub.LookupList and changed:
        changed = False
        for lk in gsub.LookupList.Lookup:
            for st in lk.SubTable:
                typ = lk.LookupType
                if typ == 7:
                    typ, st = st.ExtensionLookupType, st.ExtSubTable
                pairs = []
                if typ == 1:
                    pairs = [([a], b) for a, b in st.mapping.items()]
                elif typ == 3:
                    pairs = [([a], b) for a, alts in st.alternates.items() for b in alts]
                elif typ == 2:
                    pairs = [([a], seq[0]) for a, seq in st.mapping.items() if seq]
                elif typ == 4:
                    pairs = [([first] + list(lig.Component), lig.LigGlyph)
                             for first, ligs in st.ligatures.items() for lig in ligs]
                for parts, out in pairs:
                    ids = [gid(p) for p in parts]
                    o = gid(out)
                    if o not in text and all(i in text for i in ids):
                        text[o] = "".join(text[i] for i in ids)
                        changed = True
    glyf, order = f["glyf"], f.getGlyphOrder()
    seen = {}
    for g, t in text.items():
        try:
            k = outline_key(glyf, order[g])
        except Exception:
            continue
        if k:
            seen.setdefault(k, set()).add(t)
    by_key = {}
    for k, ts in seen.items():
        if len(ts) == 1:
            by_key[k] = ts.pop()
            continue
        # رسمة مشتركة: «ك» العربية و«ک» الفارسية، «ى» و«ی» ← العربية. حرفين عربيين مختلفين = نتركها
        basic = {t for t in ts if all("\u0621" <= c <= "\u064a" for c in t)}
        if len(basic) == 1:
            by_key[k] = basic.pop()
    return by_key


def system_fonts(base):
    """خط الجهاز بنفس اسم الخط المدمج (SakkalMajalla-Bold → majallab.ttf)."""
    try:
        import font_detect
        idx = font_detect.ps_index()
    except Exception:
        return []
    name = re.sub(r"#([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), base)
    hit = idx.get(name.replace(" ", "").lower())
    if hit:
        return [p for _fam, _bold, p in hit]
    # بالاسم العائلي: «DejaVu Sans Book» / «Arial,Bold»
    want = re.sub(r"[\s,_-]+", "", name).lower()
    bold = "bold" in want
    want = re.sub(r"(bold|regular|book|normal|mt|ps)", "", want)
    out = []
    for entries in idx.values():
        for fam, b, p in entries:
            if re.sub(r"[\s,_-]+", "", fam).lower() == want and bool(b) == bold and p not in out:
                out.append(p)
    return out


# ---------------------------------------------------------------- ToUnicode

_HEX = re.compile(r"<([0-9A-Fa-f]+)>")


def _utf16(h):
    if len(h) % 2:
        h = "0" + h
    try:
        return bytes.fromhex(h).decode("utf-16-be")
    except Exception:
        return None


def parse_cmap(data):
    """ToUnicode → {code: نص} (bfchar وbfrange)."""
    s = data.decode("latin-1")
    out = {}
    for block in re.findall(r"beginbfchar(.*?)endbfchar", s, re.S):
        h = _HEX.findall(block)
        for i in range(0, len(h) - 1, 2):
            t = _utf16(h[i + 1])
            if t is not None:
                out[int(h[i], 16)] = t
    for block in re.findall(r"beginbfrange(.*?)endbfrange", s, re.S):
        for line in re.findall(r"<[0-9A-Fa-f]+>\s*<[0-9A-Fa-f]+>\s*(?:\[[^\]]*\]|<[0-9A-Fa-f]+>)", block):
            h = _HEX.findall(line)
            lo, hi = int(h[0], 16), int(h[1], 16)
            if hi - lo > 0xFFFF:
                continue
            if "[" in line:
                for k, v in enumerate(h[2:]):
                    t = _utf16(v)
                    if t is not None:
                        out[lo + k] = t
            else:
                start = bytes.fromhex(h[2] if len(h[2]) % 2 == 0 else "0" + h[2])
                for k in range(hi - lo + 1):
                    b = bytearray(start)
                    b[-1] = (b[-1] + k) & 0xFF
                    t = _utf16(b.hex())
                    if t is not None:
                        out[lo + k] = t
    return out


def write_cmap(mapping):
    rows = sorted(mapping.items())
    out = ["/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
           "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
           "/CMapName /Adobe-Identity-UCS def", "/CMapType 2 def",
           "1 begincodespacerange", "<0000> <FFFF>", "endcodespacerange"]
    for i in range(0, len(rows), 100):
        chunk = rows[i:i + 100]
        out.append(f"{len(chunk)} beginbfchar")
        out += [f"<{c:04X}> <{t.encode('utf-16-be').hex().upper()}>" for c, t in chunk]
        out.append("endbfchar")
    out += ["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"]
    return "\n".join(out).encode("ascii")


def _ref(doc, xref, key):
    kind, val = doc.xref_get_key(xref, key)
    if kind == "xref":
        ref = int(val.split()[0])
        if key == "DescendantFonts":                   # مرجع لمصفوفة [x 0 R]
            m = re.match(r"\s*\[\s*(\d+)\s+0\s+R", doc.xref_object(ref))
            return int(m.group(1)) if m else ref
        return ref
    if kind == "array":
        m = re.search(r"(\d+)\s+0\s+R", val)
        return int(m.group(1)) if m else 0
    return 0


def font_parts(doc, xref):
    """(xref جدول الحروف، xref ملف الخط) لخط Type0/Identity-H/CIDFontType2، أو None.
    بالنص: وورد يكتب الأجزاء كمراجع، و«Microsoft Print to PDF» يكتبها داخل الخط نفسه."""
    obj = doc.xref_object(xref, compressed=True)
    if "/Type0" not in obj or "/Identity-H" not in obj:
        return None
    m = re.search(r"/ToUnicode\s*(\d+)\s+0\s+R", obj)
    if not m:
        return None
    tu = int(m.group(1))
    d = re.search(r"/DescendantFonts\s*(?:\[\s*)?(\d+)\s+0\s+R", obj)
    desc = doc.xref_object(int(d.group(1)), compressed=True) if d else obj
    inner = re.fullmatch(r"\s*\[\s*(\d+)\s+0\s+R\s*\]\s*", desc)       # «13 0 R» = مصفوفة [14 0 R]
    if inner:
        desc = doc.xref_object(int(inner.group(1)), compressed=True)
    if "/CIDFontType2" not in desc:
        return None
    g = re.search(r"/CIDToGIDMap\s*(/\w+|\d+\s+0\s+R)", desc)
    if g and g.group(1) != "/Identity":
        return None                                   # الرمز ≠ رقم الشكل: ما نقدر نربطهم بأمان
    f = re.search(r"/FontFile2\s*(\d+)\s+0\s+R", desc)
    if not f:
        fd = re.search(r"/FontDescriptor\s*(\d+)\s+0\s+R", desc)
        if fd:
            f = re.search(r"/FontFile2\s*(\d+)\s+0\s+R", doc.xref_object(int(fd.group(1)), compressed=True))
    return (tu, int(f.group(1))) if f else None


def font_fix(doc, xref):
    """(xref جدول الحروف، الجدول الجديد، عدد المصحح) لخط Type0 واحد، أو None."""
    from fontTools.ttLib import TTFont
    info = font_parts(doc, xref)
    if not info:
        return None
    tu, ff = info
    try:
        emb = TTFont(io.BytesIO(doc.xref_stream(ff)))
        old = parse_cmap(doc.xref_stream(tu))
    except Exception:
        return None
    if "glyf" not in emb or not old:
        return None
    order = emb.getGlyphOrder()
    known = cmap_text(emb)
    base = doc.xref_get_key(xref, "BaseFont")[1].lstrip("/").split("+", 1)[-1]
    try:                                               # «Microsoft Print to PDF» يسمي الخطوط F1، F2…: الاسم الحقيقي داخل الخط
        full = emb["name"].getDebugName(4) if "name" in emb else None
    except Exception:
        full = None
    if full and (re.fullmatch(r"F\d+", base) or not system_fonts(base)):
        base = full
    fulls = None
    new, changed = dict(old), 0
    # رموز ناقصة من الجدول: القارئ يحط رقم الشكل نفسه حرف («ʈ» = الشكل 648)، فنضيفها إذا لها رسمة
    glyf = emb["glyf"]
    codes = dict(old)
    for gid, name in enumerate(order):
        if gid not in codes and gid > 0:
            try:
                if glyf[name].numberOfContours != 0:
                    codes[gid] = ""
            except Exception:
                pass
    for code, was in codes.items():
        if code >= len(order):
            continue
        t = known.get(code)
        if t is None:
            if fulls is None:
                fulls = []
                for p in system_fonts(base):
                    try:
                        fulls.append(full_font(p))
                    except Exception:
                        pass
            try:
                k = outline_key(emb["glyf"], order[code])
            except Exception:
                k = None
            t = next((m[k] for m in fulls if k and k in m), None)
        if t is None and was == "\u08ad":
            t = "ف"               # المجلة بـ Print to PDF: «في» تنحفظ «ࢭي»
        empty = emb["glyf"][order[code]].numberOfContours == 0
        if empty and was == " ":
            new[code] = NBSP      # مسافة حقيقية: pdfium يحذف المسافة إذا الحرف اللي بعدها راكب عليها (ضبط وورد)
            continue
        if t and t != was and not empty:
            new[code] = t
            changed += 1
    # خط رموزه خاصة (عناوين) وما انعرف كله: تصليح نصه يخلط حروف صحيحة مع رموز، فالقراءة من الصورة تكرر
    # الكلمة («نيسمدير قسمقسم»). يا ينعرف كله يا نتركه للصورة.
    pua = sum(1 for c in old if len(new.get(c) or "") == 1 and 0xE000 <= ord(new[c]) <= 0xF8FF)
    if pua > 0.2 * len(old):
        return None
    return (tu, new, changed) if changed else None


def fix_document(doc):
    """يصحح جداول الحروف في مستند PyMuPDF مفتوح (في الذاكرة). يرجّع عدد الحروف المصححة."""
    total, done = 0, set()
    for xref in range(1, doc.xref_length()):
        try:
            if doc.xref_get_key(xref, "Type")[1] != "/Font":
                continue
            r = font_fix(doc, xref)
        except Exception:
            continue
        if r and r[0] not in done:
            doc.update_stream(r[0], write_cmap(r[1]))
            done.add(r[0])
            total += r[2]
    return total


def fixed_bytes(data):
    """bytes PDF → bytes بعد التصحيح، أو None إذا ما فيه شي ينصلح."""
    import pymupdf as fitz
    try:
        with fitz.open("pdf", data) as doc:
            if doc.needs_pass or not fix_document(doc):
                return None
            return doc.tobytes(garbage=0, deflate=True)
    except Exception:
        return None


def text_source(local):
    """مسار نسخة القراءة لملف في مجلد العمل: «text.pdf» المصحح بجانبه إذا فيه تصحيح، وإلا الملف نفسه."""
    from pathlib import Path
    local = Path(local)
    fixed = local.with_name(local.stem + ".text.pdf")
    marker = local.with_name(local.stem + ".text.none")
    stamp = f"{local.stat().st_size}:{int(local.stat().st_mtime)}:286"
    if fixed.exists() and fixed.with_suffix(".stamp").exists() and fixed.with_suffix(".stamp").read_text() == stamp:
        return fixed
    if marker.exists() and marker.read_text() == stamp:
        return local
    out = fixed_bytes(local.read_bytes())
    if out is None:
        marker.write_text(stamp)
        return local
    fixed.write_bytes(out)
    fixed.with_suffix(".stamp").write_text(stamp)
    return fixed
