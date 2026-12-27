# -*- coding: utf-8 -*-
"""MHMD — من أسطر الصفحة إلى فقرات: دمج أسطر الفقرة الواحدة، والمحاذاة (يمين/وسط/ضبط)."""

import re

import bidi_text as bt

LABEL_RE = re.compile(r"^\s*(?:الموضوع|الإشارة|المرجع|المرفقات|السيد|السيدة|السادة|تحية طيبة|وتفضلوا|مع التحية)")
LIST_RE = re.compile(r"^\s*(?:[-•▪◦*]\s|\(?[0-9٠-٩]{1,3}\s?[\)\-\.](?![0-9٠-٩])|[أ-ي]\s?[\)\-\.]\s|(?:أولا|ثانيا|ثالثا|رابعا|خامسا|سادسا)ً?\s*[:\-])")


def assemble(lines, page_width):
    """lines: [{text, rtl, x0, x1, top, bottom, size, font, bold, method, confidence, review?}] بالنقاط.
    يعيد كتل فقرات/عناوين بترتيب القراءة."""
    lines = [l for l in lines if l.get("text")]
    if not lines:
        return []
    left = min(l["x0"] for l in lines)
    right = max(l["x1"] for l in lines)
    span = max(1.0, right - left)
    for l in lines:
        lm, rm = l["x0"] - left, right - l["x1"]
        l["full"] = (l["x1"] - l["x0"]) > span * 0.93
        if l["full"]:
            l["align"] = "both"
        elif abs(lm - rm) < span * 0.06 and lm > span * 0.07:
            l["align"] = "center"
        elif l["rtl"]:
            l["align"] = "right" if rm < span * 0.25 or rm <= lm else "left"
        else:
            l["align"] = "left" if lm <= rm else "right"
    lines.sort(key=lambda l: (l["top"], -l["x1"]))

    # تباعد الأسطر داخل الفقرة = أصغر تباعد شائع في الصفحة؛ الأكبر منه فاصل بين فقرتين
    mids = [(l["top"] + l["bottom"]) / 2 for l in lines]
    steps = sorted(b - a for a, b in zip(mids, mids[1:]) if b - a > 4)
    base = steps[len(steps) // 5] if steps else 0

    paras = []
    for l in lines:
        prev = paras[-1] if paras else None
        join = False
        if prev:
            last = prev["lines"][-1]
            pitch = (l["top"] + l["bottom"]) / 2 - (last["top"] + last["bottom"]) / 2
            if l.get("method") == "embedded":
                same = abs(last["size"] - l["size"]) < 0.8 and last["bold"] == l["bold"] and last["font"] == l["font"]
            else:   # ممسوح: الخط والعريض تخمين لكل سطر، فلا يمنعان الدمج؛ يكفي تقارب ارتفاع السطر
                same = abs(last["size"] - l["size"]) < max(last["size"], l["size"]) * 0.35 or len(l["text"]) < 25
            reaches_start = (right - l["x1"]) < span * 0.06 if (l["rtl"] or last["rtl"] and not l.get("latin")) else (l["x0"] - left) < span * 0.06
            # السطر السابق وصل قرب نهاية السطر (لم ينتهِ مبكراً) = الفقرة مستمرة
            prev_runs_on = (last["x0"] - left) < span * 0.16 if last["rtl"] else (right - last["x1"]) < span * 0.16
            ends = last["text"].rstrip().endswith((".", ":", "؛", "،،،")) and (last["x0"] - left) > span * 0.03
            join = (same and prev_runs_on and reaches_start and 0 < pitch < l["size"] * (2.3 if l.get("method") == "embedded" else 2.6)
                    and not ends and not LABEL_RE.match(l["text"])
                    and not (LIST_RE.match(l["text"]) and not (last["full"] and re.match(r"^\s*\(", l["text"])))
                    and not (l.get("method") != "embedded" and LABEL_RE.match(last["text"]) and len(prev["lines"]) == 1
                             and not (base and pitch <= base * 1.18))
                    and last["align"] != "center" and l["align"] != "center")
        if join:
            prev["lines"].append(l)
        else:
            paras.append({"lines": [l], "gap": (l["top"] - paras[-1]["lines"][-1]["bottom"]) if paras else 0})

    blocks = []
    for p in paras:
        ls = p["lines"]
        text = ls[0]["text"]
        for x in ls[1:]:      # كلمة لاتينية مقسومة بشرطة آخر السطر تُلصق بلا مسافة
            glue = "" if re.search(r"[A-Za-z0-9]-$", text) and re.match(r"[A-Za-z0-9]", x["text"]) and not x["rtl"] else " "
            text += glue + x["text"]
        text = bt.balance_brackets(text)
        mtext = " ".join(x.get("mtext", x["text"]) for x in ls)
        first = ls[0]
        if len(ls) > 1:      # مضبوطة الطرفين إن كانت أسطرها (عدا الأخير) بعرض واحد
            widths = [x["x1"] - x["x0"] for x in ls[:-1]]
            align = "both" if min(widths) > span * 0.97 else ("right" if first["rtl"] else "left")
        else:
            align = ("right" if first["rtl"] else "left") if first["align"] == "both" else first["align"]
        sizes = sorted(x["size"] for x in ls)
        conf = sum(x.get("confidence", 1.0) for x in ls) / len(ls)
        if first.get("method") != "embedded":
            # خط الفقرة = الغالب بين أسطرها؛ عريضة فقط إن كانت كل أسطرها عريضة
            votes = {}
            for x in ls:
                if x.get("font"):
                    votes[x["font"]] = votes.get(x["font"], 0) + len(x["text"]) * max(0.05, x.get("confidence", 0))
            first = {**first, "font": max(votes, key=votes.get) if votes else None,
                     "bold": all(x.get("bold") for x in ls)}
        block = {"type": "paragraph", "text": text, "mtext": mtext if "\ue000" in mtext else None, "align": align, "rtl": any(x["rtl"] for x in ls),
                 "review": any(x.get("review") for x in ls),
                 "space_before": round(max(0.0, min(p["gap"], 40.0)), 1),
                 "line_pitch": round(sorted((b["top"] + b["bottom"]) / 2 - (a["top"] + a["bottom"]) / 2
                                            for a, b in zip(ls, ls[1:]))[(len(ls) - 1) // 2], 1) if len(ls) > 1 else 0,
                 "style": {"font": first["font"], "bold": bool(first["bold"]),
                           "size": round(sizes[len(sizes) // 2] * 2) / 2,
                           "method": first.get("method", "embedded"), "confidence": round(conf, 3),
                           "lines": len(ls), "chars": len(text), "pdf_font": first.get("pdf_font"),
                           "samples": [x for l in ls for x in l.get("samples", [])][:12],
                           "model_sizes": [x["model_size"] for x in ls if x.get("model_size")],
                           "line_widths": [[x["text"], round(x["x1"] - x["x0"], 1)] for x in ls]
                           if first.get("method") != "embedded" else []},
                 "bbox": [min(x["x0"] for x in ls), ls[0]["top"], max(x["x1"] for x in ls), ls[-1]["bottom"]]}
        if first["bold"] and len(ls) == 1 and len(text) <= 110:
            block["type"] = "heading"
        blocks.append(block)
    return blocks
