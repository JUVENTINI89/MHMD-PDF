"""Review extracted paragraphs and table cells against their source page."""
import json
import os
import sys
from pathlib import Path
from io import BytesIO
import subprocess
import tempfile
from difflib import SequenceMatcher
import pymupdf as fitz
from PIL import Image
import office_export as office


def entries(model):
    for page in model["pages"]:
        for block in page["blocks"]:
            if block["type"] == "table":
                for r, row in enumerate(block["rows"], 1):
                    for c, cell in enumerate(row, 1):
                        yield page, block, cell, f'جدول {block["index"]} · {r}/{c}'
            elif "text" in block:
                yield page, block, block, block["type"]


def source_box(block, cell, pdfpage):
    box = fitz.Rect(block.get("bbox") or pdfpage.rect)
    if block["type"] != "table" or not block.get("widths") or not block.get("heights"):
        return box
    widths, heights = block["widths"], block["heights"]
    if min(sum(widths),sum(heights)) <= 0: return box
    for r,row in enumerate(block["rows"]):
        for c,item in enumerate(row):
            if item is not cell: continue
            r0,c0,r1,c1 = next((m for m in block["merges"] if m[0]<=r<=m[2] and m[1]<=c<=m[3]),(r,c,r,c))
            left,right = sum(widths[:c0])/sum(widths),sum(widths[:c1+1])/sum(widths)
            if block.get("rtl"): left,right=1-right,1-left
            return fitz.Rect(box.x0+box.width*left,box.y0+box.height*sum(heights[:r0])/sum(heights),
                             box.x0+box.width*right,box.y0+box.height*sum(heights[:r1+1])/sum(heights))
    return box


def crop_source(pdfpage,page,block,cell,scale):
    box = source_box(block,cell,pdfpage)
    angle,skew = page.get("rotated",0),page.get("deskew",0)
    transform = bool(angle or abs(skew)>.05)
    pix = pdfpage.get_pixmap(matrix=fitz.Matrix(scale,scale),clip=None if transform else box,
                             alpha=False,colorspace=fitz.csRGB)
    if not pix.width or not pix.height: return None
    image = Image.frombytes("RGB",(pix.width,pix.height),pix.samples)
    if transform:
        if angle: image=image.rotate(angle,expand=True)
        if abs(skew)>.05: image=image.rotate(skew,fillcolor="white",resample=Image.Resampling.BILINEAR)
        image=image.crop(tuple(int(v*scale) for v in box))
    return image


def run(path):
    # واجهة Tk تُحمَّل هنا فقط: crop_source تُستخدم من الواجهة الجديدة بدون Tk
    from tkinter import Tk, Listbox, Text, StringVar, END, ttk, filedialog, messagebox
    from PIL import ImageTk
    model = json.loads(path.read_text(encoding="utf8"))
    root = Tk()
    root.title("MHMD · مراجعة التحويل")
    root.geometry("1100x750")
    bar = ttk.Frame(root)
    bar.pack(fill="x")
    query = StringVar()
    ttk.Label(bar,text="بحث").pack(side="left")
    ttk.Entry(bar,textvariable=query).pack(side="left")
    pane = ttk.Panedwindow(root, orient="horizontal")
    pane.pack(fill="both",expand=True)
    items = Listbox(pane, exportselection=False)
    pane.add(items,weight=2)
    right = ttk.Frame(pane)
    pane.add(right,weight=3)
    picture = ttk.Label(right)
    picture.pack(fill="both",expand=True)
    editor = Text(right,height=5,wrap="word",font=("Arial",15))
    editor.pack(fill="x")
    source = fitz.open(model["source"]) if Path(model["source"]).is_file() else None
    rows = list(entries(model))
    shown = []
    active = [None]
    terms_path = Path.home()/".mhmd_glossary.json"
    terms = json.loads(terms_path.read_text("utf8")) if terms_path.exists() else {}
    def commit():
        if active[0] is None:
            return
        cell = active[0][2]
        value = editor.get("1.0","end-1c")
        if value != cell["text"]:
            cell.update(text=value,lines=value.splitlines(),review=False)
            cell.pop("mtext",None)
    def refresh(*_):
        commit()
        active[0] = None
        editor.delete("1.0",END)
        picture.configure(image="")
        shown.clear()
        items.delete(0,END)
        for row in rows:
            page,block,cell,label=row
            if query.get().casefold() not in cell["text"].casefold(): continue
            shown.append(row)
            items.insert(END,f'{"⚠ " if cell.get("review") else ""}ص{page["page"]} · {label} · {cell["text"][:55]}')
    def select(_):
        if not items.curselection(): return
        commit()
        row = shown[items.curselection()[0]]
        active[0] = row
        page, block, cell, label = row
        editor.delete("1.0",END)
        editor.insert("1.0",cell["text"])
        picture.configure(image="")
        if source:
            pdfpage = source[page["page"]-1]
            img=crop_source(pdfpage,page,block,cell,1.6)
            if img:
                img.thumbnail((680,520))
                picture.image = ImageTk.PhotoImage(img)
                picture.configure(image=picture.image)
    def reread():
        if not source or not active[0]: return
        import engine
        from PIL import ImageChops
        page,block,cell,_ = active[0]
        if cell is not block and (not block.get("heights") or not block.get("widths")):
            return messagebox.showinfo("قراءة الخلية","تعذر تحديد حدود الخلية بدقة.")
        pdfpage=source[page["page"]-1]
        clip=source_box(block,cell,pdfpage)
        try:
            exe=engine.find_tesseract()
            if not exe: raise RuntimeError("Tesseract غير مثبت")
            img=crop_source(pdfpage,page,block,cell,4)
            if img is None: return
            red,green,blue=img.split()
            cleared=ImageChops.lighter(red,ImageChops.lighter(green,blue))
            for label,variant in [("الأصل",img),("تفتيح الحبر الملون",cleared)]:
                stream=BytesIO()
                variant.save(stream,format="PNG")
                result=subprocess.run([exe,"stdin","stdout","--tessdata-dir",str(engine.prepare_tessdata()),"-l","ara+eng","--psm","6"],
                                      input=stream.getvalue(),capture_output=True,timeout=60,check=True)
                value=result.stdout.decode("utf8").strip()
                if value and messagebox.askyesno(label,value+"\n\nاستخدام هذه القراءة؟"):
                    editor.delete("1.0",END);editor.insert("1.0",value);break
        except Exception as exc: messagebox.showerror("تعذرت القراءة",str(exc))
    def import_names():
        from openpyxl import load_workbook
        from tkinter import simpledialog
        from difflib import get_close_matches
        if not active[0]: return
        file=filedialog.askopenfilename(filetypes=[("Excel","*.xlsx")])
        if not file: return
        wb=load_workbook(file,read_only=True,data_only=True)
        try:
            names={v.strip() for sheet in wb for row in sheet.values for v in row if isinstance(v,str) and v.strip()}
        finally: wb.close()
        text=editor.get("1.0","end-1c")
        matches=get_close_matches(text,names,n=5,cutoff=.35)
        if not matches: return messagebox.showinfo("دليل الأسماء","لا يوجد اقتراح قريب")
        idx=simpledialog.askinteger("اختر الاسم","\n".join(f"{i}. {n}" for i,n in enumerate(matches,1)),minvalue=1,maxvalue=len(matches))
        if idx: editor.delete("1.0",END);editor.insert("1.0",matches[idx-1])
    def template_export():
        commit()
        template=filedialog.askopenfilename(title="اختر قالب Word فارغاً بترويسة وتذييل",filetypes=[("Word","*.docx")])
        if not template: return
        dest=filedialog.asksaveasfilename(title="حفظ على القالب",defaultextension=".docx")
        if dest and Path(template).resolve()!=Path(dest).resolve():
            office.export_docx(model,dest,office.DEFAULT_FONT,flowing=True,template=template)
    def remember():
        if active[0]:
            val = editor.get("1.0","end-1c")
            terms[active[0][2]["text"]] = val
            tmp = terms_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(terms,ensure_ascii=False),"utf8")
            os.replace(tmp,terms_path)
            try:
                import lexicon
                lexicon.add_glossary_term(val)
            except Exception:
                pass
    def suggest():
        if active[0] and active[0][2]["text"] in terms:
            editor.delete("1.0",END)
            editor.insert("1.0",terms[active[0][2]["text"]])
    def save():
        commit()
        folder = filedialog.askdirectory(title="حفظ نسخة مراجعة")
        if not folder: return
        import tempfile
        dest = Path(tempfile.mkdtemp(prefix="MHMD-",dir=folder))
        office.export_docx(model,dest/"reviewed.docx",office.DEFAULT_FONT)
        office.export_docx(model,dest/"editable.docx",office.DEFAULT_FONT,flowing=True)
        office.export_xlsx(model,dest/"reviewed.xlsx",office.DEFAULT_FONT)
        (dest/"reviewed.doc.json").write_text(json.dumps(model,ensure_ascii=False),"utf8")
        messagebox.showinfo("تم الحفظ",str(dest))
    def compare():
        commit()
        other = filedialog.askopenfilename(filetypes=[("MHMD","*.doc.json")])
        if not other: return
        ref = json.loads(Path(other).read_text("utf8"))
        left = [r[2]["text"] for r in rows]
        right = [r[2]["text"] for r in entries(ref)]
        from tkinter.scrolledtext import ScrolledText
        from tkinter import Toplevel
        win = Toplevel(root)
        win.title("المقارنة · الملف الحالي ← الملف المختار")
        out = ScrolledText(win,wrap="word")
        out.pack(fill="both",expand=True)
        for tag,a,b,c,d in SequenceMatcher(None,left,right,autojunk=False).get_opcodes():
            if tag != "equal":
                out.insert(END,"− "+"\n− ".join(left[a:b])+"\n+ "+"\n+ ".join(right[c:d])+"\n\n")
        out.configure(state="disabled")
    def compare_print():
        from review_print import check
        try: check(model,path)
        except Exception as exc: messagebox.showerror("تعذر فحص الطباعة",str(exc))
    def folder_search():
        from tkinter import simpledialog, Toplevel
        from tkinter.scrolledtext import ScrolledText
        folder = filedialog.askdirectory(title="مجلد نتائج التحويل")
        if not folder: return
        term = simpledialog.askstring("بحث في مجلد","الكلمة أو الرقم")
        if not term: return
        out = ScrolledText(Toplevel(root),wrap="word")
        out.pack(fill="both",expand=True)
        for file in Path(folder).rglob("*.doc.json"):
            try:
                for pg, _, cell, label in entries(json.loads(file.read_text("utf8"))):
                    if term.casefold() in cell["text"].casefold():
                        out.insert(END,f'{file.name} · ص{pg["page"]} · {label} · {cell["text"]}\n')
            except (OSError,ValueError,KeyError) as exc: out.insert(END,f'{file.name} · {exc}\n')
        if not out.get("1.0","end-1c"): out.insert(END,"لم يعثر على نتائج")
        out.configure(state="disabled")
    from batch_review import replace
    more = ttk.Frame(root)
    more.pack(before=pane,fill="x")
    import benchmark_pairs
    ttk.Button(more,text="قياس ملفات مزدوجة",command=benchmark_pairs.run).pack(side="left")
    from continued_tables import export as join_tables
    ttk.Button(more,text="جداول ممتدة",command=lambda:(commit(),join_tables(model))).pack(side="left")
    ttk.Button(more,text="قالب Word",command=template_export).pack(side="left")
    ttk.Button(more,text="أسماء من Excel",command=import_names).pack(side="left")
    ttk.Button(more,text="إعادة قراءة الجزء",command=reread).pack(side="left")
    ttk.Button(more,text="تعديل عدة مستندات",command=lambda:replace(entries)).pack(side="left")
    for name,fn in [("فحص طباعة Word",compare_print),("بحث في مجلد",folder_search),("تذكر التصحيح",remember),("اقتراح محفوظ",suggest),("مقارنة تحويلين",compare),("تصدير المراجعة",save)]:
        ttk.Button(bar,text=name,command=fn).pack(side="left")
    items.bind("<<ListboxSelect>>",select)
    query.trace_add("write",refresh)
    refresh()
    root.mainloop()
    if source: source.close()


if __name__ == "__main__":
    run(Path(sys.argv[1]))
