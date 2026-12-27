from copy import deepcopy
from tkinter import filedialog,messagebox
import office_export


def export(model):
    pages = deepcopy(model["pages"])
    previous = None
    joined = 0
    for page in pages:
        blocks = page["blocks"]
        tables = [b for b in blocks if b["type"]=="table"]
        if not tables:
            previous=None
            continue
        first = tables[0]
        def headers(table):
            return [[c["text"].strip() for c in row] for row in table["rows"][:table["header_rows"]]]
        target=first
        if previous:
            last,prev_no=previous
            if (page["page"]==prev_no+1 and last["columns"]==first["columns"] and headers(first)
                and headers(first)==headers(last) and messagebox.askyesno("جدول ممتد",f'دمج جدول ص{prev_no} مع ص{page["page"]}؟')):
                head=first["header_rows"]
                offset=len(last["rows"])-head
                last["rows"].extend(first["rows"][head:])
                last["merges"].extend([[r+offset,c,end+offset,k] for r,c,end,k in first["merges"] if r>=head])
                blocks.remove(first)
                target=last
                joined+=1
        previous=(tables[-1] if len(tables)>1 else target,page["page"])
    if not joined: return messagebox.showinfo("جداول ممتدة","لم يُعتمد أي دمج")
    dest=filedialog.asksaveasfilename(defaultextension=".xlsx",filetypes=[("Excel","*.xlsx")])
    if dest: office_export.export_xlsx({**model,"pages":pages},dest,office_export.DEFAULT_FONT)
