# -*- coding: utf-8 -*-
"""MHMD — الواجهة: نافذة عربية تعمل محلياً على جهازك (لا يُرفع أي ملف للإنترنت).

    python app.py            يفتح الواجهة في المتصفح
    python app.py --no-open  يشغّل الخادم فقط ويطبع العنوان
"""

import argparse
import contextlib
import json
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import engine  # noqa: E402
import font_detect  # noqa: E402
import waraqa_reader  # noqa: E402
import viewer  # noqa: E402

# ---------------------------------------------------------------- عدة ملفات مفتوحة (تبويبات)
# كل طلب يحدد ملفه بالترويسة X-MHMD-Doc؛ WS يشير لملف الطلب الحالي (لكل خيط ملفه)
DOCS = {}
DOC_ORDER = []
_CUR = threading.local()


def new_doc():
    did = uuid.uuid4().hex[:8]
    DOCS[did] = viewer.Workspace()
    DOC_ORDER.append(did)
    return did


def use_doc(did):
    if did not in DOCS:
        did = DOC_ORDER[-1] if DOC_ORDER else new_doc()
    _CUR.doc = did
    return did


class _Current:
    def __getattr__(self, name):
        return getattr(DOCS[use_doc(getattr(_CUR, "doc", None))], name)

    def __setattr__(self, name, value):
        setattr(DOCS[use_doc(getattr(_CUR, "doc", None))], name, value)


WS = _Current()


def docs_list():
    out = []
    for did in DOC_ORDER:
        w = DOCS[did]
        out.append({"id": did, "name": w.name or "", "dirty": bool(w.dirty), "pages": len(w.pages)})
    return out


def st():
    """حالة الملف الحالي + قائمة التبويبات."""
    return {**WS.state(), "doc": use_doc(getattr(_CUR, "doc", None)), "docs": docs_list()}
WS_LOCK = threading.RLock()

TOKEN = secrets.token_urlsafe(18)
JOBS = {}
ORDER = []
LOCK = threading.Lock()
WORK = queue.Queue()
LAST_PING = time.time()
DESKTOP = False                 # داخل نافذة البرنامج (desktop.py) لا في المتصفح
MAX_UPLOAD = 600 * 1024 * 1024


def documents_dir():
    home = Path.home()
    for name in ("Documents", "المستندات"):
        if (home / name).is_dir():
            return home / name / "MHMD"
    return home / "MHMD"


def public(job):
    keys = ("id", "name", "status", "done", "total", "message", "error", "summary", "pages", "beside")
    return {k: job.get(k) for k in keys}


def add_job(path, pages, force_ocr, out_dir, beside):
    job = {"id": uuid.uuid4().hex[:12], "name": Path(path).name, "path": str(path), "pages": pages or "",
           "force_ocr": bool(force_ocr), "out_dir": str(out_dir) if out_dir else None, "beside": beside,
           "status": "queued", "done": 0, "total": 0, "message": "في الانتظار", "error": None,
           "summary": None, "cancel": False}
    with LOCK:
        JOBS[job["id"]] = job
        ORDER.append(job["id"])
    WORK.put(job["id"])
    return job


def friendly(error):
    text = str(error)
    if isinstance(error, PermissionError) or "Permission denied" in text:
        name = Path(getattr(error, "filename", "") or "").name
        if text.startswith("الملف"):                 # رسالة عربية واضحة من مكانها
            return text
        return (f"«{name}» مفتوح في برنامج آخر" if name else "الملف مفتوح في برنامج آخر") + \
            " (Word أو Excel أو قارئ PDF). أغلقه وحاول مرة ثانية."
    if isinstance(error, engine.Cancelled):
        return "أُلغي التحويل."
    if "password" in text.lower() or "encrypted" in text.lower():
        return "الملف محمي بكلمة مرور. احفظه بدون حماية ثم أعد المحاولة."
    if "cannot open" in text.lower() or "no objects found" in text.lower() or "FileDataError" in type(error).__name__:
        return "الملف تالف أو ليس PDF صالحاً."
    return text


def worker():
    while True:
        job = JOBS.get(WORK.get())
        if not job or job["cancel"]:
            if job:
                job.update(status="cancelled", message="أُلغي")
            continue
        job.update(status="running", message="بدء التحويل")

        def progress(done, total, message, job=job):
            job.update(done=done, total=total, message=message)

        try:
            summary = engine.convert(job["path"], job["out_dir"], job["pages"], "auto", job["force_ocr"],
                                     progress=progress, cancelled=lambda job=job: job["cancel"])
            if summary.get("empty"):                     # ما نقول «تم» على ناتج فاضي
                job.update(status="empty", summary=summary, message="ما طلع نص", done=summary["pages"], total=summary["pages"])
            else:
                job.update(status="done", summary=summary, message="تم", done=summary["pages"], total=summary["pages"])
        except engine.Cancelled:
            job.update(status="cancelled", message="أُلغي")
        except Exception as error:
            log = engine.work_dir() / "mhmd_errors.log"
            try:
                with open(log, "a", encoding="utf-8") as f:
                    f.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} {job['path']}\n{traceback.format_exc()}")
            except Exception:
                pass
            job.update(status="failed", error=friendly(error), message="فشل")


def open_path(path):
    path = str(path)
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 — يفتح ناتجنا فقط
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def dialog(kind, title="MHMD", folder="", name=""):
    """نوافذ ويندوز: فتح ملفات / حفظ باسم / اختيار مجلد (في عملية مستقلة حتى لا تتعارض مع الخادم)."""
    code = ("import json,sys,tkinter as tk\nfrom tkinter import filedialog\n"
            "kind,title,folder,name=sys.argv[1:5]\n"
            "r=tk.Tk();r.withdraw();r.attributes('-topmost',True)\n"
            "o=dict(title=title)\n"
            "if folder: o['initialdir']=folder\n"
            "if kind=='open': p=list(filedialog.askopenfilenames(filetypes=[('PDF','*.pdf'),('صور','*.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp')],**o))\n"
            "elif kind=='idimage': p=filedialog.askopenfilename(filetypes=[('صور أو PDF','*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff *.pdf')],**o)\n"
            "elif kind=='pdf_one': p=filedialog.askopenfilename(filetypes=[('PDF','*.pdf')],**o)\n"
            "elif kind=='docjson': p=filedialog.askopenfilename(filetypes=[('MHMD Review','*.doc.json'),('JSON','*.json')],**o)\n"
            "elif kind=='office': p=filedialog.askopenfilename(filetypes=[('PDF / Excel / Word','*.pdf *.xlsx *.xlsm *.docx')],**o)\n"
            "elif kind=='letters': p=list(filedialog.askopenfilenames(filetypes=[('كتب','*.pdf *.docx *.png *.jpg *.jpeg *.tif *.tiff')],**o))\n"
            "elif kind=='image': p=filedialog.askopenfilename(filetypes=[('صور','*.png *.jpg *.jpeg *.bmp *.webp')],**o)\n"
            "elif kind=='save': p=filedialog.asksaveasfilename(defaultextension='.pdf',initialfile=name,filetypes=[('PDF','*.pdf')],**o)\n"
            "else: p=filedialog.askdirectory(**o)\n"
            "sys.stdout.buffer.write(json.dumps(p or '').encode('utf-8'))")
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):
        exe = exe[:-5] + ".exe"
    flags = 0x08000000 if sys.platform == "win32" else 0
    r = subprocess.run([exe, "-c", code, kind, title, str(folder or ""), str(name or "")], capture_output=True,
                       timeout=1800, creationflags=flags)
    if r.returncode:
        raise RuntimeError("تعذر فتح نافذة الاختيار.")
    return json.loads(r.stdout.decode("utf-8") or '""')


OPENABLE = (".pdf",) + viewer.IMAGE_TYPES
PENDING = {}                     # ملفات محمية تنتظر كلمة المرور


def pick_files():
    return [p for p in (dialog("open", "MHMD - PDF") or []) if p.lower().endswith(OPENABLE) and Path(p).is_file()]


def user_dir():
    """بيانات المستخدم الدائمة (تبقى بعد التحديث): الملفات الأخيرة، الإعدادات، التواقيع."""
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "MHMD"
    base.mkdir(parents=True, exist_ok=True)
    return base


RECENT_LOCK = threading.Lock()
INBOX = []                      # ملفات أُرسلت من «فتح باستخدام» ويندوز تنتظر الواجهة
ON_EXTERNAL = None              # نافذة البرنامج تُعلَم فوراً (desktop.py)


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path, data):
    tmp = Path(path).with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def remember_recent(paths):
    """الملفات المفتوحة من الجهاز (لا المسحوبة) تظهر في الشاشة الرئيسية."""
    items = []
    for p in paths:
        p = Path(p)
        if "uploads" in p.parts or not p.is_file():
            continue
        items.append({"path": str(p), "name": p.name, "opened": time.time()})
    if not items:
        return
    with RECENT_LOCK:
        f = user_dir() / "recent.json"
        old = read_json(f, [])
        keep = {i["path"].lower() for i in items}
        write_json(f, (items + [x for x in old if x.get("path", "").lower() not in keep])[:40])


def recent_list():
    with RECENT_LOCK:
        items = read_json(user_dir() / "recent.json", [])
    out = []
    for x in items:
        p = Path(x.get("path", ""))
        try:
            st_ = p.stat()
        except OSError:
            continue                        # الملف حُذف أو نُقل
        out.append({**x, "size": st_.st_size, "folder": str(p.parent)})
    return out


def recent_thumb(path):
    """غلاف الملف (الصفحة الأولى) للشاشة الرئيسية، محفوظ مؤقتاً."""
    import hashlib
    p = Path(path)
    st_ = p.stat()
    key = hashlib.sha1(f"{p}|{st_.st_mtime}|{st_.st_size}".encode("utf-8")).hexdigest()[:20]
    folder = user_dir() / "thumbs"
    folder.mkdir(exist_ok=True)
    cached = folder / (key + ".jpg")
    if cached.exists():
        return cached.read_bytes()
    import pymupdf as fitz
    with viewer.LOCK:
        with fitz.open(p) as doc:
            if doc.needs_pass or not doc.page_count:
                raise ValueError("locked")
            page = doc[0]
            zoom = 300 / max(1.0, page.rect.width)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            size, samples, n = (pix.width, pix.height), bytes(pix.samples), pix.n
    data = viewer.encode_image(size, samples, n)
    cached.write_bytes(data)
    return data


DEFAULT_SETTINGS = {"theme": "paper", "fit": "width", "font": "Sakkal Majalla", "size": 16, "autohide": True,
                    "dim": False, "spread": False,
                    "paper": "A4", "printer": "", "printDuplex": "", "printColor": "1", "compress": "medium", "ui": "", "uiSeen": "",
                    # 2.6: الخصوصية، الترحيب، ختم الوارد والصادر، مراقبة مجلد
                    "welcomed": False,
                    "regOrg": "", "regPos": "auto", "watchDir": "", "watchOn": False,
                    "waraqaOn": True,        # 2.8.8: ورقة، قارئ ثاني لكلمات السكانر (شغال تلقائي)
                    "autoCopy": True,        # 2.8.6: التحديد ينسخ فوراً
                    }
UIS = ("modern", "studio")


def settings():
    return {**DEFAULT_SETTINGS, **read_json(user_dir() / "settings.json", {})}


def current_ui():
    """الواجهة المختارة: studio («المكتب»، الافتراضية) أو modern («الهادئة»).
    الواجهة القديمة أُزيلت في 2.6: من كان عليها ينتقل لـ«المكتب»."""
    st = settings()
    if st.get("ui") not in UIS:
        st = save_settings({"ui": "studio"})
    return st["ui"]


def save_settings(values):
    cur = settings()
    for k, v in (values or {}).items():
        if k in DEFAULT_SETTINGS and isinstance(v, type(DEFAULT_SETTINGS[k])):
            cur[k] = v
    if cur.get("ui") not in UIS:
        cur["ui"] = "studio"
    cur.pop("classic", None)
    cur["uiSeen"] = "2.6"
    write_json(user_dir() / "settings.json", cur)
    on = bool(cur.get("waraqaOn"))
    if on != waraqa_reader.ENABLED:                   # تغيّر القارئ: صفحات السكانر المفتوحة تنقرا من جديد
        waraqa_reader.ENABLED = on
        for w in list(DOCS.values()):
            for src in list(w.sources.values()):
                for i in list(src.get("scan_pages", ())):
                    src["text"].pop(i, None)
                src.get("scan_pages", set()).clear()
    return cur


# ---------------------------------------------------------------- سجل الوارد والصادر
REG_LOCK = threading.Lock()
REG_TYPES = {"in": "وارد", "out": "صادر"}


def register_file():
    return user_dir() / "سجل الوارد والصادر.csv"


def register_next(kind, year=None):
    """الرقم التالي لكل نوع (وارد/صادر) في كل سنة، دون حجزه."""
    year = str(year or time.strftime("%Y"))
    data = read_json(user_dir() / "register.json", {})
    return int(data.get(f"{kind}-{year}", 0)) + 1


def register_commit(kind, number, org, file_name, subject="", year=None):
    """يثبّت الرقم ويضيف سطراً لسجل CSV (يفتح في Excel بالعربي)."""
    import csv
    year = str(year or time.strftime("%Y"))
    with REG_LOCK:
        f = user_dir() / "register.json"
        data = read_json(f, {})
        key = f"{kind}-{year}"
        data[key] = max(int(data.get(key, 0)), int(number))
        write_json(f, data)
        log = register_file()
        new = not log.exists()
        with open(log, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["التاريخ", "النوع", "الرقم", "الجهة", "الملف", "الموضوع"])
            w.writerow([time.strftime("%Y-%m-%d %H:%M"), REG_TYPES.get(kind, kind), f"{year}/{number}", org,
                        file_name, subject])


# ---------------------------------------------------------------- مراقبة مجلد (تحويل تلقائي)
WATCH = {"seen": set(), "dir": None, "sizes": {}}


def watch_tick():
    """ملفات PDF الجديدة في المجلد المراقب تتحول تلقائياً (الناتج بجانبها). الموجودة قبل التفعيل لا تُحوَّل."""
    st = settings()
    folder = Path(st.get("watchDir") or "")
    if not st.get("watchOn") or not st.get("watchDir") or not folder.is_dir():
        WATCH["dir"] = None
        return []
    files = {}
    for p in folder.glob("*.pdf"):
        try:
            s = p.stat()
        except OSError:
            continue
        files[f"{p}|{s.st_mtime_ns}"] = (p, s.st_size)
    if WATCH["dir"] != str(folder):                  # تفعيل جديد: الموجود الآن يُعتبر قديماً
        WATCH.update(dir=str(folder), seen=set(files), sizes={})
        return []
    started = []
    for key, (p, size) in files.items():
        if key in WATCH["seen"]:
            continue
        if WATCH["sizes"].get(key) != size:          # الملف ما زال يُنسخ: ننتظر حتى يثبت حجمه
            WATCH["sizes"][key] = size
            continue
        WATCH["seen"].add(key)
        WATCH["sizes"].pop(key, None)
        started.append(add_job(p, "", False, None, True))
    return started


def watcher():
    while True:
        time.sleep(6)
        try:
            watch_tick()
        except Exception:
            pass


def page_out_name(w, uids):
    """«كتاب - صفحة 3.pdf»."""
    nums = [i for i, p in enumerate(w.pages, 1) if p["uid"] in set(uids)]
    stem = re.sub(r'[\\/:*?"<>|]', " ", Path(w.name or "MHMD").stem).strip()[:80] or "MHMD"
    where = str(nums[0]) if len(nums) == 1 else f"{nums[0]}-{nums[-1]}" if nums[-1] - nums[0] + 1 == len(nums) else f"{len(nums)} صفحات"
    return f"{stem} - {'صفحة' if len(nums) == 1 else 'صفحات'} {where}.pdf"


def new_window(path):
    """نافذة مستقلة لملف (برنامج ثاني لحاله: إغلاق وحدة ما يسكر الثانية)."""
    if not DESKTOP:
        return False
    cmd = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(HERE / "desktop.py")]
    subprocess.Popen(cmd + ["--solo", str(path)])
    return True


PAGE_HINT = {}                   # ملف انفتح من الأرشيف: الصفحة اللي يروح لها


def external_open(paths, page=None):
    """ملفات من ويندوز («فتح باستخدام»، النقر المزدوج، أو نسخة ثانية من البرنامج).
    page: رقم صفحة (من 1) يروح لها بعد الفتح، مثل نتيجة بحث الأرشيف."""
    ok = [str(Path(p).resolve()) for p in paths if str(p).lower().endswith(OPENABLE) and Path(p).is_file()]
    if ok and page:
        PAGE_HINT[ok[0]] = int(page)
    if ok:
        INBOX.extend(ok)
        if ON_EXTERNAL:
            try:
                ON_EXTERNAL()
            except Exception:
                pass
    return len(ok)


def signatures_dir():
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "MHMD" / "signatures"
    base.mkdir(parents=True, exist_ok=True)
    return base


def page_index(uid):
    """موضع صفحة في المستند (للإدراج قبلها). None = آخر الملف."""
    if not uid:
        return None
    for i, p in enumerate(WS.pages):
        if p["uid"] == uid:
            return i
    return None


def open_files(paths, mode, password=None, at=None):
    """يفتح أو يدمج ملفات. «open» يفتح كل ملف في تبويب مستقل؛ «append» يضيف للملف الحالي
    (في آخره، أو عند الموضع at). ملف محمي يعيد طلب كلمة مرور بدل الخطأ."""
    before = {p["uid"] for p in WS.pages}
    try:
        if mode == "append" and WS.pages:
            errors = WS.append(paths, password=password, at=at)
        else:
            errors = []
            for i, path in enumerate(paths):
                if WS.pages:                         # التبويب الحالي مشغول: تبويب جديد
                    use_doc(new_doc())
                try:
                    errors += WS.open([path], password=password)
                except viewer.NeedPassword as locked:
                    locked.remaining = list(paths[i + 1:])
                    raise locked
        remember_recent(paths)
        added = [p["uid"] for p in WS.pages if p["uid"] not in before] if mode == "append" else []
        return {"errors": errors, "added": added, **st()}
    except viewer.NeedPassword as locked:
        token = uuid.uuid4().hex[:12]
        if at is not None:                           # ما أُضيف قبل الملف المحمي يزيح موضع الإدراج
            at += sum(1 for p in WS.pages if p["uid"] not in before)
        PENDING[token] = {"path": locked.path, "rest": getattr(locked, "remaining", []),
                          "mode": "append" if (mode == "append" or WS.pages) else "open", "at": at}
        return {"need_password": token, "name": Path(locked.path).name, "wrong": bool(password), **st()}


# ---------------------------------------------------------------- الطباعة والهويات والمقارنة
PRINT_JOBS = {}                  # ملفات جاهزة للطباعة (بحجم الورق المختار)
ID_IMAGES = {}                   # صور الهويات المختارة (في الذاكرة فقط)
CMP_JOBS = {}                    # جلسات مقارنة ملفين PDF
WS_TASK = None                   # تقدم عملية جارية (حفظ قابل للبحث / تصدير صور / فصل)


def _ws_progress(label):
    def cb(done, total):
        global WS_TASK
        WS_TASK = {"label": label, "done": int(done), "total": max(1, int(total))}
    return cb


def print_dir():
    d = engine.work_dir() / "print"
    d.mkdir(parents=True, exist_ok=True)
    return d


def new_print_job(doc):
    import print_layout
    for old in list(PRINT_JOBS)[:-4]:             # نبقي آخر خمسة فقط
        try:
            viewer.remove_quietly(PRINT_JOBS.pop(old)["path"])
        except Exception:
            pass
    jid = uuid.uuid4().hex[:12]
    path = print_dir() / f"{jid}.pdf"
    with viewer.LOCK:
        doc.save(path, garbage=3, deflate=True)
    pages = [[round(p.rect.width / print_layout.MM, 1), round(p.rect.height / print_layout.MM, 1)] for p in doc]
    PRINT_JOBS[jid] = {"path": str(path), "pages": pages}
    return {"job": jid, "pages": pages}


def print_page_image(jid, i):
    """صورة ورقة الطباعة بدقة الطابعة (300 نقطة/إنش، و240 للورق الكبير)."""
    import pymupdf as fitz
    job = PRINT_JOBS[jid]
    w, h = job["pages"][i]
    dpi = 300 if max(w, h) <= 300 else 240
    with viewer.LOCK:
        with fitz.open(job["path"]) as d:
            pix = d[i].get_pixmap(dpi=dpi, alpha=False)
    return pix.tobytes("jpeg", jpg_quality=92)


def keep_id_image(img):
    for old in list(ID_IMAGES)[:-7]:
        ID_IMAGES.pop(old, None)
    key = uuid.uuid4().hex[:10]
    ID_IMAGES[key] = img
    return key


def ws_folder():
    """مجلد الملف المفتوح (لاقتراحه عند الحفظ)؛ الملفات المسحوبة لا يُعرف مجلدها فنقترح المستندات."""
    first = next((WS.sources[p["sid"]] for p in WS.pages), None)
    if first and "uploads" not in Path(first["path"]).parts:
        return Path(first["path"]).parent
    d = documents_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_upload(handler, name, length):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", unquote(name)).strip() or "file.pdf"
    if not name.lower().endswith(OPENABLE):
        raise ValueError("الملف ليس PDF ولا صورة")
    if length <= 0 or length > MAX_UPLOAD:
        raise ValueError("حجم الملف غير مقبول")
    folder = engine.work_dir() / "uploads" / uuid.uuid4().hex[:8]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    remaining = length
    with open(target, "wb") as f:
        while remaining > 0:
            chunk = handler.rfile.read(min(1 << 20, remaining))
            if not chunk:
                break
            f.write(chunk)
            remaining -= len(chunk)
    return target


def ws_convert(uids, force_ocr):
    """يحوّل المستند المفتوح (أو الصفحات المحددة) إلى Word وExcel."""
    pages = WS.pages if not uids else [p for p in WS.pages if p["uid"] in set(uids)]
    if not pages:
        raise ValueError("لا توجد صفحات")
    sids = {p["sid"] for p in pages}
    src = WS.sources[pages[0]["sid"]]
    known = "uploads" not in Path(src["path"]).parts
    plain = (len(sids) == 1 and all(not p["rot"] for p in pages) and not src.get("edited") and not src.get("blank")
             and not any(WS.objects.get(p["uid"]) for p in pages)
             and not src.get("protected") and Path(src["path"]).suffix.lower() == ".pdf"
             and [p["index"] for p in pages] == sorted({p["index"] for p in pages}))
    if plain:       # صفحات من ملف واحد بترتيبها الأصلي: نحوّل الأصل مباشرة
        whole = len(pages) == src["count"]
        spec = "" if whole else ",".join(str(p["index"] + 1) for p in pages)
        out = None if known else documents_dir() / Path(src["name"]).stem
        return add_job(src["path"], spec, force_ocr, out, known)
    folder = engine.work_dir() / "export" / uuid.uuid4().hex[:8]
    path, _ = WS.write(folder / (Path(WS.name or src["name"]).stem + ".pdf"), [p["uid"] for p in pages])
    out = (Path(src["path"]).parent if known else documents_dir()) / (Path(path).stem + "_MHMD")
    return add_job(path, "", force_ocr, out, known)


def install_tesseract():
    cmd = [sys.executable, "--setup-tools"] if getattr(sys, "frozen", False) else [sys.executable, str(HERE / "setup_tools.py")]
    r = subprocess.run(cmd, capture_output=True, timeout=1800, creationflags=0x08000000 if sys.platform == "win32" else 0)
    ok = bool(engine.find_tesseract())
    return ok, (r.stdout + r.stderr).decode("utf-8", "replace")[-600:]


FREEZE = {"last": 0.0}
SLOW_OK = ("/api/dialog", "/api/open", "/api/pick")   # نوافذ اختيار ومهام طويلة: الانتظار فيها طبيعي


@contextlib.contextmanager
def slow_watch(what, after=10.0):
    """إذا طلب من الواجهة تأخر أكثر من 10 ثواني (= البرنامج يبين معلّق)، نكتب وين كل خيط واقف
    في freeze.log بمجلد بيانات البرنامج، مرة كل دقيقة بالأكثر. هذا اللي يدلنا على سبب التعليق."""
    def dump():
        now = time.time()
        if now - FREEZE["last"] < 60:
            return
        FREEZE["last"] = now
        try:
            names = {t.ident: t.name for t in threading.enumerate()}
            parts = [f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} MHMD {engine.VERSION} — {what} ما رد خلال {after:.0f} ث"]
            for ident, frame in sys._current_frames().items():
                parts.append(f"-- {names.get(ident, ident)}\n" + "".join(traceback.format_stack(frame)[-12:]))
            log = user_dir() / "freeze.log"
            if log.is_file() and log.stat().st_size > 2_000_000:
                log.replace(log.with_suffix(".old.log"))
            with open(log, "a", encoding="utf-8") as f:
                f.write("\n".join(parts))
        except Exception:
            pass
    if any(what.split(" ", 1)[-1].startswith(p) for p in SLOW_OK):
        yield
        return
    timer = threading.Timer(after, dump)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


class Handler(BaseHTTPRequestHandler):
    server_version = "MHMD"

    def log_message(self, *args):
        pass

    def send_json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost") and self.headers.get("X-MHMD-Token") == TOKEN

    def workspace(self, action, body):
        global WS_TASK
        uids = body.get("uids") or None
        if action == "combine":                      # كل الملفات المفتوحة (بترتيب التبويبات) في ملف واحد جديد
            docs = [d for d in DOC_ORDER if DOCS[d].pages]
            if len(docs) < 2:
                raise ValueError("افتح أكثر من ملف أولاً")
            base = engine.work_dir() / "open" / f"combine-{uuid.uuid4().hex[:8]}"
            paths = []
            for i, did in enumerate(docs):
                w = DOCS[did]
                folder = base / str(i)
                folder.mkdir(parents=True, exist_ok=True)
                name = Path(w.name or f"ملف {i + 1}").stem + ".pdf"
                target = folder / name                     # باسم الملف الأصلي (يظهر تحت كل صفحة)
                w.write(target)                            # بالتعديلات والتواقيع والتدوير كما هي
                paths.append(str(target))
            combined = new_doc()
            use_doc(combined)
            errors = WS.open(paths)
            WS.name = "ملف مدمج.pdf"
            WS.dirty = True
            kept = 0
            for did in docs:                           # الأصلية بلا تعديلات تُغلق (موجودة على الجهاز)؛ المعدّلة تبقى
                w = DOCS[did]
                if w.dirty or any(w.objects.values() if isinstance(w.objects, dict) else w.objects):
                    kept += 1
                    continue
                w.close_all()
                DOC_ORDER.remove(did)
                DOCS.pop(did, None)
            use_doc(combined)
            return {"errors": errors, "combined": len(paths), "kept": kept, **st()}
        if action == "insert":                       # ملفات PDF أو صور داخل المستند قبل صفحة معيّنة (أو في آخره)
            paths = body.get("paths") or pick_files()
            paths = [p for p in paths if str(p).lower().endswith(OPENABLE) and Path(p).is_file()]
            if not paths:
                return {"cancelled": True, **st()}
            return open_files(paths, "append", at=page_index(body.get("before")))
        if action in ("open", "append"):
            paths = pick_files()
            if not paths:
                return {"cancelled": True, **st()}
            return open_files(paths, action)
        if action == "open_paths":                  # ملف من القائمة الأخيرة أو من ويندوز
            paths = [p for p in body.get("paths") or [] if str(p).lower().endswith(OPENABLE) and Path(p).is_file()]
            if not paths:
                raise ValueError("الملف غير موجود (ربما نُقل أو حُذف)")
            for did in DOC_ORDER:                     # مفتوح أصلاً: انتقل لتبويبه
                w = DOCS[did]
                if len(paths) == 1 and any(Path(x["path"]) == Path(paths[0]) for x in w.sources.values()) and len(w.sources) == 1:
                    use_doc(did)
                    return {**st(), "objects": WS.objects, "existing": True}
            return open_files(paths, "open", body.get("password"))
        if action == "page_out":                    # صفحة (أو أكثر) تطلع بنافذة لحالها
            did = use_doc(getattr(_CUR, "doc", None))
            count = len([p for p in WS.pages if p["uid"] in set(uids or [])])
            if not count:
                raise ValueError("الصفحة غير موجودة")
            folder = engine.work_dir() / "out" / uuid.uuid4().hex[:8]
            path, _ = DOCS[did].write(folder / page_out_name(DOCS[did], uids), uids)
            return {"window": new_window(path), "path": str(path)}
        if action == "tab_out":                     # تبويب يطلع بنافذة لحاله
            w = DOCS[use_doc(body.get("doc"))]
            if len(w.sources) != 1 or w.dirty or any(w.objects.values()):
                raise ValueError("احفظ التعديلات أول، وبعدها طلّع الملف بنافذة لحاله")
            path = next(iter(w.sources.values()))["path"]
            if not Path(path).is_file():
                raise ValueError("الملف مو موجود بمكانه الأصلي")
            return {"window": new_window(path)}
        if action == "inbox":
            paths = list(dict.fromkeys(INBOX))
            INBOX.clear()
            if not paths:
                return {"empty": True}
            hint = PAGE_HINT.pop(paths[0], None) if len(paths) == 1 else None
            tabs = {}                                  # الملفات المفتوحة: نروح لتبويبها بدل ما ينفتح مرتين
            for did in DOC_ORDER:
                w = DOCS[did]
                if len(w.sources) == 1:
                    tabs[Path(next(iter(w.sources.values()))["path"])] = did
            fresh = [p for p in paths if Path(p) not in tabs]
            if fresh:
                r = open_files(fresh, "open")
            else:
                use_doc(tabs[Path(paths[-1])])
                r = {**st(), "objects": WS.objects, "existing": True}
            if hint and isinstance(r, dict) and not r.get("need_password"):
                r["goto"] = hint - 1
            return r
        if action == "outline":
            return {"items": WS.outline()}
        if action == "unlock":
            job = PENDING.get(body.get("token"))
            if not job:
                raise ValueError("انتهت صلاحية الطلب، افتح الملف مرة أخرى")
            at = job.get("at")
            n0 = len(WS.pages)
            r = open_files([job["path"]], job["mode"], body.get("password") or "", at=at)
            if r.get("need_password"):
                PENDING[r["need_password"]]["rest"] = job["rest"]
                return r
            PENDING.pop(body.get("token"), None)
            if job["rest"]:
                if at is not None:
                    at += len(WS.pages) - n0
                return open_files(job["rest"], "append", at=at)
            return r
        if action == "fonts":
            return {"fonts": [f["name"] for f in viewer.available_fonts()]}
        if action == "signatures":
            return {"items": [{"id": f.stem, "data": "data:image/png;base64," + __import__("base64").b64encode(f.read_bytes()).decode()}
                              for f in sorted(signatures_dir().glob("*.png"), key=lambda f: f.stat().st_mtime)]}
        if action == "signature_save":
            import base64
            data = base64.b64decode((body.get("image") or "").split(",", 1)[-1])
            if not data.startswith(b"\x89PNG") or len(data) > 4_000_000:
                raise ValueError("صورة التوقيع غير صالحة")
            (signatures_dir() / f"{int(time.time() * 1000)}.png").write_bytes(data)
            return {"ok": True}
        if action == "signature_delete":
            name = re.sub(r"[^0-9]", "", str(body.get("id")))
            if name:
                (signatures_dir() / f"{name}.png").unlink(missing_ok=True)
            return {"ok": True}
        if action == "pick_image":
            import base64
            path = dialog("image", "MHMD - صورة")
            if not path or not Path(path).is_file():
                return {"cancelled": True}
            import pymupdf as fitz
            with fitz.open(path) as img:          # أي صيغة صورة → PNG
                pix = img[0].get_pixmap(alpha=True) if img.page_count else None
            if pix is None:
                raise ValueError("تعذر قراءة الصورة")
            return {"image": "data:image/png;base64," + base64.b64encode(pix.tobytes("png")).decode(),
                    "w": pix.width, "h": pix.height}
        if action == "close":
            did = use_doc(getattr(_CUR, "doc", None))
            WS.close_all()
            if len(DOC_ORDER) > 1:
                DOC_ORDER.remove(did)
                DOCS.pop(did, None)
                use_doc(DOC_ORDER[-1])
            return st()
        if action == "switch":
            use_doc(body.get("doc"))
            return {**st(), "objects": WS.objects}
        if action == "objects":
            WS.set_objects(body.get("objects") or {})
            return {"ok": True, "dirty": WS.dirty}
        if action == "fontfile":
            return {"error": "use GET"}
        if action == "edit":
            if "objects" in body:
                WS.set_objects(body.get("objects") or {})
            WS.edit(body.get("op"), body.get("uids") or [], body.get("angle", 90), body.get("before"))
            return {**st(), "objects": WS.objects}
        if action in ("undo", "redo"):
            WS.step(back=action == "undo")
            return st()
        if action == "text_layer":
            return WS.text_layer(body.get("uid"), bool(body.get("ocr")))
        if action == "read_area":
            return WS.read_area(body.get("uid"), body.get("rows"))
        if action == "search":
            return WS.search(body.get("q", ""), whole=bool(body.get("whole")), fuzzy=body.get("fuzzy", True) is not False)
        if action == "index":
            WS.index_scans(priority_uid=body.get("uid"))
            return st()
        if action == "annotations":
            return {"items": WS.annotations()}
        if action == "compare":
            import diff_pdf
            for old in list(CMP_JOBS)[:-4]:
                old_job = CMP_JOBS.pop(old, None)
                if old_job and old_job.get("tmp_a"):
                    Path(old_job["tmp_a"]).unlink(missing_ok=True)
                if old_job and old_job.get("tmp_b"):
                    Path(old_job["tmp_b"]).unlink(missing_ok=True)

            def doc_pdf(ws_obj, label):
                sids = {p["sid"] for p in ws_obj.pages}
                src = ws_obj.sources[ws_obj.pages[0]["sid"]]
                plain = (len(sids) == 1 and all(not p["rot"] for p in ws_obj.pages)
                         and not src.get("edited") and not ws_obj.objects and not src.get("blank")
                         and len(ws_obj.pages) == src["count"]
                         and [p["index"] for p in ws_obj.pages] == list(range(src["count"])))
                if plain:
                    return src["local"], None
                tmp = engine.work_dir() / "export" / f"cmp-{uuid.uuid4().hex[:8]}.pdf"
                tmp.parent.mkdir(parents=True, exist_ok=True)
                ws_obj.write(tmp)
                return str(tmp), str(tmp)

            path_a, tmp_a = doc_pdf(WS, "A")
            name_a = WS.name or "الملف الحالي"
            other_did = body.get("other_doc")
            if other_did and other_did in DOCS and DOCS[other_did].pages:
                other_ws = DOCS[other_did]
                path_b, tmp_b = doc_pdf(other_ws, "B")
                name_b = other_ws.name or "الملف الثاني"
            else:
                picked = body.get("path") or dialog("pdf_one", "MHMD - اختر الملف للمقارنة")
                if not picked or not Path(picked).is_file():
                    if tmp_a:
                        Path(tmp_a).unlink(missing_ok=True)
                    return {"cancelled": True}
                path_b, tmp_b = str(picked), None
                name_b = Path(picked).name
            res = diff_pdf.compare_paths(path_a, path_b, name_a=name_a, name_b=name_b)
            cid = uuid.uuid4().hex[:10]
            CMP_JOBS[cid] = {"a": path_a, "b": path_b, "tmp_a": tmp_a, "tmp_b": tmp_b}
            res["cmp_id"] = cid
            return res
        if action == "compare_preview":
            import diff_pdf
            job = CMP_JOBS.get(body.get("cmp_id"))
            if not job:
                raise ValueError("انتهت جلسة المقارنة، أعد المقارنة")
            return diff_pdf.preview_page(job["a"], job["b"], body.get("page", 1))
        if action == "printers":                    # الطابعات المثبتة (للطباعة المباشرة)
            import winprint
            try:
                found = winprint.printers()
            except Exception:
                found = []
            return {"native": winprint.available() and bool(found), "printers": found}
        if action == "print_native":                # إرسال مهمة جاهزة (بحجم الورق المختار) للطابعة المختارة
            import winprint
            job = PRINT_JOBS.get(body.get("job"))
            if not job:
                raise ValueError("انتهت صلاحية مهمة الطباعة، اضغط طباعة مرة ثانية")
            name = body.get("printer") or winprint.default_printer()
            if not name:
                raise ValueError("ما في طابعة مثبتة على الجهاز")
            n = winprint.print_pdf(job["path"], name, int(body.get("copies") or 1), body.get("duplex") or "",
                                   bool(body.get("color", True)), title=body.get("title") or "MHMD")
            return {"printed": n, "printer": name}
        if action == "id_load":                     # صورة وجه/ظهر الهوية: ملف، صفحة من الملف المفتوح، أو سحب وإفلات
            import base64
            import print_layout
            src = body.get("source")
            if src == "page":
                data = WS.render(body.get("uid"), 2600, "png")
            elif src == "data":
                data = base64.b64decode((body.get("data") or "").split(",", 1)[-1])
                if len(data) > 60_000_000:
                    raise ValueError("الصورة كبيرة جداً")
            else:
                path = dialog("idimage", "MHMD - صورة الهوية")
                if not path or not Path(path).is_file():
                    return {"cancelled": True}
                data = Path(path).read_bytes()
            img = print_layout.load_image(data)
            h, w = img.shape[:2]
            return {"key": keep_id_image(img), "w": w, "h": h, "cards": print_layout.detect_cards(img),
                    "preview": "data:image/jpeg;base64," + base64.b64encode(print_layout.thumb_jpeg(img)).decode()}
        if action == "id_extra":                    # مستند تحت البطاقات: صورة، أو PDF (يبقى نصاً حاداً)، أو صفحة الملف المفتوح
            import base64
            import pymupdf as fitz
            import print_layout
            src = body.get("source")
            folder = engine.work_dir() / "print"
            folder.mkdir(parents=True, exist_ok=True)
            pdf_path = None
            if src == "page":
                pdf_path = folder / f"extra-{uuid.uuid4().hex[:8]}.pdf"
                WS.write(pdf_path, [body.get("uid")])
            else:
                if src == "data":
                    data = base64.b64decode((body.get("data") or "").split(",", 1)[-1])
                    name = body.get("name") or "file"
                else:
                    path = dialog("idimage", "MHMD - مستند تحت البطاقات (صورة أو PDF)")
                    if not path or not Path(path).is_file():
                        return {"cancelled": True}
                    data, name = Path(path).read_bytes(), Path(path).name
                if data[:5] == b"%PDF-" or name.lower().endswith(".pdf"):
                    pdf_path = folder / f"extra-{uuid.uuid4().hex[:8]}.pdf"
                    pdf_path.write_bytes(data)
                else:
                    img = print_layout.load_image(data)
                    h, w = img.shape[:2]
                    return {"key": keep_id_image(img), "kind": "image", "pages": 1, "name": name, "w": w, "h": h,
                            "cards": [[[0, 0], [1, 0], [1, 1], [0, 1]]] + print_layout.detect_cards(img),
                            "preview": "data:image/jpeg;base64," + base64.b64encode(print_layout.thumb_jpeg(img)).decode()}
            with viewer.LOCK, fitz.open(pdf_path) as d:
                count = d.page_count
                pix = d[0].get_pixmap(dpi=50, alpha=False)
            key = keep_id_image({"pdf": str(pdf_path)})
            return {"key": key, "kind": "pdf", "pages": count, "name": Path(body.get("name") or pdf_path.name).name,
                    "preview": "data:image/jpeg;base64," + base64.b64encode(pix.tobytes("jpeg", jpg_quality=80)).decode()}
        if action == "id_extra_page":               # معاينة صفحة أخرى من PDF المستند الإضافي
            import base64
            import pymupdf as fitz
            item = ID_IMAGES.get(body.get("key"))
            if not isinstance(item, dict):
                raise ValueError("اختر المستند مرة ثانية")
            with viewer.LOCK, fitz.open(item["pdf"]) as d:
                n = max(0, min(int(body.get("page", 0)), d.page_count - 1))
                pix = d[n].get_pixmap(dpi=50, alpha=False)
            return {"preview": "data:image/jpeg;base64," + base64.b64encode(pix.tobytes("jpeg", jpg_quality=80)).decode()}
        if action == "id_build":
            import base64
            import print_layout
            enh = bool(body.get("enhance"))

            def crop(c):
                item = ID_IMAGES.get((c or {}).get("key"))
                if item is None or isinstance(item, dict):
                    return None
                im = print_layout.warp_card(item, c.get("corners") or [[0, 0], [1, 0], [1, 1], [0, 1]], c.get("rotate", 0))
                return print_layout.enhance(im) if enh else im

            def doc_entry(c):
                item = ID_IMAGES.get((c or {}).get("key"))
                if isinstance(item, dict):
                    return {"type": "doc", "pdf": item["pdf"], "page": int(c.get("page") or 0)}
                im = crop(c)
                return {"type": "doc", "image": im} if im is not None else None

            items = body.get("items")
            if items is None:                          # الشكل القديم: وجه وظهر ومستند واحد
                items = [{"type": "card", "front": body.get("front"), "back": body.get("back")}]
                if body.get("extra"):
                    items.append({"type": "doc", **body["extra"]})
            entries = []
            for it in items:
                if it.get("type") == "doc":
                    e = doc_entry(it)
                    if e:
                        entries.append(e)
                else:
                    imgs = [im for im in (crop(it.get("front")), crop(it.get("back"))) if im is not None]
                    if imgs:
                        entries.append({"type": "card", "images": imgs})
            if not entries:
                raise ValueError("اختر صورة الوجه أو الظهر أولاً")
            with viewer.LOCK:
                doc = print_layout.id_sheet(entries, body.get("paper", "A4"), float(body.get("scale") or 1),
                                            body.get("layout", "side"), body.get("position", "top"),
                                            bool(body.get("border", True)))
            out = body.get("out", "preview")
            if out == "preview":
                with viewer.LOCK:
                    pixes = [pg.get_pixmap(dpi=int(body.get("dpi") or 60), alpha=False) for pg in doc]
                images = ["data:image/jpeg;base64," + base64.b64encode(px.tobytes("jpeg", jpg_quality=85)).decode() for px in pixes]
                return {"image": images[0], "images": images}
            if out == "print":
                return new_print_job(doc)
            folder = documents_dir()
            folder.mkdir(parents=True, exist_ok=True)
            if out == "save":
                target = body.get("path") or dialog("save", "MHMD - حفظ الهوية", folder, "هوية.pdf")
                if not target:
                    return {"cancelled": True}
            else:
                target = unique(folder / "هوية.pdf")
            with viewer.LOCK:
                doc.save(str(target), garbage=3, deflate=True)
            if out == "open":
                return open_files([str(target)], "open")
            return {"saved": str(target)}
        if action == "convert":
            return {"job": public(ws_convert(uids, body.get("ocr")))}
        if action == "register_info":               # الرقم التالي واسم الجهة المحفوظ
            st_ = settings()
            return {"next": {k: register_next(k) for k in REG_TYPES}, "year": time.strftime("%Y"),
                    "org": st_.get("regOrg", ""), "position": st_.get("regPos", "auto"),
                    "log": str(register_file()), "log_exists": register_file().exists()}
        if action == "register_log":                # فتح سجل الوارد والصادر في Excel
            if not register_file().exists():
                raise ValueError("السجل فاضي: ما استخدمت ختم الوارد أو الصادر بعد.")
            open_path(register_file())
            return {"ok": True}
        if not WS.pages:
            raise ValueError("افتح ملفاً أولاً")
        stem = Path(WS.name or "document").stem
        if action == "register_stamp":              # ختم وارد/صادر برقم تسلسلي على الصفحة الأولى (أو الحالية)
            kind = body.get("kind") if body.get("kind") in REG_TYPES else "in"
            year = time.strftime("%Y")
            number = int(body.get("number") or register_next(kind, year))
            org = str(body.get("org") or "").strip()[:80]
            position = body.get("position") if body.get("position") in ("auto", "top-left", "top-right", "bottom-left", "bottom-right") else "auto"
            uid = body.get("uid") or WS.pages[0]["uid"]
            r = WS.stamp({"kind": "register", "org": org, "title": REG_TYPES[kind], "number": f"{year}/{number}",
                          "date": time.strftime("%d/%m/%Y"), "position": position, "font": body.get("font"),
                          "color": "#0b4573" if kind == "in" else "#8a2b0e"}, [uid])
            register_commit(kind, number, org, WS.name or "", str(body.get("subject") or "")[:200], year)
            save_settings({"regOrg": org, "regPos": position})
            return {"result": {**r, "number": f"{year}/{number}", "kind": REG_TYPES[kind]}, **st()}
        if action == "sensitive_find":
            return WS.find_sensitive(body.get("kinds") or None, uids)
        if action == "sensitive_redact":
            r = WS.redact_sensitive(body.get("kinds") or None, uids, body.get("ids") or None)
            return {"result": r, **st()}
        if action == "clean_photo":                 # صور الجوال: قص الحواف وتعديل الميلان وإزالة الظلال
            targets = uids or [p["uid"] for p in WS.pages]
            WS_TASK = {"label": "تنظيف الصور", "done": 0, "total": len(targets)}
            try:
                r = WS.clean_photo(targets, "color" if body.get("mode") == "color" else "document",
                                   body.get("crop", True) is not False, progress=_ws_progress("تنظيف الصور"))
            finally:
                WS_TASK = None
            return {"result": r, **st(), "objects": WS.objects}
        if action == "print_box":                   # الهوامش البيضاء لصفحة (للمعاينة)
            import print_layout
            return {"box": print_layout.image_box(WS.render(body["uid"], 700, "png"))}
        if action == "print":
            import pymupdf as fitz
            import print_layout
            ids = uids or [p["uid"] for p in WS.pages]
            order = [p["uid"] for p in WS.pages if p["uid"] in set(ids)]
            boxes = body.get("boxes") or {}
            tmp = print_dir() / f"src-{uuid.uuid4().hex[:8]}.pdf"
            WS.write(tmp, order)
            try:
                # من الذاكرة: المستند الناتج يبقى ماسكاً ملف المصدر ما دام مفتوحاً، وويندوز يرفض حذف ملف ممسوك
                with viewer.LOCK, fitz.open("pdf", tmp.read_bytes()) as src:
                    picked = {}
                    for n, u in enumerate(order):
                        b = boxes.get(u)
                        if b == "auto" or (not b and body.get("trim")):
                            b = print_layout.content_box(src[n])
                        if isinstance(b, list) and len(b) == 4 and b[2] - b[0] > 0.02 and b[3] - b[1] > 0.02:
                            picked[n] = [min(1, max(0, float(v))) for v in b]
                    paper = body.get("paper", "A4")
                    doc = print_layout.fit_document(src, paper, body.get("orient", "auto"), body.get("fit", "fit"),
                                                    body.get("margin", 5), picked)
            finally:
                viewer.remove_quietly(tmp)
            if body.get("save"):
                target = body.get("path") or dialog("save", "MHMD - حفظ بحجم " + paper, ws_folder(), f"{stem} - {paper}.pdf")
                if not target:
                    return {"cancelled": True}
                with viewer.LOCK:
                    doc.save(str(target), garbage=3, deflate=True)
                return {"saved": str(target), "count": doc.page_count}
            return new_print_job(doc)
        if action == "annotate":
            result = WS.annotate(body["uid"], body.get("op") or {})
            return {"result": result, **st()}
        if action == "text_line":
            return WS.text_line(body["uid"], body.get("point"), body.get("rect"))
        if action == "guides":
            return {"lines": WS.guide_lines(body["uid"])}
        if action == "text_at":
            return WS.text_at(body["uid"], body["rect"])
        if action == "stamp":
            r = WS.stamp(body.get("op") or {}, uids)
            return {"result": r, **st()}
        if action == "redact_text":
            r = WS.redact_text(body.get("q"), uids)
            return {"result": r, **st()}
        if action == "blank":
            uid = WS.insert_blank(body.get("after"))
            return {"uid": uid, **st()}
        if action == "forms":
            return {"fields": WS.forms()}
        if action == "fill_forms":
            r = WS.fill_forms(body.get("values") or [])
            return {"result": r, **st()}
        if action == "info":
            return WS.info()
        if action == "meta":
            WS.meta = {k: str(body.get(k) or "") for k in ("title", "author", "subject", "keywords")}
            WS.dirty = True
            return st()
        if action == "images":
            base = body.get("folder") or dialog("folder", "MHMD - مجلد الصور", ws_folder())
            if not base:
                return {"cancelled": True}
            folder = unique(Path(base) / f"{stem} - صور")
            WS_TASK = {"label": "تصدير الصور", "done": 0, "total": len(WS.pages)}
            try:
                r = WS.export_images(folder, uids, body.get("dpi", 200), body.get("fmt", "png"),
                                     progress=_ws_progress("تصدير الصور"))
            finally:
                WS_TASK = None
            if body.get("reveal", True):
                try:
                    open_path(folder)
                except Exception:
                    pass
            return r
        if action == "save":
            if uids:
                count = len([p for p in WS.pages if p["uid"] in set(uids)])
                suggested = f"{stem} - {count} صفحات.pdf" if count > 1 else f"{stem} - صفحة.pdf"
            elif body.get("searchable"):
                suggested = f"{stem} - قابل للبحث.pdf"
            else:
                suggested = f"{stem} - معدل.pdf" if WS.dirty else f"{stem} - نسخة.pdf"
            target = body.get("path") or dialog("save", "MHMD - حفظ", ws_folder(), suggested)
            if not target:
                return {"cancelled": True}
            before = sum(Path(x["local"]).stat().st_size for x in WS.sources.values())
            if body.get("searchable"):
                WS_TASK = {"label": "كتابة طبقة النص القابل للبحث", "done": 0, "total": len(WS.pages)}
            try:
                comp = body.get("compress")
                comp = comp if comp in ("light", "medium", "strong", "max") else ("medium" if comp else False)
                path, count = WS.write(target, uids, compress=comp,
                                       password=body.get("password") or None, flatten=bool(body.get("flatten")),
                                       searchable=bool(body.get("searchable")),
                                       progress=_ws_progress("كتابة طبقة النص القابل للبحث") if body.get("searchable") else None)
            finally:
                WS_TASK = None
            if body.get("compress"):
                return {"saved": path, "count": count, "before": before, "after": Path(path).stat().st_size, **st()}
            if not uids and not body.get("searchable"):
                WS.dirty = False
                WS.name = Path(path).name
            return {"saved": path, "count": count, **st()}
        if action == "split":
            base = body.get("folder") or dialog("folder", "MHMD - مجلد الملفات المفصولة", ws_folder())
            if not base:
                return {"cancelled": True}
            folder = unique(Path(base) / f"{stem} - مفصول")
            WS_TASK = {"label": "فصل الملف", "done": 0, "total": len(WS.pages)}
            try:
                files = WS.split(folder, body.get("mode", "each"), body.get("size", 1), body.get("ranges", ""),
                                 progress=_ws_progress("فصل الملف"))
            finally:
                WS_TASK = None
            if body.get("reveal", True):
                try:
                    open_path(folder)
                except Exception:
                    pass
            return {"folder": str(folder), "count": len(files)}
        raise ValueError("طلب غير معروف")

    def send_bytes(self, data, mime, cache="no-store"):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        with slow_watch("GET " + self.path.split("?")[0]):
            self._get()

    def do_POST(self):
        with slow_watch("POST " + self.path.split("?")[0]):
            self._post()

    def _get(self):
        global LAST_PING
        url = urlparse(self.path)
        use_doc(self.headers.get("X-MHMD-Doc") or parse_qs(url.query).get("doc", [""])[0])
        if url.path.startswith(("/ui2/", "/ui3/")):  # ملفات الواجهة (بلا بيانات: لا تحتاج رمز)
            host = (self.headers.get("Host") or "").split(":")[0]
            folder, _, name = url.path[1:].partition("/")
            f = (HERE / folder / name).resolve()
            if host not in ("127.0.0.1", "localhost") or not str(f).startswith(str((HERE / folder).resolve())) or not f.is_file():
                self.send_error(404)
                return
            mime = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png",
                    ".woff2": "font/woff2"}.get(f.suffix, "application/octet-stream")
            return self.send_bytes(f.read_bytes(), mime + ("; charset=utf-8" if f.suffix in (".js", ".css") else ""),
                                   "no-cache")
        if url.path in ("/", "/classic", "/new", "/studio"):
            if parse_qs(url.query).get("t", [""])[0] != TOKEN:
                self.send_error(403)
                return
            ui = {"/new": "modern", "/studio": "studio"}.get(url.path) or current_ui()   # /classic: أُزيلت ← المكتب
            page = HERE / "ui2/index.html"
            html = page.read_text(encoding="utf-8")
            if ui == "studio":                       # الواجهة الثالثة: نفس منطق الحديثة بتصميم وتخطيط جديد
                html = html.replace('<body data-theme="paper">', '<body data-theme="paper" data-ui="studio">', 1)
                html = html.replace("</head>", '<link rel="stylesheet" href="/ui3/studio.css?v=__VERSION__">\n</head>', 1)
                html = html.replace('<script src="/ui2/main.js', '<script src="/ui3/rail.js?v=__VERSION__"></script>\n<script src="/ui2/main.js', 1)
            html = html.replace("__TOKEN__", TOKEN).replace("__VERSION__", engine.VERSION)
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if url.path in ("/favicon.ico", "/icon.png"):
            f = HERE / ("MHMD.ico" if url.path.endswith(".ico") else "ui2/icon.png")
            if f.exists():
                return self.send_bytes(f.read_bytes(), "image/x-icon" if f.suffix == ".ico" else "image/png", "max-age=86400")
            self.send_response(204)
            self.end_headers()
            return
        if url.path == "/api/ws/fontfile":
            # ملف الخط نفسه للواجهة: النص المضاف يظهر على الشاشة بنفس شكله في الملف المحفوظ
            query = parse_qs(url.query)
            host = (self.headers.get("Host") or "").split(":")[0]
            if host not in ("127.0.0.1", "localhost") or query.get("t", [""])[0] != TOKEN:
                self.send_error(403)
                return
            name, bold = query.get("name", [""])[0], query.get("bold", ["0"])[0] == "1"
            f = next((x for x in viewer.available_fonts() if x["name"] == name), None)
            path = f and (f["bold"] if bold and f["bold"] else f["regular"])
            if not path or not Path(path).is_file():
                self.send_error(404)
                return
            mime = "font/otf" if str(path).lower().endswith(".otf") else "font/ttf"
            return self.send_bytes(Path(path).read_bytes(), mime, "private, max-age=86400")
        if url.path == "/api/ws/img":
            host = (self.headers.get("Host") or "").split(":")[0]
            query = parse_qs(url.query)
            if host not in ("127.0.0.1", "localhost") or query.get("t", [""])[0] != TOKEN:
                self.send_error(403)
                return
            fmt = "png" if query.get("f", ["jpg"])[0] == "png" else "jpg"
            try:
                data = WS.render(query.get("uid", [""])[0], query.get("w", ["800"])[0], fmt)
            except Exception:
                self.send_error(404)
                return
            return self.send_bytes(data, "image/png" if fmt == "png" else "image/jpeg", "private, max-age=600")
        if url.path == "/api/ws/page.pdf":            # سحب صفحة من البرنامج لسطح المكتب أو مجلد
            host = (self.headers.get("Host") or "").split(":")[0]
            query = parse_qs(url.query)
            if host not in ("127.0.0.1", "localhost") or query.get("t", [""])[0] != TOKEN:
                self.send_error(403)
                return
            try:
                want = [u for u in query.get("uids", [""])[0].split(",") if u]
                path, _ = WS.write(engine.work_dir() / "out" / uuid.uuid4().hex[:8] / "page.pdf", want)
                return self.send_bytes(Path(path).read_bytes(), "application/pdf", "no-store")
            except Exception:
                self.send_error(404)
                return
        if url.path == "/api/print/page":
            host = (self.headers.get("Host") or "").split(":")[0]
            query = parse_qs(url.query)
            if host not in ("127.0.0.1", "localhost") or query.get("t", [""])[0] != TOKEN:
                self.send_error(403)
                return
            try:
                data = print_page_image(query.get("job", [""])[0], int(query.get("i", ["0"])[0]))
            except Exception:
                self.send_error(404)
                return
            return self.send_bytes(data, "image/jpeg", "private, max-age=600")
        if url.path == "/api/recent/thumb":
            host = (self.headers.get("Host") or "").split(":")[0]
            query = parse_qs(url.query)
            path = query.get("path", [""])[0]
            known = {x["path"] for x in recent_list()}
            if host not in ("127.0.0.1", "localhost") or query.get("t", [""])[0] != TOKEN or path not in known:
                self.send_error(403)
                return
            try:
                return self.send_bytes(recent_thumb(path), "image/jpeg", "private, max-age=3600")
            except Exception:
                self.send_error(404)
                return
        if not self.allowed():
            self.send_error(403)
            return
        if url.path == "/api/ws":
            with WS_LOCK:
                return self.send_json({**st(), "objects": WS.objects})

        if url.path == "/api/state":
            LAST_PING = time.time()
            with LOCK:
                jobs = [public(JOBS[i]) for i in ORDER]
            self.send_json({"version": engine.VERSION, "tesseract": bool(engine.find_tesseract()),
                            "jobs": jobs, "documents": str(documents_dir()), "inbox": len(INBOX),
                            "desktop": DESKTOP, "waraqa": waraqa_reader.available(), "ws_task": WS_TASK, "watching": WATCH["dir"]})
            return
        if url.path == "/api/glossary":
            import lexicon
            return self.send_json({"text": lexicon.read_user_glossary(), "count": len(lexicon.glossary()),
                                   "path": str(lexicon.user_glossary_path())})
        if url.path == "/api/recent":
            return self.send_json({"items": recent_list()})
        if url.path == "/api/settings":
            return self.send_json(settings())
        self.send_error(404)

    def _post(self):
        if not self.allowed():
            self.send_error(403)
            return
        url = urlparse(self.path)
        use_doc(self.headers.get("X-MHMD-Doc") or parse_qs(url.query).get("doc", [""])[0])
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        length = int(self.headers.get("Content-Length") or 0)
        try:
            if url.path == "/api/upload":
                target = save_upload(self, q.get("name", "file.pdf"), length)
                out = documents_dir() / target.stem
                job = add_job(target, q.get("pages", ""), q.get("ocr") == "1", out, False)
                return self.send_json(public(job))
            if url.path == "/api/ws/upload":
                target = save_upload(self, q.get("name", "file.pdf"), length)
                with WS_LOCK:
                    mode = q.get("mode", "open")
                    r = open_files([target], mode, at=page_index(q.get("before")) if mode == "append" else None)
                    if r.get("errors"):
                        return self.send_json({"error": r["errors"][0]}, 400)
                    return self.send_json(r)
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}") if length else {}
            if url.path == "/api/ws/read_area" or url.path == "/api/ws/text_layer":
                # قراءة OCR (ثواني): بدون قفل البرنامج، وإلا كل ضغطة تنتظرها. PyMuPDF محمي بقفله داخل viewer
                with WS_LOCK:
                    w = DOCS[use_doc(getattr(_CUR, "doc", None))]
                if url.path.endswith("read_area"):
                    return self.send_json(w.read_area(body.get("uid"), body.get("rows")))
                if body.get("quick"):
                    return self.send_json(w.quick_layer(body.get("uid")))
                return self.send_json(w.text_layer(body.get("uid"), bool(body.get("ocr"))))
            if url.path.startswith("/api/ws/"):
                with WS_LOCK:
                    return self.send_json(self.workspace(url.path[8:], body))
            if url.path == "/api/pick":
                paths = [p for p in pick_files() if p.lower().endswith(".pdf") and Path(p).is_file()]
                jobs = [public(add_job(p, body.get("pages", ""), body.get("ocr"), None, True)) for p in paths]
                return self.send_json({"jobs": jobs})
            if url.path == "/api/pick_folder":           # تحويل كل ملفات PDF في مجلد (الناتج بجانب كل ملف)
                folder = body.get("folder") or dialog("folder", "MHMD - مجلد الملفات المراد تحويلها")
                if not folder or not Path(folder).is_dir():
                    return self.send_json({"cancelled": True})
                pattern = "**/*.pdf" if body.get("recursive") else "*.pdf"
                files = sorted(p for p in Path(folder).glob(pattern)
                               if p.is_file() and not any(part.endswith("_MHMD") for part in p.parts))
                if not files:
                    return self.send_json({"error": "ما في ملفات PDF في هذا المجلد"}, 400)
                jobs = [public(add_job(p, "", body.get("ocr"), None, True)) for p in files[:500]]
                return self.send_json({"jobs": jobs, "folder": str(folder), "count": len(jobs)})
            if url.path == "/api/pick_watch":            # اختيار المجلد المراقب
                folder = dialog("folder", "MHMD - المجلد المراقب")
                if not folder:
                    return self.send_json({"cancelled": True})
                return self.send_json(save_settings({"watchDir": str(folder), "watchOn": True}))
            if url.path == "/api/cancel":
                job = JOBS.get(body.get("id"))
                if job and job["status"] in ("queued", "running"):
                    job["cancel"] = True
                return self.send_json({"ok": True})
            if url.path == "/api/clear":
                with LOCK:
                    for i in [i for i in ORDER if JOBS[i]["status"] in ("done", "failed", "cancelled")]:
                        ORDER.remove(i)
                        JOBS.pop(i, None)
                return self.send_json({"ok": True})
            if url.path == "/api/open":
                job = JOBS.get(body.get("id"))
                what = body.get("what")
                if not job or not job.get("summary") or what not in ("docx", "review_model", "flow_docx", "xlsx", "out_dir"):
                    return self.send_json({"error": "غير متاح"}, 400)
                target = job["summary"].get(what)
                if not target or not Path(target).exists():
                    return self.send_json({"error": "الملف غير موجود"}, 404)
                if what == "review_model":
                    cmd = ([sys.executable, "--review"] if getattr(sys, "frozen", False)
                           else [sys.executable, str(HERE / "review_workspace.py")])
                    subprocess.Popen(cmd + [str(target)])
                else:
                    open_path(target)
                return self.send_json({"ok": True})
            if url.path == "/api/settings":
                return self.send_json(save_settings(body))
            if url.path == "/api/glossary":
                import lexicon
                if "add" in body:
                    n = lexicon.add_glossary_term(body.get("add"))
                    return self.send_json({"ok": True, "count": n, "text": lexicon.read_user_glossary()})
                n = lexicon.write_user_glossary(body.get("text", ""))
                return self.send_json({"ok": True, "count": n})
            if url.path == "/api/review/load":
                import review_api
                path = body.get("path")
                if not path and body.get("id"):
                    job = JOBS.get(body.get("id"))
                    path = job and (job.get("summary") or {}).get("review_model")
                if not path:
                    path = dialog("docjson", "MHMD - اختر ملف المراجعة (.doc.json)")
                    if not path:
                        return self.send_json({"cancelled": True})
                return self.send_json(review_api.load(path))
            if url.path == "/api/review/crop":
                import review_api
                return self.send_json(review_api.crop(body.get("rid"), int(body.get("idx", 0))))
            if url.path == "/api/review/save":
                import review_api
                return self.send_json(review_api.save(body.get("rid"), body.get("edits") or {}))
            if url.path == "/api/recent/remove":
                with RECENT_LOCK:
                    f = user_dir() / "recent.json"
                    write_json(f, [x for x in read_json(f, []) if x.get("path") != body.get("path")])
                return self.send_json({"ok": True})
            if url.path == "/api/external":            # نسخة ثانية من البرنامج ترسل ملفاتها لهذه النافذة
                return self.send_json({"count": external_open(body.get("paths") or [], body.get("page"))})
            if url.path == "/api/default-app":
                import winreg_assoc
                return self.send_json(winreg_assoc.register(open_settings=True))
            if url.path == "/api/reveal":
                target = body.get("path")
                if target and Path(target).exists() and target in {x["path"] for x in recent_list()}:
                    open_path(Path(target).parent)
                return self.send_json({"ok": True})
            if url.path == "/api/install-tesseract":
                ok, log = install_tesseract()
                return self.send_json({"ok": ok, "log": log})
            if url.path == "/api/quit":
                self.send_json({"ok": True})
                threading.Thread(target=lambda: (time.sleep(0.3), os._exit(0)), daemon=True).start()
                return
        except Exception as error:
            return self.send_json({"error": friendly(error)}, 500)
        self.send_error(404)


def unique(path):
    path = Path(path)
    n, out = 2, path
    while out.exists():
        out = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return out


def watchdog():
    """يغلق الخادم بعد إغلاق نافذة الواجهة (لا يبقى شيء يعمل في الخلفية)."""
    while True:
        time.sleep(10)
        busy = any(j["status"] in ("queued", "running") for j in list(JOBS.values())) or any(d.indexing for d in DOCS.values())
        if not busy and time.time() - LAST_PING > 90:
            os._exit(0)


def open_window(url):
    """نافذة مستقلة عبر Edge إن وُجد، وإلا المتصفح الافتراضي."""
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""),
                     os.environ.get("LOCALAPPDATA", "")):
            exe = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if base and exe.exists():
                try:
                    subprocess.Popen([str(exe), f"--app={url}", "--window-size=1020,820"])
                    return
                except Exception:
                    break
    webbrowser.open(url)


def warm_up():
    """المكتبات الثقيلة تتحمل مع التشغيل، مو مع أول ملف (كانت تأخر أول صفحة وتحديدها)."""
    for name in ("numpy", "cv2", "pymupdf", "pypdfium2", "scan_page", "native_extract", "glyph_fix"):
        try:
            __import__(name)
        except Exception:
            pass
    try:                                             # نماذج القراءة: فأول نسخ من سكانر ما ينتظر تحميلها
        if engine.find_tesseract():
            engine.prepare_tessdata()
            import scan_layer
            scan_layer.warm()
    except Exception:
        pass


def start_server(port=0, keep=False):
    """يشغّل الخادم في الخلفية ويعيد عنوان الواجهة."""
    engine.find_tesseract()
    threading.Thread(target=engine.cleanup_work_dir, daemon=True).start()
    threading.Thread(target=font_detect.ps_index, daemon=True).start()      # فهرس الخطوط قبل أول ملف
    waraqa_reader.ENABLED = bool(settings().get("waraqaOn"))
    threading.Thread(target=warm_up, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    url = f"http://127.0.0.1:{server.server_address[1]}/?t={TOKEN}"
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=watcher, daemon=True).start()
    if not keep:
        threading.Thread(target=watchdog, daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, url


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--keep", action="store_true", help="لا تغلق تلقائياً")
    ap.add_argument("files", nargs="*")
    args = ap.parse_args()
    server, url = start_server(args.port, args.keep)
    external_open(args.files)
    if args.no_open:
        print(url, flush=True)
    else:
        open_window(url)
    while True:
        time.sleep(3600)


def fatal(error):
    """الواجهة تعمل بلا نافذة أوامر، فأي عطل عند التشغيل يظهر في رسالة ويُسجَّل."""
    detail = traceback.format_exc()
    try:
        with open(engine.work_dir() / "mhmd_errors.log", "a", encoding="utf-8") as f:
            f.write(f"\n==== startup {time.strftime('%Y-%m-%d %H:%M:%S')}\n{detail}")
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, f"تعذر تشغيل MHMD:\n{error}\n\nالتفاصيل في:\n{engine.work_dir()}\\mhmd_errors.log",
                                             "MHMD", 0x10)
        except Exception:
            pass
    else:
        print(detail, file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as error:
        fatal(error)
        sys.exit(1)
