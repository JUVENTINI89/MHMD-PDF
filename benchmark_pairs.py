"""Compare matching original DOCX and scanner PDF files in a chosen folder."""
import csv
from pathlib import Path
import re
import tempfile
from collections import Counter
from difflib import SequenceMatcher
from docx import Document
from tkinter import filedialog,messagebox
from docx.oxml.ns import qn


def text_of(docx):
    doc = Document(docx)
    return " ".join(
        " ".join((t.text or "") for t in paragraph.iter(qn("w:t")))
        for paragraph in doc.element.body.iter(qn("w:p")))


def run():
    import engine
    folder=filedialog.askdirectory(title="مجلد فيه Word الأصلي وPDF السكانر بنفس الاسم")
    if not folder: return
    folder=Path(folder)
    pairs=[(p,p.with_suffix(".docx")) for p in folder.glob("*.pdf") if p.with_suffix(".docx").is_file()]
    if not pairs: return messagebox.showinfo("قياس التحويل","ضع مثلاً 01.pdf و01.docx في نفس المجلد.")
    dest=Path(tempfile.mkdtemp(prefix="MHMD-benchmark-",dir=folder))
    with (dest/"results.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.writer(stream)
        writer.writerow(["الملف","تشابه النص","قيم رقمية مرجعية","قيم رقمية مطابقة مع التكرار","خطأ"])
        for pdf,word in pairs:
            try:
                summary=engine.convert(pdf,dest/pdf.stem)
                original=" ".join(text_of(word).split())
                actual=" ".join(text_of(summary["flow_docx"]).split())
                def nums(s): return Counter(re.findall(r"\d+(?:[.,/٫٬-]\d+)*",s))
                ref=nums(original)
                writer.writerow([pdf.name,round(SequenceMatcher(None,original,actual).ratio(),4),sum(ref.values()),sum((ref & nums(actual)).values()),""])
            except Exception as exc: writer.writerow([pdf.name,"","","",str(exc)])
            stream.flush()
    messagebox.showinfo("اكتمل القياس",str(dest/"results.csv"))
