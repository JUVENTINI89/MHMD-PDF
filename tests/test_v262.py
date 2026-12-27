# -*- coding: utf-8 -*-
"""2.6.2 — أعطال ظهرت بملفات «Microsoft Print to PDF» الحقيقية (الأمثلة هنا مصطنعة)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import engine
import text_check


def tok(text, x0=100.0, x1=130.0, arabic=True, **extra):
    return {"text": text, "x0": x0, "x1": x1, "top": 10.0, "bottom": 22.0, "size": 12.0, "arabic": arabic, **extra}


def texts(tokens):
    return [t["text"] for t in tokens]


def test_similar_letter_is_fixed_and_still_flagged():
    out = text_check.check_tokens([tok("البندسية")])
    assert texts(out) == ["الهندسية"] and out[0]["review"]


def test_repeated_article_and_letter_from_partial_repair():
    for first, second, joined in [("ال", "التمنيات", "التمنيات"), ("ش", "شركات", "شركات"), ("ال", "المساعد", "المساعد")]:
        out = text_check.check_tokens([tok(first, 130.1, 136.0), tok(second, 100.0, 130.0, fixed=True)])
        assert "".join(texts(out)) == joined


def test_legitimate_double_letter_is_kept():
    out = text_check.check_tokens([tok("ل", 130.1, 134.0), tok("لجنة", 100.0, 130.0, fixed=True)])
    assert "".join(texts(out)) == "للجنة"


def test_tanween_order():
    assert texts(text_check.check_tokens([tok("يومايً")])) == ["يومياً"]


def test_reading_with_extra_letters_never_duplicates_a_neighbour():
    out = text_check.check_tokens([tok("ائية")], reread=lambda box: ("نهائية", 95))
    assert texts(out) == ["ائية"]


def test_numbers_and_latin_never_change():
    items = [tok(t, arabic=False) for t in ["125,480.500", "2025/2024-10", "ABC", "(", "20%"]]
    out = text_check.check_tokens(items, reread=lambda box: ("0", 99))
    assert out == items


def test_unknown_word_without_evidence_is_flagged_not_guessed():
    out = text_check.check_tokens([tok("قفثصضغ")])
    assert texts(out) == ["قفثصضغ"] and out[0]["review"]


def test_digital_pages_report_their_review_marks():
    page = {"page": 2, "blocks": [{"type": "p", "text": "سطر", "review": True},
                                  {"type": "table", "index": 1, "rows": [[{"text": "خلية", "review": True},
                                                                          {"text": "سليمة", "review": False}]]}]}
    assert [r["page"] for r in engine.digital_reviews(page)] == [2, 2]


def _line(text, width):
    return {"words": [{"t": text, "c": 96.0, "x0": 0, "x1": width, "y0": 0, "y1": 40}]}


def test_amount_swallowed_as_one_digit_is_recovered(monkeypatch):
    import scan_extract
    monkeypatch.setattr(scan_extract, "reread", lambda *a, **k: ("125,480.500", 90.0))
    line = _line("0", 300)
    assert scan_extract.fix_swallowed_numbers(None, line, None) == 0
    assert line["words"][0]["t"] == "125,480.500"


def test_swallowed_number_is_flagged_when_readings_disagree(monkeypatch):
    import scan_extract
    answers = iter([("125,480.500", 90.0), ("125,480.800", 90.0)])
    monkeypatch.setattr(scan_extract, "reread", lambda *a, **k: next(answers))
    line = _line("0", 300)
    assert scan_extract.fix_swallowed_numbers(None, line, None) == 1
    assert line["words"][0]["t"] == "0" and line["words"][0]["c"] <= 30


def test_normal_single_digit_is_untouched(monkeypatch):
    import scan_extract
    monkeypatch.setattr(scan_extract, "reread", lambda *a, **k: 1 / 0)
    line = _line("3", 25)
    assert scan_extract.fix_swallowed_numbers(None, line, None) == 0


def test_text_centred_on_a_merged_boundary_is_not_a_rule():
    import numpy as np
    import scan_extract
    text = np.zeros(200, bool); text[30:170] = True          # كلمة متوسطة تغطي 70%
    line = np.ones(200, bool)
    dotted = np.arange(200) % 4 != 0
    assert not scan_extract.ruled(text)
    assert scan_extract.ruled(line) and scan_extract.ruled(dotted)
