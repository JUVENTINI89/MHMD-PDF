"""Render a generated DOCX with Microsoft Word and compare each page with its source."""
import base64
from io import BytesIO
from pathlib import Path
import subprocess
import os
import tempfile
import webbrowser

import pymupdf as fitz
from PIL import Image, ImageChops, ImageOps


def bitmap(page):
    pix = page.get_pixmap(matrix=fitz.Matrix(.85,.85),colorspace=fitz.csRGB,alpha=False)
    return Image.frombytes("RGB",(pix.width,pix.height),pix.samples)


def tag(img):
    stream = BytesIO()
    img.save(stream,format="PNG")
    return '<img src="data:image/png;base64,'+base64.b64encode(stream.getvalue()).decode()+'">'


def check(model, model_path):
    from tkinter import filedialog
    word = filedialog.askopenfilename(title="اختر ملف Word المراد فحصه", initialdir=model_path.parent,filetypes=[("Word","*.docx")])
    if not word: return
    folder = Path(tempfile.mkdtemp(prefix="MHMD-check-"))
    target = folder/"word.pdf"
    if os.name == "nt":
        script = """$ErrorActionPreference='Stop'
$w=New-Object -ComObject Word.Application
try {
 $w.Visible=$false
 $w.DisplayAlerts=0
 $w.AutomationSecurity=3
 $d=$w.Documents.Open($env:MHMD_DOCX,$false,$true)
 $d.ExportAsFixedFormat($env:MHMD_RENDER,17)
} finally { $w.Quit(0) }
"""
        subprocess.run(["powershell","-NoProfile","-NonInteractive","-Command",script],
                       env={**os.environ,"MHMD_DOCX":word,"MHMD_RENDER":str(target)},check=True,timeout=180)
    else:
        subprocess.run(["libreoffice",f"-env:UserInstallation={(folder/'profile').as_uri()}","--headless","--convert-to","pdf","--outdir",str(folder),word],check=True,timeout=180)
        target=folder/(Path(word).stem+".pdf")
    report=folder/"comparison.html"
    with fitz.open(model["source"]) as src, fitz.open(target) as dst, report.open("w",encoding="utf8") as out:
        out.write('<meta charset=utf-8><main dir=rtl style="font:18px sans-serif"><style>img{width:32%;vertical-align:top}</style>')
        out.write(f'<h2>مقارنة الطباعة</h2><p>صفحات المصدر المحددة {len(model["pages"])} · صفحات Word {len(dst)}</p>')
        for i,page in enumerate(model["pages"]):
            if i>=len(dst): break
            a=bitmap(src[page["page"]-1]); b=bitmap(dst[i])
            diff=ImageChops.difference(a,b.resize(a.size)).convert("L").point(lambda x:255 if x>64 else 0)
            out.write(f'<p>الأصل ص{page["page"]} · Word ص{i+1} · اختلاف مواضع الحبر بالأحمر</p>')
            out.write(tag(a)+tag(b)+tag(ImageOps.colorize(diff,"white","red")))
    webbrowser.open(report.as_uri())
