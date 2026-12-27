# -*- coding: utf-8 -*-
"""MHMD — فحص ناتج Word بعين Microsoft Word نفسه.

يفتح ملف Word الناتج بـWord (بدون إظهاره)، يطبعه PDF، ويقارن كل صفحة بصفحة الأصل:
صفحة HTML فيها الأصل | Word | الاختلاف بالأحمر.

    python word_check.py "ملف_MHMD\\ملف.docx" "ملف.pdf"

يحتاج Microsoft Word على Windows. بدون Word يحاول LibreOffice إن وُجد.
"""

import base64
import os
import subprocess
import sys
import tempfile
import webbrowser
from io import BytesIO
from pathlib import Path


def to_pdf(docx, folder):
    target = folder / "word.pdf"
    if os.name == "nt":
        script = r"""$ErrorActionPreference='Stop'
$w=New-Object -ComObject Word.Application
try {
 $w.Visible=$false; $w.DisplayAlerts=0; $w.AutomationSecurity=3
 $d=$w.Documents.Open($env:MHMD_DOCX,$false,$true)
 $d.ExportAsFixedFormat($env:MHMD_RENDER,17)
 $d.Close(0)
} finally { $w.Quit(0) }
"""
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], check=True, timeout=300,
                       env={**os.environ, "MHMD_DOCX": str(Path(docx).resolve()), "MHMD_RENDER": str(target)})
        return target
    subprocess.run(["soffice", f"-env:UserInstallation={(folder / 'profile').as_uri()}", "--headless",
                    "--convert-to", "pdf", "--outdir", str(folder), str(docx)], check=True, timeout=300)
    return folder / (Path(docx).stem + ".pdf")


def bitmap(page, width=700):
    import pymupdf as fitz
    from PIL import Image
    zoom = width / page.rect.width
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csRGB, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def tag(img):
    buf = BytesIO()
    img.save(buf, format="PNG")
    return '<img src="data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode() + '">'


def check(docx, source, open_report=True):
    import pymupdf as fitz
    from PIL import ImageChops, ImageOps
    folder = Path(tempfile.mkdtemp(prefix="MHMD-check-"))
    rendered = to_pdf(docx, folder)
    report = folder / "comparison.html"
    with fitz.open(source) as src, fitz.open(rendered) as dst, report.open("w", encoding="utf-8") as out:
        out.write('<meta charset="utf-8"><body dir="rtl" style="font:16px sans-serif">'
                  '<style>img{width:32%;vertical-align:top;border:1px solid #ccc;margin:2px}</style>')
        out.write(f"<h2>مقارنة طباعة Word</h2><p>{Path(docx).name}: صفحات الأصل {len(src)} · صفحات Word {len(dst)}"
                  + (" — <b style='color:#c00'>عدد الصفحات مختلف</b>" if len(src) != len(dst) else "") + "</p>")
        for i in range(min(len(src), len(dst))):
            a = bitmap(src[i])
            b = bitmap(dst[i]).resize(a.size)
            diff = ImageChops.difference(a.convert("L"), b.convert("L")).point(lambda x: 255 if x > 64 else 0)
            out.write(f"<p>صفحة {i + 1}: الأصل · Word · الاختلاف بالأحمر</p>")
            out.write(tag(a) + tag(b) + tag(ImageOps.colorize(diff, "white", "red")))
    if open_report:
        webbrowser.open(report.as_uri())
    return report


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    print(check(sys.argv[1], sys.argv[2]))
