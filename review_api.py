# -*- coding: utf-8 -*-
"""MHMD — واجهة برمجية لمراجعة ناتج التحويل (.doc.json) وإعادة تصدير Word و Excel من الويب."""

import base64
import io
import json
import threading
import uuid
from pathlib import Path

import pymupdf as fitz

import engine
import office_export
import review_workspace

SESSIONS = {}
LOCK = threading.Lock()


def _entries(model):
    out = []
    for page in model.get("pages") or []:
        for block in page.get("blocks") or []:
            if block.get("type") == "table":
                office_export.check_totals(block)
                for r, row in enumerate(block.get("rows") or [], 1):
                    for c, cell in enumerate(row, 1):
                        out.append((page, block, cell, f'جدول {block.get("index", 1)} · صف {r} عمود {c}'))
            elif "text" in block:
                out.append((page, block, block, "عنوان" if block.get("type") == "heading" else "فقرة"))
    return out


def _serialize_items(items):
    out = []
    for idx, (page, block, cell, label) in enumerate(items):
        out.append({
            "idx": idx,
            "page": page.get("page"),
            "label": label,
            "kind": block.get("type"),
            "text": cell.get("text") or "",
            "review": bool(cell.get("review")),
            "mismatch": cell.get("total_mismatch"),
        })
    return out


def load(model_path):
    """يفتح ملف .doc.json للمراجعة ويعيد معرف الجلسة وعناصر المراجعة."""
    path = Path(model_path)
    if not path.is_file():
        raise FileNotFoundError(f"ملف المراجعة غير موجود: {path.name}")
    model = json.loads(path.read_text(encoding="utf-8"))
    items = _entries(model)
    rid = uuid.uuid4().hex[:10]
    source = model.get("source") or ""
    has_source = bool(source and Path(source).is_file())
    with LOCK:
        for old in list(SESSIONS)[:-6]:
            SESSIONS.pop(old, None)
        SESSIONS[rid] = {"path": str(path), "model": model, "items": items, "source": source if has_source else ""}
    serialized = _serialize_items(items)
    return {
        "rid": rid,
        "name": Path(source).name if source else path.stem,
        "path": str(path),
        "has_source": has_source,
        "total": len(serialized),
        "flagged": sum(1 for x in serialized if x["review"] or x["mismatch"]),
        "items": serialized,
    }


def crop(rid, idx):
    """يرجع صورة مقصوصة (base64 JPEG) للجزء المقابل في ملف PDF الأصلي."""
    with LOCK:
        sess = SESSIONS.get(rid)
        if not sess:
            raise ValueError("انتهت جلسة المراجعة، افتحها مرة أخرى")
        if idx < 0 or idx >= len(sess["items"]):
            raise IndexError("عنصر غير موجود")
        page, block, cell, _ = sess["items"][idx]
        src_path = sess["source"]
    if not src_path or not Path(src_path).is_file():
        return {"image": None}
    with engine.PDF_LOCK:
        with fitz.open(src_path) as doc:
            pno = int(page.get("page") or 1) - 1
            if not (0 <= pno < len(doc)):
                return {"image": None}
            img = review_workspace.crop_source(doc[pno], page, block, cell, 1.8)
    if img is None:
        return {"image": None}
    img.thumbnail((820, 560))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return {"image": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()}


def save(rid, edits):
    """يحفظ التعديلات على .doc.json ويعيد تصدير Word و Excel و Markdown و .review.json."""
    with LOCK:
        sess = SESSIONS.get(rid)
        if not sess:
            raise ValueError("انتهت جلسة المراجعة، افتحها مرة أخرى")
        model = sess["model"]
        items = sess["items"]
        model_path = Path(sess["path"])
        for k, text in (edits or {}).items():
            idx = int(k)
            if 0 <= idx < len(items):
                _, _, cell, _ = items[idx]
                value = str(text or "")
                if value != (cell.get("text") or ""):
                    lines = [ln for ln in value.splitlines()]
                    cell["text"] = " ".join(lines) if lines else ""
                    cell["lines"] = lines
                    cell["review"] = False
                    cell.pop("mtext", None)
        for page in model.get("pages") or []:
            reviews = []
            for b in page.get("blocks") or []:
                if b.get("type") == "table":
                    office_export.check_totals(b)
                    for r, row in enumerate(b.get("rows") or [], 1):
                        for c, cell in enumerate(row, 1):
                            if cell.get("review"):
                                reviews.append({"page": page["page"], "table": b.get("index", 1),
                                                "row": r, "column": c, "selected_text": cell.get("text", ""),
                                                "issues": ["manual_review"]})
                elif b.get("review"):
                    reviews.append({"page": page["page"], "text": (b.get("text") or "")[:120],
                                    "issues": ["uncertain_line"]})
            page["reviews"] = reviews

    out_dir = model_path.parent
    stem = model_path.name[:-9] if model_path.name.endswith(".doc.json") else model_path.stem
    base = out_dir / stem
    font = (model.get("body") or {}).get("font") or office_export.DEFAULT_FONT
    docx_path = base.with_name(base.name + ".docx")
    xlsx_path = base.with_name(base.name + ".xlsx")
    md_path = base.with_name(base.name + ".md")
    office_export.export_docx(model, str(docx_path), font)
    flow_path = None
    if any(p.get("method") == "ocr" for p in model.get("pages") or []):
        flow_path = docx_path.with_name(docx_path.stem + " - للتحرير.docx")
        office_export.export_docx(model, str(flow_path), font, flowing=True)
    tables = office_export.export_xlsx(model, str(xlsx_path), font)
    if not tables:
        xlsx_path.unlink(missing_ok=True)
    md_path.write_text(engine.to_markdown(model, Path(model.get("source") or stem).name), encoding="utf-8-sig")
    reviews = [r for p in model.get("pages") or [] for r in p.get("reviews") or []]
    (out_dir / f"{stem}.review.json").write_text(json.dumps(
        {"source": Path(model.get("source") or stem).name, "version": engine.VERSION,
         "flagged_items": len(reviews),
         "notice": "العلامات تلقائية وغير شاملة؛ غياب العلامة لا يثبت صحة القراءة.", "items": reviews},
        ensure_ascii=False, indent=2), encoding="utf-8")
    model_path.write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding="utf-8")
    serialized = _serialize_items(items)
    return {
        "ok": True,
        "docx": str(docx_path),
        "flow_docx": str(flow_path) if flow_path else None,
        "xlsx": str(xlsx_path) if tables else None,
        "review_items": len(reviews),
        "total_mismatches": sum(1 for x in serialized if x["mismatch"]),
        "items": serialized,
    }
