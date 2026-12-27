"""Apply a reviewed literal change to selected conversion models."""
import json
import tempfile
from pathlib import Path
from tkinter import filedialog, simpledialog, messagebox
import office_export as office


def replace(entries):
    paths = filedialog.askopenfilenames(title="اختر نتائج التحويل",filetypes=[("MHMD","*.doc.json")])
    if not paths: return
    old = simpledialog.askstring("تعديل عدة مستندات","ابحث عن النص كما هو مكتوب")
    if not old: return
    new = simpledialog.askstring("النص البديل","استبداله بـ")
    if new is None or old == new: return
    folder = filedialog.askdirectory(title="حفظ النسخ الناتجة")
    if not folder: return
    saved = 0
    for path in map(Path,paths):
        model=json.loads(path.read_text("utf8"))
        changes=[]
        for page,block,cell,label in entries(model):
            before=cell["text"]
            if old not in before: continue
            after=before.replace(old,new)
            if not messagebox.askyesno(path.name,f'ص{page["page"]} · {label}\n\n{before}\n↓\n{after}'): continue
            cell.update(text=after,lines=after.splitlines(),review=False)
            cell.pop("mtext",None)
            changes.append(dict(page=page["page"],location=label,before=before,after=after))
        if changes:
            dest=Path(tempfile.mkdtemp(prefix=path.stem+"-",dir=folder))
            office.export_docx(model,dest/"edited.docx",office.DEFAULT_FONT,flowing=True)
            office.export_xlsx(model,dest/"edited.xlsx",office.DEFAULT_FONT)
            for name,data in [("edited.doc.json",model),("changes.json",changes)]:
                (dest/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),"utf8")
            saved+=1
    messagebox.showinfo("اكتمل",f"المستندات المحفوظة {saved}")
