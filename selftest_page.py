# -*- coding: utf-8 -*-
"""صفحة فحص تُرسم وقت الحاجة: جدول أصناف بسيط كصورة (مثل السكانر). لا يوجد مستند جاهز مع البرنامج."""

ROWS = [("م", "الصنف", "القيمة", "النسبة", "الملاحظات"),
        ("1", "ورق طباعة", "125,480.500", "-", "مطابق للشروط"),
        ("2", "مؤسسة النور", "142,300.000", "2.48%", "مطابق للشروط"),
        ("3", "أقلام ودفاتر", "163,750.250", "17.17%", "غير مطابق")]


def make(path, dpi=200):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    widths, top, height = (35, 130, 115, 80, 130), 150, 34
    page.insert_htmlbox(pymupdf.Rect(60, 90, 552, 130), '<p dir="rtl" style="font-size:18px;text-align:center">جدول فحص القراءة</p>')
    for r, row in enumerate(ROWS):
        right = 551
        for w, text in zip(widths, row):
            box = pymupdf.Rect(right - w, top + r * height, right, top + (r + 1) * height)
            page.draw_rect(box, color=(0, 0, 0), width=0.9)
            page.insert_htmlbox(box + (5, 5, -5, -3), f'<p dir="rtl" style="font-size:15px;margin:0;text-align:right">{text}</p>')
            right -= w
    image = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY).tobytes("jpeg", jpg_quality=85)
    out = pymupdf.open()
    out.new_page(width=612, height=792).insert_image(pymupdf.Rect(0, 0, 612, 792), stream=image)
    out.save(str(path))
    out.close()
    doc.close()
    return path
