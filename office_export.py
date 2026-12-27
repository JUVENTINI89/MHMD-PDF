# -*- coding: utf-8 -*-
"""MHMD — تصدير Word وExcel من ناتج محرك mhmd (v0.5.0).

    python office_export.py --md output\\test.md
    python office_export.py --md output\\test.md --font "Sultan normal"

يقرأ test.md وtest.meta.json وtest.review.json (بجانب بعض) ويكتب:
    test.doc.json  نموذج المستند (صفحات ← عناوين/فقرات/جداول، مع علامات المراجعة والخلايا المدمجة)
    test.docx      Word قابل للتعديل: اتجاه عربي، جداول حقيقية، الخلايا المشكوك فيها بالأصفر
    test.xlsx      Excel: كل جدول في ورقة، المبالغ أرقام حقيقية، الخلايا المشكوك فيها بالأصفر مع تعليق

لا يغيّر أي نص أو رقم قرأه المحرك؛ التصدير ينسّق فقط.
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

VERSION = "1.0.0"
DEFAULT_FONT = "Simplified Arabic"
LATIN_FONT = "Times New Roman"   # للأرقام والإنجليزي: بعض الخطوط العربية (مثل Sultan) بلا أرقام سليمة
FLAG = "⚠"
REVIEW_FILL = "FFF2CC"   # أصفر فاتح
HEADER_FILL = "E7E6E6"   # رمادي فاتح

ARABIC_RE = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
# مقطع عربي (مع المسافات وعلامات الترقيم بين كلماته) أو مقطع غير عربي
SCRIPT_SPLIT_RE = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]+(?:[\s.\u060C\u061B/:\-]+[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]+)*|[^؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]+")
NUM_RE = re.compile(r"^-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?$")
PLACEHOLDER_RE = re.compile(r"^(?:عمود|Column)\s*\d+$")
PAGE_RE = re.compile(r"^##\s*(?:الصفحة|Page)\s*(\d+)\s*$")


# ================================================================ model

def split_row(line):
    """سطر جدول Markdown → خلايا (يحترم \\| و&#124;)."""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    cells = re.split(r"(?<!\\)\|", body)
    return [c.replace("\\|", "|").replace("&#124;", "|").strip() for c in cells]


def make_cell(raw):
    flagged = FLAG in raw
    text = raw.replace(FLAG, "")
    lines = [re.sub(r"\s+", " ", x).strip() for x in re.split(r"<br\s*/?>", text)]
    lines = [x for x in lines if x]
    return {"text": " ".join(lines), "lines": lines, "review": flagged}


def number_of(text):
    t = text.strip().replace("٬", ",").replace("٫", ".")
    m = NUM_RE.match(t)
    # رقم يبدأ بصفر (هاتف، رمز) أو أطول من 15 رقماً (رقم كتاب/مرجع): نص، وإلا Excel يحذف الصفر أو يقرّب آخر الأرقام
    # وعدد صحيح طويل بلا فواصل (8 أرقام فأكثر) غالباً رقم كتاب أو هاتف لا مبلغ
    if (not m or re.match(r"^-?0\d", t) or len(re.sub(r"\D", "", t).lstrip("0")) > 15
            or re.fullmatch(r"-?\d{8,}", t)):
        return None
    decimals = len(m.group(1) or "")
    value = float(t.replace(",", "")) if decimals else int(t.replace(",", ""))
    return value, decimals


# كلمة كاملة («مجموعة» و«الإجمالية» ليست صف مجموع)، في خلية قصيرة
TOTAL_RE = re.compile(r"(?<![ء-ي])(?:و?(?:ال)?)(?:[اإ]جمال[يى]|مجموع|جملة)(?![ء-ي])|\b(?:grand |sub ?)?total\b", re.I)


def is_total_label(text):
    text = (text or "").strip()
    return bool(text) and len(text.split()) <= 4 and bool(TOTAL_RE.search(text)) and not number_of(text)
MISMATCH_FILL = "F8CBAD"   # أحمر فاتح


def check_totals(block):
    """صف «الإجمالي/المجموع» في جدول: هل يساوي مجموع الأرقام فوقه؟
    يقبل المجموع الجزئي (من آخر صف إجمالي) أو مجموع كل البنود أو مجموع الإجماليات الجزئية.
    يعلّم الخلية المخالفة بـ cell["total_mismatch"] = [المقروء، المحسوب]، والمطابقة بصيغة SUM، ويعيد عدد المخالفات."""
    rows = block.get("rows") or []
    start = block.get("header_rows", 0)
    found = 0
    for row in rows:
        for cell in row:
            cell.pop("total_mismatch", None)
            cell.pop("sum_rows", None)
            cell.pop("sum_cells", None)
    data, seg, subs = {}, {}, {}
    seg_rows, sub_rows = {}, {}
    for r in range(start, len(rows)):
        row = rows[r]
        is_total = any(is_total_label(c["text"]) for c in row)
        for c, cell in enumerate(row):
            num = number_of(cell["text"] or "")
            if not num:
                continue
            if not is_total:
                for d in (data, seg):
                    d.setdefault(c, []).append(num)
                seg_rows.setdefault(c, []).append(r)
                continue
            options = [v for v in (seg.get(c), data.get(c), subs.get(c)) if v and len(v) >= 2]
            if not options:
                continue
            dec = max([num[1]] + [x[1] for v in options for x in v])
            tol = 10 ** -dec / 2 + 1e-9 if dec else 0.5
            sums = [round(sum(x[0] for x in v), dec) for v in options]
            if all(abs(num[0] - t) > tol for t in sums):
                cell["total_mismatch"] = [num[0], sums[0]]
                found += 1
            else:
                # نربط الخلية بصيغة SUM حقيقية في Excel إذا طابقت المجموع الجزئي المتصل أو مجموع الإجماليات الجزئية
                s_vals = seg.get(c)
                sub_vals = subs.get(c)
                if s_vals and len(s_vals) >= 2 and abs(num[0] - round(sum(x[0] for x in s_vals), dec)) <= tol:
                    rs = seg_rows.get(c) or []
                    if rs:
                        cell["sum_rows"] = [rs[0], rs[-1]]
                elif sub_vals and len(sub_vals) >= 2 and abs(num[0] - round(sum(x[0] for x in sub_vals), dec)) <= tol:
                    rs = sub_rows.get(c) or []
                    if rs:
                        cell["sum_cells"] = list(rs)
            subs.setdefault(c, []).append(num)
            sub_rows.setdefault(c, []).append(r)
        if is_total:
            seg = {}
            seg_rows = {}
    return found


def fmt_number(v):
    return f"{v:,.3f}".rstrip("0").rstrip(".") if isinstance(v, float) and v != int(v) else f"{int(v):,}"


def mismatch_note(cell):
    got, want = cell["total_mismatch"]
    return (f"⚠ المجموع غير مطابق: المكتوب {fmt_number(got)} ومجموع الأرقام فوقه {fmt_number(want)}. "
            "إما خطأ في الأصل أو قراءة رقم غلط — راجعه.")


def merge_groups(pairs, rows, cols):
    """أزواج فهارس مسطّحة (صف×أعمدة) → مستطيلات دمج بالترتيب المادي."""
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for group in pairs:  # المحرك يسجّل أزواجاً أو مجموعات أطول من الخلايا المدمجة
        group = [int(x) for x in (group if isinstance(group, (list, tuple)) else [group])]
        for x in group[1:]:
            parent[find(x)] = find(group[0])
        if group:
            find(group[0])
    groups = {}
    for x in list(parent):
        groups.setdefault(find(x), []).append(x)
    rects = []
    for members in groups.values():
        rs = [m // cols for m in members]
        cs = [m % cols for m in members]
        r0, r1, c0, c1 = min(rs), max(rs), min(cs), max(cs)
        if r1 < rows and (r1 > r0 or c1 > c0):
            rects.append((r0, c0, r1, c1))
    return rects


def guess_header_rows(rows):
    """الصفوف الأولى التي لا تحتوي أي رقم/مبلغ = رأس الجدول (حتى 3)."""
    n = 0
    for row in rows[:3]:
        if any(number_of(c["text"]) for c in row if c["text"]):
            break
        n += 1
    if n >= min(3, len(rows)):      # لا أرقام في أي صف: الصف الأول فقط رأس
        n = 1
    return max(1, n) if len(rows) > 1 else 0


def build_model(md_text, meta=None, source=None):
    meta = meta or {}
    tables_meta = meta.get("tables", {})
    pages, page, table_lines = [], None, []
    para = []

    def flush_para():
        if para and page is not None:
            text = " ".join(para).strip()
            if text:
                page["blocks"].append({"type": "paragraph", "text": text})
        para.clear()

    def flush_table():
        if not table_lines or page is None:
            table_lines.clear()
            return
        rows = [split_row(x) for x in table_lines]
        rows = [r for r in rows if not all(re.fullmatch(r":?-{3,}:?", c) for c in r if c)]
        if rows and all(PLACEHOLDER_RE.match(c) for c in rows[0] if c):
            rows = rows[1:]
        width = max((len(r) for r in rows), default=0)
        physical = [[make_cell(c) for c in r + [""] * (width - len(r))] for r in rows]
        index = sum(1 for b in page["blocks"] if b["type"] == "table") + 1
        info = next((t for t in tables_meta.get(str(page["page"]), []) if isinstance(t, dict) and t.get("table_index") == index), {})
        merges = merge_groups(info.get("merged_cells", []), len(physical), width) if info.get("columns") == width else []
        # ترتيب القراءة العربي: العمود الأول = أقصى اليمين في الصورة
        logical = [list(reversed(r)) for r in physical]
        merges = [(r0, width - 1 - c1, r1, width - 1 - c0) for r0, c0, r1, c1 in merges]
        page["blocks"].append({
            "type": "table", "index": index, "columns": width,
            "header_rows": guess_header_rows(logical),
            "merges": [list(m) for m in merges], "rows": logical,
        })
        table_lines.clear()

    for line in md_text.lstrip("﻿").splitlines():
        s = line.strip()
        m = PAGE_RE.match(s)
        if m:
            flush_para(); flush_table()
            page = {"page": int(m.group(1)), "blocks": []}
            pages.append(page)
            continue
        if page is None:
            continue
        if s.startswith("|"):
            flush_para()
            table_lines.append(s)
            continue
        flush_table()
        if not s or s == "---" or s.startswith(">") or s.startswith("<!--"):
            flush_para()
            continue
        h = re.match(r"^(#{3,6})\s+(.*)$", s)
        if h:
            flush_para()
            page["blocks"].append({"type": "heading", "text": h.group(2).strip()})
            continue
        para.append(s)
    flush_para(); flush_table()
    return {"version": VERSION, "source": source or meta.get("source"), "engine_version": meta.get("version"),
            "column_order": "rtl-logical (first column = rightmost in the image)", "pages": pages}


# ================================================================ formatting (fonts/sizes/bold)

WORD_SIZES = [8, 9, 10, 10.5, 11, 12, 13, 14, 16, 18, 20, 22, 24, 26, 28]
NO_LATIN_GLYPHS = ("Sultan",)   # خطوط عربية قديمة بلا أرقام/لاتيني سليمة


def _words(t):
    return {w for w in re.sub(r"[^\w\s]", " ", t).split() if len(w) > 1}


def _signature(l):
    return (l["font"], bool(l["bold"]), round(l["size"]))


def split_by_style(block, lines):
    """يقسم نص الكتلة عند الحدود بين أسطر مختلفة الخط/العريض/الحجم (±1).
    موضع القطع = أول ظهور لأول كلمتين من السطر التالي داخل النص. بدون تطابق واضح: لا تقسيم."""
    if len(lines) < 2:
        return None
    lines = sorted(lines, key=lambda l: (l["bbox"][1], -l["bbox"][2]))
    text, cuts, start = block["text"], [], 0
    for prev, cur in zip(lines, lines[1:]):
        a, b = _signature(prev), _signature(cur)
        if a[:2] == b[:2]:
            continue  # الحجم وحده لا يكفي للتقسيم: تقديره في الممسوح فيه ضجيج
        if min(prev.get("confidence", 1), cur.get("confidence", 1)) < 0.5:
            continue
        words = cur["text"].split()[:2]
        if not words:
            continue
        m = re.compile(r"\s*".join(re.escape(w) for w in words)).search(text, start + 1)
        if m:
            cuts.append((m.start(), cur)); start = m.start()
    if not cuts:
        return None
    pieces, prev_cut = [], 0
    for pos, _ in cuts:
        pieces.append(text[prev_cut:pos]); prev_cut = pos
    pieces.append(text[prev_cut:])
    bounds = [0] + [lines.index(c) for _, c in cuts] + [len(lines)]
    out = []
    for i, piece in enumerate(pieces):
        if piece.strip():
            out.append(({**block, "text": piece.strip()}, lines[bounds[i]:bounds[i + 1]]))
    return out if len(out) > 1 else None


def attach_styles(model, pdf, pages=None, meta=None):
    """يكتشف الخط/الحجم/العريض لكل سطر في الـPDF الأصلي ويربطه بفقرات وجداول النموذج.
    كل كتلة تأخذ «style» = الخط الغالب في أسطرها. لا يغيّر أي نص."""
    import statistics
    import font_detect as fd
    pages = pages or [p["page"] for p in model["pages"]]
    try:
        detected = fd.detect(pdf, pages)
    except Exception as error:  # Tesseract أو النموذج غير متوفر: نكمل بالخط الافتراضي
        model["styles_error"] = str(error)
        return model
    tables_meta = (meta or {}).get("tables", {})
    all_lines = []
    for pi, page in zip(pages, model["pages"]):
        lines = [l for l in detected.get(pi, []) if l.get("font")]
        regions = []
        for t in tables_meta.get(str(page["page"]), []) if isinstance(tables_meta.get(str(page["page"])), list) else []:
            x0, y0, x1, y1 = t.get("bbox_pixels", [0, 0, 0, 0])
            regions.append((t.get("table_index"), [v * 72 / 300 for v in (x0, y0, x1, y1)]))
        text_blocks = [b for b in page["blocks"] if b["type"] in ("heading", "paragraph")]
        assigned = {id(b): [] for b in page["blocks"]}
        for l in lines:
            cx, cy = (l["bbox"][0] + l["bbox"][2]) / 2, (l["bbox"][1] + l["bbox"][3]) / 2
            hit = next((i for i, (x0, y0, x1, y1) in regions if x0 <= cx <= x1 and y0 <= cy <= y1), None)
            if hit is not None:
                tb = next((b for b in page["blocks"] if b["type"] == "table" and b["index"] == hit), None)
                if tb:
                    assigned[id(tb)].append(l); all_lines.append(l)
                continue
            lw = _words(l["text"])
            if not lw or not text_blocks:
                continue
            best = max(text_blocks, key=lambda b: len(lw & _words(b["text"])) / len(lw))
            if len(lw & _words(best["text"])) / len(lw) >= 0.4:
                assigned[id(best)].append(l); all_lines.append(l)
        # فقرة تجمع أسطراً بخطوط مختلفة (عنوان + متن مثلاً) تُقسم عند كل تغيّر في الخط
        new_blocks = []
        for b in page["blocks"]:
            parts = split_by_style(b, assigned[id(b)]) if b["type"] in ("heading", "paragraph") else None
            if parts:
                for nb, ls in parts:
                    assigned[id(nb)] = ls
                new_blocks += [nb for nb, _ in parts]
            else:
                new_blocks.append(b)
        page["blocks"] = new_blocks
        for b in page["blocks"]:
            ls = assigned[id(b)]
            if not ls:
                continue
            key = fd.dominant(ls)
            same = [l for l in ls if (l["font"], l["bold"]) == key] or ls
            b["style"] = {"font": key[0], "bold": bool(key[1]),
                          "size": statistics.median(l["size"] for l in same),
                          "lines": len(ls), "method": ls[0].get("method"),
                          "confidence": round(statistics.mean(l.get("confidence", 1) for l in same), 3),
                          "chars": sum(len(l["text"]) for l in ls)}
    # توحيد على مستوى المستند: الكتب الرسمية لها خط متن واحد وحجم واحد.
    # خط/حجم المتن = الغالب (بعدد الحروف) في الفقرات؛ الفقرة غير الواثقة تأخذ خط المتن،
    # والحجم القريب (±2.5) يأخذ حجم المتن. العناوين والعريض الواضح يبقون كما هم.
    paras = [b["style"] for p in model["pages"] for b in p["blocks"]
             if b["type"] == "paragraph" and b.get("style") and b["style"].get("method") != "embedded"]
    if paras:
        fam_w, size_w = {}, {}
        for st in paras:
            fam_w[st["font"]] = fam_w.get(st["font"], 0) + st["chars"]
            size_w[round(st["size"])] = size_w.get(round(st["size"]), 0) + st["chars"]
        body_font, body_size = max(fam_w, key=fam_w.get), max(size_w, key=size_w.get)
        model["body"] = {"font": body_font, "size": body_size}
        for p in model["pages"]:
            for b in p["blocks"]:
                st = b.get("style")
                if not st or st.get("method") == "embedded":
                    continue
                if b["type"] in ("paragraph", "table") and st["font"] != body_font and st["confidence"] < 0.75:
                    st["font"] = body_font
                if abs(st["size"] - body_size) <= 2.5:
                    st["size"] = body_size
    for p in model["pages"]:
        for b in p["blocks"]:
            st = b.get("style")
            if st:
                st["size"] = min(WORD_SIZES, key=lambda z: abs(z - st["size"]))
    return model


# ================================================================ Word

def split_runs(text):
    """نص منطقي → [(مقطع، هل هو يسار-لليمين)]. الأرقام واللاتيني مقاطع LTR؛ العربي وما حوله من
    مسافات وأقواس وترقيم مقاطع RTL، فلا تنقلب الأقواس ولا تقفز النقطة لأول السطر في Word."""
    import bidi_text as bt
    chars = list(text)
    if not bt.has_arabic(text):
        return [(text, True)] if text else []
    ltr = bt.ltr_levels(chars)
    out = []
    for ch, flag in zip(chars, ltr):
        if out and out[-1][1] == flag:
            out[-1][0] += ch
        else:
            out.append([ch, flag])
    return [(t, f) for t, f in out]


def export_docx(model, path, font, latin_font=LATIN_FONT, flowing=False, template=None):
    """flowing: «Word للتحرير» — صفحات السكانر بفقرات عادية متتابعة بدل الأماكن الثابتة (أسهل في الكتابة والإضافة)."""
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Emu, Pt

    def el(tag, **attrs):
        e = OxmlElement(tag)
        for k, v in attrs.items():
            e.set(qn("w:" + k), str(v))
        return e

    def set_fonts(rpr, size=None, bold=False, name=None, latin=None):
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            rpr.insert(0, fonts)
        for k in ("w:ascii", "w:hAnsi", "w:eastAsia"):
            fonts.set(qn(k), latin or name or latin_font)
        fonts.set(qn("w:cs"), name or font)
        if bold:
            rpr.append(el("w:b"))
            rpr.append(el("w:bCs"))
        if size:
            rpr.append(el("w:sz", val=int(round(size * 2))))
            rpr.append(el("w:szCs", val=int(round(size * 2))))

    def format_paragraph(p, rtl=True, align="right", before=0.0, after=3.0, page_break=False, pitch=0.0,
                         indent=None, kashida=None):
        ppr = p._p.get_or_add_pPr()
        for child in list(ppr):
            ppr.remove(child)
        if page_break:
            ppr.append(el("w:pageBreakBefore"))
        if rtl:
            ppr.append(el("w:bidi"))
        if pitch:        # تباعد الأسطر كما في الأصل، فتبقى الصفحة بنفس طولها
            ppr.append(el("w:spacing", before=int(before * 20), after=int(after * 20), line=int(pitch * 20), lineRule="exact"))
        else:
            ppr.append(el("w:spacing", before=int(before * 20), after=int(after * 20)))
        if indent and (indent[0] or indent[1]):       # (بداية السطر، نهايته) بالنقاط
            # w:left/w:right = بداية/نهاية السطر في الفقرة العربية (ECMA-376 §17.3.1.12)
            ppr.append(el("w:ind", left=int(indent[0] * 20), right=int(indent[1] * 20)))
        # start = بداية السطر (اليمين في الفقرة العربية)
        natural = "right" if rtl else "left"
        val = {"center": "center", "both": "both"}.get(align, "start" if align == natural else "end")
        if val == "both" and kashida:
            val = kashida + "Kashida"                   # ضبط بالتطويل كالأصل
        ppr.append(el("w:jc", val=val))

    def add_text(p, text, size=12, bold=False, style=None, highlight=False):
        """النص نفسه لا يتغير؛ يُقسم فقط إلى مقاطع اتجاه حتى يعرضه Word كما في الأصل."""
        fam = (style or {}).get("font") or font
        latin = latin_font if fam.startswith(NO_LATIN_GLYPHS) else fam
        bold = bold or bool((style or {}).get("bold"))
        under = bool((style or {}).get("underline"))
        for chunk, is_ltr in split_runs(text):
            r = p.add_run(chunk)
            rpr = r._r.get_or_add_rPr()
            set_fonts(rpr, size=size, bold=bold, name=fam, latin=latin)
            if under:
                rpr.append(el("w:u", val="single"))
            if highlight:
                rpr.append(el("w:highlight", val="yellow"))
            if not is_ltr:
                rpr.append(el("w:rtl"))
            for t in r._r.findall(qn("w:t")):
                t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")

    def shade(cell, fill):
        cell._tc.get_or_add_tcPr().append(el("w:shd", val="clear", color="auto", fill=fill))

    def fallback_widths(block, total, size_pt):
        """بدون قياسات من الأصل: أعمدة المبالغ لا تنكسر؛ الباقي حسب طول النص."""
        unit = size_pt * 0.55
        mins, weights = [], []
        for c in range(block["columns"]):
            cells = [row[c] for row in block["rows"]]
            longest = max((len(w) for x in cells for w in x["text"].split()), default=2)
            mins.append(longest * unit + 10)
            weights.append(min(30, max((len(x["text"]) for x in cells), default=4)))
        spare = max(0.0, total - sum(mins))
        wsum = sum(weights) or 1
        return [m + spare * w / wsum for m, w in zip(mins, weights)]

    doc = Document(template)
    if template:
        for child in list(doc.element.body):
            if child.tag != qn("w:sectPr"):
                doc.element.body.remove(child)
    body_font = (model.get("body") or {}).get("font") or font
    normal_rpr = doc.styles["Normal"].element.get_or_add_rPr()
    set_fonts(normal_rpr, size=12, name=body_font, latin=latin_font if body_font.startswith(NO_LATIN_GLYPHS) else body_font)
    pages = [p for p in model["pages"]]
    first = pages[0] if pages else {}
    page_w, page_h = first.get("width") or 595.3, first.get("height") or 841.9
    # الهوامش من موضع النص في الأصل (بين 1.2 و3 سم)
    xs0 = [b["bbox"][0] for p in pages for b in p["blocks"] if b.get("bbox")]
    xs1 = [b["bbox"][2] for p in pages for b in p["blocks"] if b.get("bbox")]
    ys0 = [b["bbox"][1] for p in pages for b in p["blocks"] if b.get("bbox")]
    clamp = lambda v, lo=34.0, hi=85.0: max(lo, min(hi, v))
    left = clamp(min(xs0)) if xs0 else 51.0
    right = clamp(page_w - max(xs1)) if xs1 else 51.0
    # الهامش العلوي = أعلى نص في الصفحات؛ وأول فقرة في كل صفحة تبدأ على ارتفاعها في الأصل
    firsts = [p["blocks"][0]["bbox"][1] for p in pages if p["blocks"] and p["blocks"][0].get("bbox")]
    top = max(20.0, min(min(firsts) - 4, 85.0)) if firsts else 51.0
    has_ocr = any(p.get("method") == "ocr" for p in pages)
    # أسفل الصفحة: نص الأصل قد ينزل قرب الحافة (اعتماد/توقيع)، فالهامش السفلي يتسع له
    lows = [p["height"] - max(b["bbox"][3] for b in p["blocks"] if b.get("bbox")) for p in pages
            if p.get("method") == "ocr" and any(b.get("bbox") for b in p["blocks"])]
    bottom = max(8.0, min(30.0, min(lows) - 6)) if lows else 30.0
    sec = doc.sections[0]
    rtl_doc = sum(1 for p in pages for b in p["blocks"] if b.get("rtl", True)) * 2 >= sum(len(p["blocks"]) for p in pages)

    def setup(section, w, h):
        from docx.enum.section import WD_ORIENT
        section.orientation = WD_ORIENT.LANDSCAPE if w > h else WD_ORIENT.PORTRAIT
        section.page_width, section.page_height = Pt(w), Pt(h)
        section.left_margin, section.right_margin = Pt(left), Pt(right)
        section.top_margin, section.bottom_margin = Pt(top), Pt(bottom)
        section.footer_distance = Pt(min(12, bottom / 2))
        if rtl_doc and section._sectPr.find(qn("w:bidi")) is None:
            section._sectPr.append(el("w:bidi"))
    setup(sec, page_w, page_h)
    cur_size = (page_w, page_h)
    usable = page_w - left - right

    # الفقرة الفارغة الافتراضية في أول المستند
    for p in list(doc.paragraphs):
        p._p.getparent().remove(p._p)

    any_review = False
    pic_id = [100]

    def font_metrics(name, bold):
        try:
            import scan_style
            m = scan_style.metrics()
            return m.get((name, bool(bold))) or m.get((name, False)) or (0.9, 0.35)
        except Exception:
            return (0.9, 0.35)

    def indents(block, align, rtl, pw):
        """إزاحة الفقرة من الهامشين حتى تقع في مكانها الأفقي في الأصل (بداية، نهاية) بالنقاط."""
        x0, _, x1, _ = block["bbox"]
        lo, hi = left, pw - right
        start = end = 0.0
        if align == "center":
            mid, cx = (lo + hi) / 2, (x0 + x1) / 2
            if abs(cx - mid) > 6:
                if cx < mid:
                    side = 2 * (mid - cx)
                    start, end = (side, 0.0) if rtl else (0.0, side)
                else:
                    side = 2 * (cx - mid)
                    start, end = (0.0, side) if rtl else (side, 0.0)
        else:
            gap_r, gap_l = hi - x1, x0 - lo
            if rtl:
                if align in ("right", "both") and gap_r > 4:
                    start = gap_r
                if align in ("left", "both") and gap_l > 6:
                    end = gap_l
            else:
                if align in ("left", "both") and gap_l > 4:
                    start = gap_l
                if align in ("right", "both") and gap_r > 6:
                    end = gap_r
        return (round(start, 1), round(end, 1))

    def anchor_images(paragraph, images):
        """صور الصفحة (الترويسة، الشعار، التذييل، التوقيع) خلف النص في مكانها الأصلي بالضبط."""
        from docx.oxml import parse_xml
        for im in images:
            x0, y0, x1, y1 = im["bbox"]
            try:
                run = paragraph.add_run()
                inline = run.add_picture(im["path"], width=Emu(int((x1 - x0) * 12700)), height=Emu(int((y1 - y0) * 12700)))._inline
            except Exception:
                continue
            pic_id[0] += 1
            graphic = inline.find(qn("a:graphic"))
            anchor = parse_xml(
                '<wp:anchor xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" distT="0" distB="0" distL="0" distR="0" '
                f'simplePos="0" relativeHeight="{pic_id[0]}" behindDoc="1" locked="1" layoutInCell="1" allowOverlap="1">'
                '<wp:simplePos x="0" y="0"/>'
                f'<wp:positionH relativeFrom="page"><wp:posOffset>{int(x0 * 12700)}</wp:posOffset></wp:positionH>'
                f'<wp:positionV relativeFrom="page"><wp:posOffset>{int(y0 * 12700)}</wp:posOffset></wp:positionV>'
                f'<wp:extent cx="{int((x1 - x0) * 12700)}" cy="{int((y1 - y0) * 12700)}"/>'
                '<wp:effectExtent l="0" t="0" r="0" b="0"/><wp:wrapNone/>'
                f'<wp:docPr id="{pic_id[0]}" name="Picture {pic_id[0]}"/><wp:cNvGraphicFramePr/></wp:anchor>')
            anchor.append(graphic)
            inline.getparent().replace(inline, anchor)

    from docx.enum.section import WD_SECTION
    for page_index, page in enumerate(pages):
        new_page = page_index > 0
        pw, ph = page.get("width") or page_w, page.get("height") or page_h
        if new_page and (abs(pw - cur_size[0]) > 2 or abs(ph - cur_size[1]) > 2):
            # صفحة بمقاس/اتجاه مختلف (جدول عرضي): قسم جديد يبدأ بصفحة جديدة
            setup(doc.add_section(WD_SECTION.NEW_PAGE), pw, ph)
            cur_size = (pw, ph)
            new_page = False
        page_usable = pw - left - right
        exact = not flowing and page.get("method") == "ocr"
        cursor = top                       # موضع الكتابة التالي في Word (للصفحات الممسوحة)
        if page.get("images"):
            # فقرة صغيرة في أول الصفحة تحمل صورها (وفاصل الصفحة)
            holder = doc.add_paragraph()
            format_paragraph(holder, rtl_doc, "right", after=0, page_break=new_page, pitch=1)
            anchor_images(holder, page["images"])
            new_page = False
            cursor += 1
        if not page["blocks"]:
            if new_page:
                format_paragraph(doc.add_paragraph(), rtl_doc, "right", page_break=True)
            continue
        for block in page["blocks"]:
            st = block.get("style") or {}
            rtl = block.get("rtl", True)
            if block["type"] in ("heading", "paragraph"):
                p = doc.add_paragraph()
                size = st.get("size") or (13 if block["type"] == "heading" else 12)
                pitch = block.get("line_pitch") or 0
                align = block.get("align") or ("right" if rtl else "left")
                if exact and block.get("base") is not None:
                    # موضع الفقرة بالضبط: Word يضع خط الكتابة أسفل سطر «التباعد الثابت» بمقدار النزول
                    asc, desc = font_metrics(st.get("font"), st.get("bold"))
                    natural = (asc + desc) * size
                    lines_n = max(1, block.get("line_count") or 1)
                    line_h = pitch if (lines_n > 1 and pitch > size * 0.9) else natural
                    line_top = block["base"] - (line_h - desc * size)
                    before = max(0.0, line_top - cursor)
                    cursor = max(cursor, line_top) + lines_n * line_h
                    ind = indents(block, align, rtl, pw)
                    if lines_n == 1 and align in ("right", "both") and rtl or lines_n == 1 and align in ("left", "both") and not rtl:
                        # سطر واحد: نثبت بدايته فقط، ونترك نهايته حرة حتى لا ينكسر لسطرين إن كان أعرض قليلاً في Word
                        align = "right" if rtl else "left"
                        if align == "left" and not rtl:
                            ind = (ind[0], 0.0)
                        else:
                            x1 = block["bbox"][2]
                            ind = (max(0.0, round((pw - right) - x1, 1)), 0.0) if rtl else (ind[0], 0.0)
                    format_paragraph(p, rtl, align, before=before, after=0, page_break=new_page, pitch=line_h,
                                     indent=ind, kashida=block.get("kashida") if lines_n > 1 else None)
                else:
                    if block is page["blocks"][0] and block.get("bbox"):
                        before = min(500.0, max(0.0, block["bbox"][1] - top - (2 if page.get("images") else 0)))
                    else:
                        before = min(18.0, max(0.0, block.get("space_before", 0) * 0.6))
                    format_paragraph(p, rtl, align, before=before,
                                     after=4.0, page_break=new_page, pitch=pitch if pitch >= size * 1.05 else 0)
                if "\t" in block["text"]:
                    tabs = OxmlElement("w:tabs")
                    tabs.append(el("w:tab", val="end", pos=int(page_usable * 20)))
                    ppr = p._p.get_or_add_pPr()
                    ppr.insert(1 if ppr.find(qn("w:pageBreakBefore")) is not None else 0, tabs)   # ترتيب المخطط: قبل bidi
                review = bool(block.get("review"))
                any_review = any_review or review
                marked = block.get("mtext")
                if marked:           # الكلمات المشكوك فيها فقط تُظلَّل
                    for i, piece in enumerate(re.split("[\ue000\ue001]", marked)):
                        if piece:
                            add_text(p, piece, size=size, bold=block["type"] == "heading" and not st, style=st, highlight=i % 2 == 1)
                else:
                    add_text(p, block["text"], size=size, bold=block["type"] == "heading" and not st, style=st,
                             highlight=review)
            elif block["type"] == "table":
                check_totals(block)
                rows, cols = block["rows"], block["columns"]
                if not rows or not cols:
                    continue
                if new_page or (exact and block.get("bbox")):
                    # فاصل قبل الجدول: يحمل فاصل الصفحة، وفي الممسوح يضع الجدول على ارتفاعه في الأصل
                    gap = max(1.0, block["bbox"][1] - cursor) if exact and block.get("bbox") else 0
                    format_paragraph(doc.add_paragraph(), rtl, "right", after=0, page_break=new_page,
                                     pitch=gap if gap else 0)
                    if exact and block.get("bbox"):
                        cursor = max(cursor + gap, block["bbox"][3])
                t = doc.add_table(rows=len(rows), cols=cols)
                t.style = "Table Grid"
                t.alignment = WD_TABLE_ALIGNMENT.CENTER
                if rtl:
                    t._tbl.tblPr.append(el("w:bidiVisual"))
                size = st.get("size") if block.get("scan") and st.get("size") else min(st.get("size") or 11, 12 if cols < 7 else 10)
                t.autofit = False
                t._tbl.tblPr.append(el("w:tblLayout", type="fixed"))
                margins = OxmlElement("w:tblCellMar")      # هوامش خلايا صغيرة كالأصل: الأرقام لا تنكسر
                for side in ("left", "right"):
                    margins.append(el("w:" + side, w=40, type="dxa"))
                t._tbl.tblPr.append(margins)
                src = block.get("widths") or []
                widths = list(src) if len(src) == cols and sum(src) > 0 else fallback_widths(block, page_usable, size)
                # عرض الأصل كما هو (الجدول الموسّط يمتد في الهامشين مثل الأصل)، ولا يتجاوز الصفحة
                scale = min(1.0, (page_usable if flowing else pw - 24) / sum(widths)) if block.get("widths") else page_usable / sum(widths)
                widths = [w * scale for w in widths]
                grid_cols = t._tbl.tblGrid.findall(qn("w:gridCol"))
                for c, w in enumerate(widths):
                    if c < len(grid_cols):
                        grid_cols[c].set(qn("w:w"), str(int(w * 20)))     # عرض العمود الفعلي (twips)
                    for row in t.rows:
                        row.cells[c].width = Emu(int(w * 12700))
                heights = block.get("heights") or []
                for r, row in enumerate(rows):
                    head = r < block["header_rows"]
                    trpr = t.rows[r]._tr.get_or_add_trPr()
                    trpr.append(el("w:cantSplit"))  # الصف لا ينقسم بين صفحتين
                    if r < len(heights) and heights[r] > 4:
                        # الممسوح: ارتفاع الصف كالأصل بالضبط حتى تبقى الصفحة صفحة واحدة
                        trpr.append(el("w:trHeight", val=int(heights[r] * 20), hRule="exact" if exact else "atLeast"))
                    if head:
                        trpr.append(el("w:tblHeader"))
                    for c, cell in enumerate(row):
                        tc = t.cell(r, c)
                        tc._tc.get_or_add_tcPr().append(el("w:vAlign", val="center"))
                        lines = cell.get("lines") or ([cell["text"]] if cell["text"] else [])
                        p = tc.paragraphs[0]
                        # الممسوح: أسطر الخلية متقاربة كالأصل (Sakkal Majalla تباعده الطبيعي كبير)
                        format_paragraph(p, rtl, "center", after=0, pitch=round(size * 1.2, 1) if block.get("scan") and not flowing else 0)
                        if lines:
                            for index, line in enumerate(lines):
                                if index:
                                    if flowing: p.add_run(" ")
                                    else: p.add_run().add_break()
                                add_text(p, line, size=size, bold=head or cell.get("bold", False), style=st)
                        if cell.get("total_mismatch") and p.runs and hasattr(doc, "add_comment"):
                            try:                          # تعليق في الهامش: لا يغيّر شكل الصفحة
                                doc.add_comment(p.runs, text=mismatch_note(cell), author="MHMD", initials="M")
                            except Exception:
                                pass
                        if cell.get("review"):
                            shade(tc, REVIEW_FILL)
                            any_review = True
                        elif cell.get("fill"):
                            shade(tc, cell["fill"])          # لون خلفية الخلية في الأصل
                        elif head and not block.get("scan"):
                            shade(tc, HEADER_FILL)
                for r0, c0, r1, c1 in block["merges"]:
                    if r1 >= len(rows) or c1 >= cols:
                        continue
                    keep = next((rows[r][c] for r in range(r0, r1 + 1) for c in range(c0, c1 + 1) if rows[r][c]["text"]), None)
                    merged = t.cell(r0, c0).merge(t.cell(r1, c1))
                    for p in merged.paragraphs[1:]:
                        p._p.getparent().remove(p._p)
                    p = merged.paragraphs[0]
                    for run in list(p.runs):
                        run._r.getparent().remove(run._r)
                    if keep:
                        add_text(p, keep["text"], size=size, bold=r0 < block["header_rows"] or keep.get("bold", False), style=st)
                if not exact:
                    gap = doc.add_paragraph()             # فاصل صغير بعد الجدول
                    format_paragraph(gap, rtl, "right", after=0, pitch=6)
            new_page = False
    if any_review and not has_ocr:      # في تذييل الصفحة حتى لا يزيح النص أو يضيف صفحة
        legend = sec.footer.paragraphs[0]
        format_paragraph(legend, True, "center")
        add_text(legend, "المظلل بالأصفر قراءة غير مؤكدة من السكانر — راجعه مع الأصل.", size=8)
    if not doc.paragraphs and not doc.tables:
        doc.add_paragraph()
    doc.core_properties.title = Path(path).stem
    doc.core_properties.comments = f"MHMD {VERSION}"
    doc.save(path)


# ================================================================ Excel

def continued_tables(model):
    """جدول يكمل في الصفحة التالية بنفس الترويسة: ورقة إضافية تجمعه كاملاً (الترويسة مرة واحدة).
    الأوراق الأصلية لكل صفحة تبقى كما هي."""
    import copy

    def head(b):
        return [re.sub(r"\s+", "", c["text"] or "") for row in b["rows"][:b.get("header_rows", 0)] for c in row]

    out, chain = [], []
    tables = [(page["page"], b) for page in model["pages"] for b in page["blocks"]
              if b["type"] == "table" and b.get("rows")]
    for i, (pno, b) in enumerate(tables + [(None, None)]):
        prev = chain[-1] if chain else None
        if (b is not None and prev and pno == prev[0] + 1 and b["columns"] == prev[1]["columns"]
                and b.get("header_rows") and head(b) == head(prev[1]) and any(head(b))
                and not any(t is not None and t[0] == pno and t[1] is not b for t in tables[:i])):
            chain.append((pno, b))
            continue
        if len(chain) > 1:
            first = copy.deepcopy(chain[0][1])
            h = first["header_rows"]
            for _, nxt in chain[1:]:
                offset = len(first["rows"]) - h
                first["rows"] += copy.deepcopy(nxt["rows"][h:])
                first["merges"] += [[r0 + offset, c0, r1 + offset, c1] for r0, c0, r1, c1 in nxt["merges"] if r0 >= h]
            out.append((f"جدول ممتد ص{chain[0][0]}-{chain[-1][0]}", first))
        chain = [(pno, b)] if b is not None else []
    return out


def export_xlsx(model, path, font, latin_font=LATIN_FONT):
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    thin = Side(style="thin", color="999999")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    review_fill = PatternFill("solid", fgColor=REVIEW_FILL)
    header_fill = PatternFill("solid", fgColor=HEADER_FILL)
    count = 0
    sheets = [(f"ص{page['page']} - جدول {block['index']}", block) for page in model["pages"]
              for block in page["blocks"] if block["type"] == "table" and block["rows"]]
    sheets += continued_tables(model)
    for title, block in sheets:
        if True:                                   # (المسافة البادئة من الحلقة السابقة)
            count += not title.startswith("جدول ممتد")
            check_totals(block)
            ws = wb.create_sheet(title[:31])
            ws.sheet_view.rightToLeft = bool(block.get("rtl", True))
            widths = [8] * block["columns"]
            tfont = (block.get("style") or {}).get("font") or font
            tlatin = latin_font if tfont.startswith(NO_LATIN_GLYPHS) else tfont
            for r, row in enumerate(block["rows"], 1):
                head = r <= block["header_rows"]
                for c, cell in enumerate(row, 1):
                    text = cell["text"]
                    num = None if head else number_of(text)
                    pct = None if head or num else re.fullmatch(r"(-?\d+(?:\.(\d+))?)%", (text or "").strip())
                    if pct:
                        value = round(float(pct.group(1)) / 100, len(pct.group(2) or "") + 2)
                    elif num and cell.get("sum_rows") and not cell.get("total_mismatch"):
                        col_let = get_column_letter(c)
                        r0, r1 = cell["sum_rows"]
                        value = f"=SUM({col_let}{r0 + 1}:{col_let}{r1 + 1})"
                    elif num and cell.get("sum_cells") and not cell.get("total_mismatch"):
                        col_let = get_column_letter(c)
                        refs = ",".join(f"{col_let}{rr + 1}" for rr in cell["sum_cells"])
                        value = f"=SUM({refs})"
                    else:
                        value = num[0] if num else (text or None)
                    xc = ws.cell(row=r, column=c, value=value)
                    xc.font = Font(name=tfont if ARABIC_RE.search(text or "") else tlatin,
                                   bold=head or bool(cell.get("bold")), size=11)
                    xc.border = border
                    xc.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True,
                                             readingOrder=2 if block.get("rtl", True) else 1)
                    if num:
                        xc.number_format = "#,##0" + ("." + "0" * num[1] if num[1] else "")
                    elif pct:
                        xc.number_format = "0" + ("." + "0" * len(pct.group(2)) if pct.group(2) else "") + "%"
                    if cell.get("total_mismatch"):
                        xc.fill = PatternFill("solid", fgColor=MISMATCH_FILL)
                        xc.comment = Comment(mismatch_note(cell), "MHMD")
                    elif cell["review"]:
                        xc.fill = review_fill
                        xc.comment = Comment("⚠ قراءة غير مؤكدة من OCR — راجعها مع الأصل", "MHMD")
                    elif head:
                        xc.fill = header_fill
                    longest = max((len(x) for x in cell["lines"]), default=0) if head else len(text)
                    widths[c - 1] = min(45, max(widths[c - 1], longest + 3))
            for r0, c0, r1, c1 in block["merges"]:
                if r1 >= len(block["rows"]) or c1 >= block["columns"]:
                    continue
                ws.merge_cells(start_row=r0 + 1, start_column=c0 + 1, end_row=r1 + 1, end_column=c1 + 1)
            for i, w in enumerate(widths, 1):
                ws.column_dimensions[get_column_letter(i)].width = w
            if block["header_rows"]:
                ws.freeze_panes = f"A{block['header_rows'] + 1}"
                ws.print_title_rows = f"1:{block['header_rows']}"
            ws.page_setup.orientation = "landscape"
            ws.page_setup.paperSize = ws.PAPERSIZE_A4
            ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
            ws.sheet_properties.pageSetUpPr.fitToPage = True
    if not count:
        ws = wb.create_sheet("بدون جداول")
        ws.sheet_view.rightToLeft = True
        ws["A1"] = "لم يجد المحرك جداول في هذه الصفحات."
        wb.save(path)
        return 0
    wb.save(path)
    return count


# ================================================================ main

def export(md_path, font="auto", out_dir=None, pdf=None, pages=None):
    md_path = Path(md_path)
    out_dir = Path(out_dir) if out_dir else md_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_path = md_path.with_suffix(".meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    model = build_model(md_path.read_text(encoding="utf-8-sig"), meta, source=meta.get("source"))
    if font == "auto":
        font = DEFAULT_FONT
        pdf = pdf or meta.get("source")
        if pdf and Path(pdf).exists():
            attach_styles(model, pdf, pages or meta.get("processed_pages"), meta)
    stem = out_dir / md_path.stem
    stem.with_suffix(".doc.json").write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding="utf-8")
    export_docx(model, str(stem.with_suffix(".docx")), font)
    tables = export_xlsx(model, str(stem.with_suffix(".xlsx")), font)
    return stem, tables


def main():
    ap = argparse.ArgumentParser(description="MHMD: Markdown engine output -> Word + Excel")
    ap.add_argument("--md", required=True, help="test.md produced by ocr_md.py")
    ap.add_argument("--font", default="auto", help='auto (detect from the PDF) or a font name, e.g. "Simplified Arabic"')
    ap.add_argument("--pdf", help="original PDF (default: source recorded in .meta.json)")
    ap.add_argument("--out", help="output folder (default: next to the .md)")
    args = ap.parse_args()
    stem, tables = export(args.md, args.font, args.out, args.pdf)
    print(f"Word : {stem.with_suffix('.docx')}")
    print(f"Excel: {stem.with_suffix('.xlsx')}  ({tables} table(s))")


if __name__ == "__main__":
    main()
