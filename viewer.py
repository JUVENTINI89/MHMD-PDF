# -*- coding: utf-8 -*-
"""MHMD — مساحة العمل: عرض ملفات PDF، البحث فيها، وتحريرها.

الملف الأصلي لا يُمس: يُفتح من نسخة في مجلد العمل، وكل التعديلات (ترتيب الصفحات، التعليقات، النصوص،
التوقيع، الإخفاء...) تبقى في الذاكرة مع إمكانية التراجع، إلى أن تضغط «حفظ» فيُكتب ملف جديد.
"""

import copy
import os
import functools
import re
import shutil
import threading
import time
import unicodedata
import uuid
from pathlib import Path

import engine

LOCK = engine.PDF_LOCK          # PyMuPDF وpdfium لا يعملان من خيطين في وقت واحد
ACTIVE = None                    # المستند اللي قدام المستخدم الحين
FOLD = str.maketrans("أإآٱىةؤئ٠١٢٣٤٥٦٧٨٩", "اااايهوي0123456789")
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp", ".gif")
# الخطوط المتاحة لكتابة النص: الاسم الظاهر ← (ملف عادي، ملف عريض)
FONTS = [("Simplified Arabic", "simpo.ttf", "simpbdo.ttf"), ("Traditional Arabic", "trado.ttf", "tradbdo.ttf"),
         ("Sakkal Majalla", "majalla.ttf", "majallab.ttf"), ("Arial", "arial.ttf", "arialbd.ttf"),
         ("Tahoma", "tahoma.ttf", "tahomabd.ttf"), ("Times New Roman", "times.ttf", "timesbd.ttf"),
         ("Sultan", "sultan normal.ttf", "sultan bold sultan bold.ttf"), ("Andalus", "andlso.ttf", None),
         ("Arabic Typesetting", "arabtype.ttf", None), ("PT Bold Heading", "ptbldhad.ttf", None),
         ("Dubai", "dubai-regular.ttf", "dubai-bold.ttf"), ("Calibri", "calibri.ttf", "calibrib.ttf"),
         ("Segoe UI", "segoeui.ttf", "segoeuib.ttf")]


def font_for(pdf_name):
    """اسم خط داخل PDF («ABCDEF+SakkalMajalla-Bold») → (اسم خط من خطوط الجهاز، عريض؟) أو (None, عريض؟)."""
    raw = re.sub(r"^[A-Z]{6}\+", "", str(pdf_name or ""))
    key = re.sub(r"[^a-z]", "", raw.lower())
    bold = bool(re.search(r"bold|bd|black|heavy", key))
    key = re.sub(r"(bold|regular|normal|italic|psmt|mt|ps|bd)", "", key)
    for f in available_fonts():
        k = re.sub(r"[^a-z]", "", f["name"].lower())
        if k and (k == key or (len(key) >= 5 and (key.startswith(k) or k.startswith(key)))):
            return f["name"], bold
    return None, bold


class _Cache:
    """ذاكرة مؤقتة لصور الصفحات (الأقدم يُحذف أولاً عند تجاوز الحد)."""

    def __init__(self, limit=160 * 1024 * 1024):
        from collections import OrderedDict
        self.items, self.size, self.limit, self.lock = OrderedDict(), 0, limit, threading.Lock()

    def get(self, key):
        with self.lock:
            data = self.items.get(key)
            if data is not None:
                self.items.move_to_end(key)
            return data

    def put(self, key, data):
        with self.lock:
            if key in self.items:
                return
            self.items[key] = data
            self.size += len(data)
            while self.size > self.limit and self.items:
                _, old = self.items.popitem(last=False)
                self.size -= len(old)


RENDER_CACHE = _Cache()


def encode_image(size, samples, n, fmt="jpg"):
    """بكسلات → JPEG (سريع وواضح للنص: بلا تقليل ألوان 4:4:4) أو PNG."""
    import io
    from PIL import Image
    im = Image.frombuffer("RGB" if n == 3 else "L", size, samples, "raw", "RGB" if n == 3 else "L", 0, 1)
    out = io.BytesIO()
    if fmt == "png":
        im.save(out, format="PNG", compress_level=1)
    else:
        im.save(out, format="JPEG", quality=88, subsampling=0, optimize=False)
    return out.getvalue()


class NeedPassword(Exception):
    def __init__(self, path):
        super().__init__(f"الملف محمي بكلمة مرور: {Path(path).name}")
        self.path = str(path)


def rgb(color, default=(1, 0, 0)):
    """«#ff8800» → (1, 0.53, 0)"""
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(color or ""))
    if not m:
        return default
    v = m.group(1)
    return tuple(int(v[i:i + 2], 16) / 255 for i in (0, 2, 4))


def html_escape(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("\n", "<br>"))


@functools.lru_cache(maxsize=1)
def available_fonts():
    import font_detect
    files = font_detect.font_files()
    out = []
    for name, regular, bold in FONTS:
        r = files.get(regular)
        if r:
            out.append({"name": name, "regular": str(r), "bold": str(files[bold]) if bold and bold in files else None})
    return out


def norm_map(text):
    """مثل norm لكن يعيد أيضاً موضع كل حرف مطبّع في النص الأصلي (لعرض المقتطف بحروفه الأصلية)."""
    out, where, space = [], [], False
    for i, ch in enumerate(text or ""):
        for c in unicodedata.normalize("NFKC", ch):
            if re.match(r"[\u064B-\u065F\u0670\u0640\u200c-\u200f]", c):
                continue
            if c.isspace():
                if out and not space:
                    out.append(" ")
                    where.append(i)
                space = True
                continue
            space = False
            out.append(c.translate(FOLD).lower())
            where.append(i)
    return "".join(out), where


def norm(text):
    """تطبيع للبحث: بلا تشكيل ولا تطويل، وتوحيد الألف والياء والتاء المربوطة والأرقام."""
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"[ً-ٰٟـ‌-‏]", "", text)
    text = text.translate(FOLD)
    return re.sub(r"\s+", " ", text).strip().lower()



def word_span_rect(line, s0, s1):
    """مستطيل التظليل من مواضع الكلمات الحقيقية (الكلمات اللي يلمسها التطابق كاملة). None إذا ما فيه مواضع."""
    wb, text = line.get("wb"), line["text"]
    words = text.split(" ")
    if not wb or len(wb) != len(words):
        return None
    pos, hit = 0, []
    for k, w in enumerate(words):
        a, b = pos, pos + len(w)
        if b > s0 and a < s1:
            if not wb[k]:
                return None
            hit.append(wb[k])
        pos = b + 1
    if not hit:
        return None
    r = line["rect"]
    return [min(h[0] for h in hit), r[1], max(h[1] for h in hit), r[3]]


def _edit_distance(a, b, limit):
    """مسافة التحرير (حروف مضافة/ناقصة/مختلفة) مع توقف مبكر إذا تجاوزت الحد."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        best = cur[0]
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            best = min(best, cur[j])
        if best > limit:
            return limit + 1
        prev = cur
    return prev[-1]


# مستويات الضغط: الدقة (نقطة/إنش) وجودة JPEG للصور، وتقليص الخطوط
COMPRESS_LEVELS = {
    "light": {"dpi": 0, "quality": 0, "subset": False},        # بدون لمس الصور: تنظيف وضغط بلا فقدان
    "medium": {"dpi": 150, "quality": 72, "subset": False},    # الافتراضي: يبقى واضح للطباعة
    "strong": {"dpi": 110, "quality": 55, "subset": True},     # للبريد: يُقرأ على الشاشة بوضوح
    "max": {"dpi": 96, "quality": 38, "subset": True},         # أصغر حجم: للإرسال فقط، الطباعة تطلع أضعف
}


def keep_navigation(out, pages, sources):
    """الإشارات المرجعية (الفهرس الجانبي) وتسميات الصفحات (i، ii، أ…) تنتقل للملف المحفوظ؛ insert_pdf ينسخ الصفحات بس.
    - الإشارة لصفحة باقية تنتقل لمكانها الجديد. اللي صفحتها انحذفت تنشال، وأبناؤها يطلعون مستوى بدل ما
      يلتصقون تحت عنوان مو لهم.
    - التسميات: الملف كامل بترتيبه ← نفس قواعد التسمية. صفحات مختارة أو مرتبة ← كل صفحة تاخذ تسميتها كنص ثابت."""
    where = {(p["sid"], p["index"]): n + 1 for n, p in enumerate(pages)}
    seen = []
    for p in pages:
        if p["sid"] not in seen:
            seen.append(p["sid"])
    toc = []
    for sid in seen:
        try:
            src_toc = sources[sid]["doc"].get_toc(simple=True)
        except Exception:
            continue
        kept_at = {}                                    # المستوى ← المستوى الجديد للإشارة الباقية الأقرب
        for level, title, page in src_toc:
            for deeper in [k for k in kept_at if k >= level]:
                del kept_at[deeper]
            new = where.get((sid, page - 1))
            if not new:
                continue
            parent = max(kept_at) if kept_at else None
            new_level = kept_at[parent] + 1 if parent is not None else 1
            kept_at[level] = new_level
            toc.append([new_level, title, new])
    if toc:
        try:
            out.set_toc(toc)
        except Exception:
            pass
    try:
        if len(seen) == 1:
            src = sources[seen[0]]["doc"]
            if [p["index"] for p in pages] == list(range(len(src))):
                labels = src.get_page_labels()
                if labels:
                    out.set_page_labels(labels)
                return
        texts = []
        has_labels = False
        for p in pages:
            src = sources[p["sid"]]["doc"]
            has_labels = has_labels or bool(src.get_page_labels())
            texts.append(src[p["index"]].get_label() or str(p["index"] + 1) if src.get_page_labels() else None)
        if has_labels:
            rules = [{"startpage": n, "prefix": t or str(n + 1), "style": "", "firstpagenum": 1}
                     for n, t in enumerate(texts)]
            out.set_page_labels(rules)
    except Exception:
        pass


def compress_images(doc, dpi, quality):
    """يصغّر صور الملف بنفسه بدل rewrite_images في PyMuPDF: هذيك تخرّب صور السكانر الرمادية بلون ICC
    (خطوط مشوّهة وصفحة ما تنقرى). هنا: الصورة تنفك بلونها الصحيح، تتصغّر للدقة المطلوبة حسب حجمها
    الفعلي على الصفحة، وتنحفظ JPEG بالجودة المطلوبة. الصور الشفافة وأبيض وأسود (1 بت) تبقى كما هي،
    وأي صورة يكبر حجمها بعد الضغط ترجع لأصلها."""
    import io
    import pymupdf as fitz
    from PIL import Image
    seen = set()
    for page in doc:
        for img in page.get_images(full=True):
            xref, smask, w, h, bpc = img[0], img[1], img[2], img[3], img[4]
            if xref in seen:
                continue
            seen.add(xref)
            if smask or bpc == 1 or w < 64 or h < 64:
                continue
            try:
                rects = page.get_image_rects(xref)
                if not rects:
                    continue
                shown_w = max(r.width for r in rects) / 72
                shown_h = max(r.height for r in rects) / 72
                if shown_w <= 0 or shown_h <= 0:
                    continue
                current = max(w / shown_w, h / shown_h)
                scale = min(1.0, dpi / current)
                pix = fitz.Pixmap(doc, xref)
                if pix.alpha:
                    pix = fitz.Pixmap(pix, 0)
                if pix.n not in (1, 3):
                    pix = fitz.Pixmap(fitz.csRGB, pix)
                mode = "L" if pix.n == 1 else "RGB"
                im = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
                if scale < 0.98:
                    im = im.resize((max(1, round(pix.width * scale)), max(1, round(pix.height * scale))), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=quality, optimize=True)
                data = buf.getvalue()
                old = len(doc.xref_stream_raw(xref) or b"")
                if old and len(data) >= old:
                    continue
                page.replace_image(xref, stream=data)
            except Exception:
                continue                                   # صورة ما نقدر نفكها: تبقى كما هي


def retry_locked(action, tries=20, wait=0.15):
    """ويندوز يمسك الملف لحظات بعد كتابته (مكافح الفيروسات، OneDrive، فهرسة البحث): نعيد المحاولة
    بدل ما نعطي خطأ «الملف مفتوح» على أول محاولة."""
    import time
    for n in range(tries):
        try:
            return action()
        except PermissionError:
            if n == tries - 1:
                raise
            time.sleep(wait * (1 + n / 4))


def remove_quietly(path):
    """حذف ملف مؤقت: لو بقي ممسوكاً نتركه (ينحذف مع تنظيف مجلد العمل) بدل ما نوقف العملية."""
    try:
        retry_locked(lambda: Path(path).unlink(missing_ok=True), tries=8)
    except OSError:
        pass

class Workspace:
    def __init__(self):
        self.objects = {}
        self.sources = {}       # sid → {path, name, local, doc, pdfium, text:{index: [..]}, scanned:set}
        self.pages = []         # [{uid, sid, index, rot}]
        self.undo, self.redo = [], []
        self.dirty = False
        self.name = ""
        self.indexing = None    # {"done", "total", "cancel"}
        self.meta = {}          # العنوان والمؤلف... تُكتب عند الحفظ

    # ------------------------------------------------------------ files
    def _load(self, path, password=None):
        import pymupdf as fitz
        path = Path(path)
        sid = uuid.uuid4().hex[:8]
        folder = engine.work_dir() / "open" / sid
        folder.mkdir(parents=True, exist_ok=True)
        local = folder / "source.pdf"
        with LOCK:
            if path.suffix.lower() in IMAGE_TYPES:          # صورة → صفحة PDF بمقاس الصورة
                try:
                    with fitz.open(path) as img:
                        local.write_bytes(img.convert_to_pdf())
                except Exception:
                    raise ValueError(f"تعذر فتح الصورة: {path.name}")
            else:
                shutil.copyfile(path, local)
            try:
                doc = fitz.open(local)
            except Exception:
                raise ValueError(f"الملف تالف أو ليس PDF صالحاً: {path.name}")
            if doc.needs_pass:
                if not password or not doc.authenticate(password):
                    doc.close()
                    raise NeedPassword(path)
                # نسخة مفكوكة في مجلد العمل: باقي البرنامج (البحث والتحويل) يقرؤها بلا كلمة مرور
                data = doc.tobytes(encryption=fitz.PDF_ENCRYPT_NONE)
                doc.close()
                local.write_bytes(data)
                doc = fitz.open(local)
            self.sources[sid] = {"path": str(path), "name": path.name, "local": str(local), "doc": doc,
                                 "pdfium": None, "text": {}, "count": doc.page_count, "ver": {},
                                 "protected": bool(password)}
            return sid, doc.page_count

    def close_all(self):
        with LOCK:
            for s in self.sources.values():
                try:
                    if s["pdfium"] is not None:
                        s["pdfium"].close()
                    s["doc"].close()
                except Exception:
                    pass
        for sid in list(self.sources):          # مجلدات هذا المستند فقط (قد تكون ملفات أخرى مفتوحة في تبويبات)
            shutil.rmtree(engine.work_dir() / "open" / sid, ignore_errors=True)
        self.__init__()

    def auto_index(self):
        """صفحات السكانر تُقرأ في الخلفية فور فتح الملف، فيشملها البحث بلا انتظار."""
        import turn
        turn.wait_quiet()                              # كم ملف مع بعض: يفتحون كلهم أول، وبعدها القراءة
        try:
            if engine.find_tesseract() and any(True for _ in self.unread_scans()):
                self.index_scans()
        except Exception:
            pass

    def open(self, paths, password=None):
        """يفتح ملفاً أو أكثر كمستند جديد (أكثر من ملف = مدموجة بالترتيب)."""
        if self.indexing:
            self.indexing["cancel"] = True
        self.close_all()
        errors = self.append(paths, record=False, password=password)
        self.dirty = len(self.sources) > 1
        first = next(iter(self.sources.values()), None)
        self.name = first["name"] if first else ""
        return errors

    def append(self, paths, record=True, at=None, password=None):
        """يضيف صفحات ملفات أخرى (دمج) في آخر المستند أو قبل موضع معيّن.
        ملف محمي بلا كلمة مرور صحيحة يرفع NeedPassword (بعد إضافة ما قبله)."""
        import turn
        turn.used()
        errors, new = [], []
        locked = None
        for i, p in enumerate(paths):
            try:
                sid, count = self._load(p, password)
                new += [{"uid": uuid.uuid4().hex[:10], "sid": sid, "index": i, "rot": 0} for i in range(count)]
            except NeedPassword as error:
                error.remaining = list(paths[i + 1:])     # يُكمل فتحها بعد إدخال كلمة المرور
                locked = error
                break
            except Exception as error:
                errors.append(str(error))
        if new:
            if record:
                self._remember()
            pos = len(self.pages) if at is None else max(0, min(at, len(self.pages)))
            self.pages[pos:pos] = new
            if record:
                self.dirty = True
            if not self.name:
                self.name = self.sources[new[0]["sid"]]["name"]
        if new:
            threading.Thread(target=self.auto_index, daemon=True).start()
        if locked:
            raise locked
        return errors

    # ------------------------------------------------------------ state
    def _remember(self, sids=()):
        """يحفظ نقطة تراجع: ترتيب الصفحات، ونسخة من محتوى الملفات التي ستتغير."""
        self.undo.append(self._snapshot(sids))
        del self.undo[:-40]
        self.redo.clear()

    def _snapshot(self, sids):
        import pymupdf as fitz
        docs = {}
        with LOCK:
            for sid in sids:
                docs[sid] = self.sources[sid]["doc"].tobytes(garbage=0, encryption=fitz.PDF_ENCRYPT_NONE)
        return {"pages": copy.deepcopy(self.pages), "docs": docs}

    def _restore(self, snap):
        import pymupdf as fitz
        self.pages = snap["pages"]
        with LOCK:
            for sid, data in snap["docs"].items():
                src = self.sources[sid]
                old = src["doc"]
                src["doc"] = fitz.open("pdf", data)
                old.close()
                self._changed(sid, range(src["doc"].page_count))

    def _changed(self, sid, indexes):
        """محتوى صفحات تغيّر: صورها وبحثها يُعادان."""
        src = self.sources[sid]
        src["edited"] = True
        for i in indexes:
            src["ver"][i] = src["ver"].get(i, 0) + 1
            src["text"].pop(i, None)
            src.get("quick", {}).pop(i, None)
        # لا نغلق نسخة pdfium القديمة: خيط آخر (البحث في الخلفية) قد يكون يقرأ منها الآن.
        # نتركها، وتُحرَّر تلقائياً حين لا يستخدمها أحد.
        src["pdfium"] = None

    def state(self):
        out = []
        with LOCK:
            for n, p in enumerate(self.pages, 1):
                src = self.sources[p["sid"]]
                page = src["doc"][p["index"]]
                r = page.rect
                w, h = (r.height, r.width) if p["rot"] % 180 else (r.width, r.height)
                out.append({"uid": p["uid"], "rot": p["rot"], "w": round(w, 1), "h": round(h, 1), "n": n,
                            "src": src["name"], "src_page": p["index"] + 1, "v": src["ver"].get(p["index"], 0),
                            "photo": Path(src["path"]).suffix.lower() in IMAGE_TYPES})
        idx = self.indexing
        return {"name": self.name, "pages": out, "dirty": self.dirty, "undo": bool(self.undo), "redo": bool(self.redo),
                "undo_n": len(self.undo), "redo_n": len(self.redo),
                "meta": self.meta, "forms": self.has_forms(),
                "sources": len({p["sid"] for p in self.pages}),
                "indexing": {"done": idx["done"], "total": idx["total"]} if idx else None}

    def _find(self, uid):
        for i, p in enumerate(self.pages):
            if p["uid"] == uid:
                return i, p
        raise KeyError("الصفحة غير موجودة")

    # ------------------------------------------------------------ render
    def render(self, uid, width, fmt="jpg"):
        """صورة الصفحة بالعرض المطلوب (بكسل). JPEG عبر Pillow: أسرع 5-10 مرات من PNG وحجمه ربع الحجم.
        الصور تُحفظ في ذاكرة مؤقتة: الرجوع لصفحة شُوهدت فوري."""
        import pymupdf as fitz
        _, p = self._find(uid)
        width = max(60, min(int(width), 3200))
        src = self.sources[p["sid"]]
        key = (p["sid"], p["index"], src["ver"].get(p["index"], 0), p["rot"], width, fmt)
        hit = RENDER_CACHE.get(key)
        if hit is not None:
            return hit
        with LOCK:
            page = src["doc"][p["index"]]
            base = page.rect.height if p["rot"] % 180 else page.rect.width
            zoom = width / max(1.0, base)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom).prerotate(p["rot"]), alpha=False)
            size, samples, n = (pix.width, pix.height), bytes(pix.samples), pix.n
        data = encode_image(size, samples, n, fmt)       # الترميز خارج القفل: صفحات أخرى تُرسم في الأثناء
        RENDER_CACHE.put(key, data)
        return data

    def outline(self):
        """فهرس الملف (Bookmarks) لكل ملف مصدر، مربوطاً بصفحات المستند الحالية."""
        out = []
        with LOCK:
            where = {(p["sid"], p["index"]): p["uid"] for p in self.pages}
            for sid in dict.fromkeys(p["sid"] for p in self.pages):
                try:
                    toc = self.sources[sid]["doc"].get_toc(simple=True)
                except Exception:
                    toc = []
                for level, title, page_no in toc[:2000]:
                    uid = where.get((sid, page_no - 1))
                    if uid:
                        out.append({"level": level, "title": title.strip(), "uid": uid})
        return out

    # ------------------------------------------------------------ edits
    def edit(self, op, uids, angle=90, before=None):
        chosen = [u for u in uids if any(p["uid"] == u for p in self.pages)]
        if not chosen:
            raise ValueError("اختر صفحة أولاً")
        picked = set(chosen)
        if op == "delete":
            if len(picked) >= len(self.pages):
                raise ValueError("لا يمكن حذف كل الصفحات")
            self._remember()
            self.pages = [p for p in self.pages if p["uid"] not in picked]
        elif op == "keep":
            self._remember()
            self.pages = [p for p in self.pages if p["uid"] in picked]
        elif op == "rotate":
            with_objs = [u for u in chosen if self.objects.get(u)]
            sids = {p["sid"] for p in self.pages if p["uid"] in set(with_objs)}
            self._remember(sids)
            self.burn(with_objs)              # العناصر تُثبّت أولاً ثم تدور مع الصفحة
            for p in self.pages:
                if p["uid"] in picked:
                    p["rot"] = (p["rot"] + int(angle)) % 360
        elif op == "move":
            self._remember()
            moving = [p for p in self.pages if p["uid"] in picked]
            rest = [p for p in self.pages if p["uid"] not in picked]
            pos = len(rest) if before in (None, "") else next((i for i, p in enumerate(rest) if p["uid"] == before), len(rest))
            self.pages = rest[:pos] + moving + rest[pos:]
        else:
            raise ValueError("عملية غير معروفة")
        self.dirty = True

    def step(self, back=True):
        src, dst = (self.undo, self.redo) if back else (self.redo, self.undo)
        if src:
            snap = src.pop()
            dst.append(self._snapshot(snap["docs"].keys()))
            self._restore(snap)
            self.dirty = True

    # ------------------------------------------------------------ write
    def scan_layer_lines(self, pages, progress=None):
        """أسطر OCR لكل صفحة سكانر بين pages (تُقرأ الآن إن لم يقرأها البحث بعد): {uid: [{text, rect}]}."""
        import scan_page
        todo = []
        for p in pages:
            src = self.sources[p["sid"]]
            if p["index"] in src.get("scan_pages", ()) or self._page_text(p["sid"], p["index"]) is None:
                todo.append(p)
        if todo and not engine.find_tesseract():
            raise RuntimeError("PDF القابل للبحث يحتاج Tesseract لقراءة صفحات السكانر. ثبّته من شاشة التحويل.")
        if todo:
            engine.prepare_tessdata()
        out = {}
        for n, p in enumerate(todo):
            src = self.sources[p["sid"]]
            if p["index"] not in src.get("scan_pages", ()):
                cache = engine.work_dir() / engine.sha1(src["local"])[:16] / "ocr"
                with LOCK:
                    page = src["doc"][p["index"]]
                lines = scan_page.search_lines(page, cache, LOCK)
                src["text"][p["index"]] = [{"text": l["text"], "norm": norm(l["text"]), "rect": l["rect"]}
                                           for l in lines]
                src.setdefault("scan_pages", set()).add(p["index"])
            out[p["uid"]] = [{"text": l["text"], "rect": l["rect"]} for l in src["text"][p["index"]]]
            if progress:
                progress(n + 1, len(todo))
        return out

    @staticmethod
    def layer_font():
        """خط فيه حروف عربية للطبقة المخفية (لا يظهر؛ يحدد فقط ما يجده البحث والنسخ)."""
        files = {f["name"]: f["regular"] for f in available_fonts()}
        for name in ("Arial", "Tahoma", "Simplified Arabic", "Sakkal Majalla", "Traditional Arabic", "Segoe UI"):
            if files.get(name):
                return files[name]
        raise RuntimeError("لم أجد خطاً عربياً (Arial أو Tahoma) في الجهاز لكتابة طبقة النص.")

    def write(self, target, uids=None, compress=False, password=None, flatten=False, searchable=False, progress=None):
        """يكتب الصفحات (كلها أو المحددة، بترتيبها الحالي) في ملف PDF جديد.
        compress: تصغير الصور وضغط المحتوى. password: حماية بكلمة مرور (AES-256). flatten: دمج التعليقات في الصفحة.
        searchable: نص OCR مخفي فوق صفحات السكانر (البحث والنسخ يعملان في أي قارئ PDF)."""
        import pymupdf as fitz
        pages = self.pages if uids is None else [p for p in self.pages if p["uid"] in set(uids)]
        if not pages:
            raise ValueError("لا توجد صفحات للحفظ")
        layers, layer_font = {}, None
        if searchable:
            layers = self.scan_layer_lines(pages, progress=progress)
            if layers:
                layer_font = self.layer_font()
        target = Path(target)
        if target.suffix.lower() != ".pdf":
            target = target.with_suffix(".pdf")
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.stem + ".mhmd-tmp.pdf")
        with LOCK:
            out = fitz.open()
            try:
                i = 0
                while i < len(pages):               # الصفحات المتتالية من نفس الملف تُنسخ دفعة واحدة
                    j = i
                    while (j + 1 < len(pages) and pages[j + 1]["sid"] == pages[i]["sid"]
                           and pages[j + 1]["index"] == pages[j]["index"] + 1):
                        j += 1
                    out.insert_pdf(self.sources[pages[i]["sid"]]["doc"], from_page=pages[i]["index"],
                                   to_page=pages[j]["index"])
                    i = j + 1
                if layers:
                    import ocr_layer
                    for n, p in enumerate(pages):       # قبل تدوير العرض: الأسطر نسب من الصفحة بتدويرها الأصلي
                        if layers.get(p["uid"]):
                            ocr_layer.add_lines(out[n], layers[p["uid"]], layer_font)
                for n, p in enumerate(pages):
                    if p["rot"]:
                        out[n].set_rotation((out[n].rotation + p["rot"]) % 360)
                    for op in self.objects.get(p["uid"], []):
                        try:
                            self.draw_op(out[n], 0, op)
                        except ValueError:
                            pass
                keep_navigation(out, pages, self.sources)
                if self.meta:
                    meta = dict(out.metadata or {})
                    meta.update({k: v for k, v in self.meta.items() if k in ("title", "author", "subject", "keywords")})
                    out.set_metadata(meta)
                if flatten:
                    out.bake(annots=True, widgets=True)
                if layers:
                    import ocr_layer
                    out.subset_fonts()                 # الخط الكامل ~1MB → الحروف المستخدمة فقط
                    ocr_layer.fix_unicode_maps(out)
                options = {"garbage": 4, "deflate": True}
                level = COMPRESS_LEVELS.get("medium" if compress is True else compress)
                if level:
                    if level["dpi"]:                    # الصور: دقة أقل وجودة JPEG أقل كل ما زاد الضغط
                        compress_images(out, level["dpi"], level["quality"])
                    if level["subset"]:
                        try:
                            out.subset_fonts()         # الخطوط: الحروف المستخدمة فقط
                        except Exception:
                            pass
                    options.update(deflate_images=True, deflate_fonts=True, clean=True, use_objstms=1)
                if password:
                    options.update(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw=password,
                                   permissions=-1)
                out.save(tmp, **options)
            finally:
                out.close()
        try:
            retry_locked(lambda: tmp.replace(target))
        except PermissionError:
            remove_quietly(tmp)
            raise PermissionError(f"الملف «{target.name}» مفتوح في برنامج آخر (قارئ PDF أو المتصفح). أغلقه أو احفظ باسم آخر.")
        return str(target), len(pages)

    def split(self, folder, mode="each", size=1, ranges="", progress=None):
        """يفصل المستند إلى ملفات: كل صفحة، أو كل N صفحات، أو حسب نطاقات «1-3,4-10»."""
        folder = Path(folder)
        stem = Path(self.name or "document").stem
        total = len(self.pages)
        if mode == "ranges":
            spec = str(ranges).translate(str.maketrans("٠١٢٣٤٥٦٧٨٩،", "0123456789,"))
            groups = []
            for part in re.split(r"[,\n;]+", spec):
                part = part.strip()
                if not part:
                    continue
                m = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", part)
                a, b = (int(m.group(1)), int(m.group(2))) if m else (int(part), int(part)) if part.isdigit() else (0, 0)
                if not 1 <= a <= b <= total:
                    raise ValueError(f"نطاق غير صحيح: {part} (عدد الصفحات {total})")
                groups.append((a, b))
            if not groups:
                raise ValueError("اكتب النطاقات مثل 1-3,4-10")
        else:
            size = max(1, int(size or 1)) if mode == "every" else 1
            groups = [(a, min(total, a + size - 1)) for a in range(1, total + 1, size)]
        digits = len(str(total))
        written = []
        for idx, (a, b) in enumerate(groups, 1):
            label = f"{a:0{digits}d}" if a == b else f"{a:0{digits}d}-{b:0{digits}d}"
            path, _ = self.write(folder / f"{stem}_{label}.pdf", [p["uid"] for p in self.pages[a - 1:b]])
            written.append(path)
            if progress:
                progress(idx, len(groups))
        return written

    # ------------------------------------------------------------ search
    def _page_text(self, sid, index):
        """أسطر الصفحة مع مواضعها. None = صفحة سكانر لم تُقرأ بعد."""
        src = self.sources[sid]
        if index in src["text"]:
            return src["text"][index]
        import native_extract
        import pypdfium2 as pdfium
        with LOCK:
            pd = self._pdfium(src)
            try:
                lines, damaged = native_extract.quick_lines(pd[index], segments=True)
            except Exception:
                lines, damaged = None, 0.0
        if lines is None:
            return None
        if damaged <= 0.01:
            # خط طبقة نصه مكسور (حروف ناقصة، «بالإشااااع») في أي صفحة من الملف = الصفحة تُقرأ من الصورة
            with LOCK:
                try:
                    if "broken" not in src:
                        pdoc = self._pdfium(src)
                        src["broken"] = set()
                        for k in range(min(len(pdoc), 40)):
                            src["broken"] |= native_extract.broken_fonts(pdoc[k])
                    if native_extract.page_broken_share(pd[index], src["broken"]) > 0.05:
                        damaged = 1.0
                except Exception:
                    pass
        if damaged > 0.01:              # بعض حروف الصفحة مخزّنة برموز خاطئة: تُقرأ من الصورة عند الطلب
            src.setdefault("damaged", set()).add(index)
        src["text"][index] = [{"text": l["text"], "norm": norm(l["text"]), "rect": l["rect"], "wb": l.get("wb")} for l in lines]
        return src["text"][index]

    def quick_layer(self, uid):
        """أماكن كلمات أي صفحة من شكلها، فوراً: تنعرض لين يجهز نصها (رقمي أو سكانر)."""
        p = next((x for x in self.pages if x["uid"] == uid), None)
        if not p:
            raise ValueError("الصفحة غير موجودة")
        return {"scan": True, "quick": True, "angle": 0, "lines": self._quick_layer(p, self.sources[p["sid"]], p["index"])}

    def text_layer(self, uid, ocr=False):
        """أسطر الصفحة بمواضعها كما تظهر في البرنامج (لتحديد النص ونسخه).
        صفحة سكانر: فاضية إلا إذا طُلبت قراءتها (ocr) أو قُرئت سابقاً (البحث)."""
        p = next((x for x in self.pages if x["uid"] == uid), None)
        if not p:
            raise ValueError("الصفحة غير موجودة")
        src = self.sources[p["sid"]]
        global ACTIVE
        ACTIVE = self
        index = p["index"]
        scanned = index in src.get("scan_pages", set())
        lines = src["text"].get(index) if scanned else self._page_text(p["sid"], index)
        damaged = index in src.get("damaged", set())
        with LOCK:
            page_rot = src["doc"][index].rotation % 360
        if lines is None or (damaged and not scanned) or (page_rot and not scanned):
            if not ocr:                              # أماكن الكلمات فوراً (بدون نص)، والقراءة بالخلفية
                lines = self._quick_layer(p, src, index)
                if engine.find_tesseract():
                    self._get_ready(src, index)
                return {"scan": True, "lines": lines, "angle": 0}
            lines = self.page_lines(uid)              # يقرأ الصفحة كصورة (بالاتجاه الظاهر)
        out = []
        turns = (p.get("rot", 0) // 90) % 4
        for l in lines:
            x0, y0, x1, y1 = l["rect"]
            for _ in range(turns):                   # تدوير المستخدم: 90° مع عقارب الساعة
                x0, y0, x1, y1 = 1 - y1, x0, 1 - y0, x1
            item = {"t": l["text"], "r": [round(v, 5) for v in (x0, y0, x1, y1)]}
            if l.get("cell"):
                item["c"] = l["cell"]                  # خلية جدول: النسخ يحط Tab بين الأعمدة
            if l.get("review"):
                item["q"] = 1
            if not turns and l.get("wb") and len(l["wb"]) == len(l["text"].split(" ")):
                item["wb"] = l["wb"]                   # مواضع الكلمات: كل كلمة بمكانها بالتحديد
            out.append(item)
        return {"lines": out, "angle": turns * 90}

    def _quick_layer(self, p, src, index):
        """صفحة سكانر لسه ما انقرت: أماكن كلماتها من شكلها، عشان التحديد ما ينتظر الـ OCR."""
        if p.get("rot", 0) % 360:
            return []
        saved = src.setdefault("quick", {})
        if index not in saved:
            try:
                import numpy as np
                import pymupdf as fitz
                import scan_page
                with LOCK:
                    pix = src["doc"][index].get_pixmap(dpi=scan_page.QUICK_DPI, colorspace=fitz.csGRAY)
                    gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
                saved[index] = [{"r": [round(v, 5) for v in l["rect"]],
                                 "wb": [[round(v, 5) for v in b] for b in l["words"]],
                                 "t": " ".join("\u0640" * 3 for _ in l["words"])} for l in scan_page.quick_boxes(gray)]
            except Exception:
                saved[index] = []
        return saved[index]

    def read_area(self, uid, rows):
        """نص المستطيلات المحددة من صفحة سكانر (نسب من الصفحة)، بدون انتظار قراءة الصفحة كاملة."""
        p = next((x for x in self.pages if x["uid"] == uid), None)
        if not p:
            raise ValueError("الصفحة غير موجودة")
        rows = [[min(1.0, max(0.0, float(v))) for v in r] for r in (rows or [])[:400] if len(r) == 4]
        if not rows:
            return {"text": ""}
        if not engine.find_tesseract():
            raise RuntimeError("قراءة صفحات السكانر تحتاج Tesseract. ثبّته من شاشة التحويل.")
        engine.prepare_tessdata()
        import numpy as np
        import pymupdf as fitz
        import scan_page
        src = self.sources[p["sid"]]
        import scan_layer
        import turn
        with turn.first():                            # المستخدم ينتظر: قراءة الخلفية توقف له
            ready = self._ready(src, p["index"])
            cache = engine.work_dir() / engine.sha1(src["local"])[:16] / "area"
            text, doubt = scan_layer.area(ready, rows, cache)
        return {"text": text, "review": doubt}

    def _ready(self, src, index):
        """صورة الصفحة جاهزة للنسخ (آخر صفحتين بس، صورتها كبيرة)."""
        import numpy as np
        import pymupdf as fitz
        import scan_layer
        import scan_page
        key = (index, src["ver"].get(index, 0))
        with LOCK:
            one = src.setdefault("ready_lock", threading.Lock())
        with one:
            kept = src.setdefault("ready", {})
            if key not in kept:
                with LOCK:
                    pix = src["doc"][index].get_pixmap(dpi=scan_page.DPI, colorspace=fitz.csGRAY)
                    gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
                    del pix
                kept[key] = scan_layer.prepare(gray)
                for old in list(kept)[:-2]:
                    kept.pop(old)
            return kept[key]

    def _get_ready(self, src, index):
        """بالخلفية أول ما تنعرض صفحة سكانر: فأول نسخ ما ينتظر التجهيز."""
        def go():
            import turn
            try:
                with turn.first(turn.SEEN):
                    self._ready(src, index)
            except Exception:
                pass
        if index not in src.get("asked", ()):
            src.setdefault("asked", set()).add(index)
            threading.Thread(target=go, daemon=True).start()

    def page_lines(self, uid):
        """أسطر صفحة للترجمة والنسخ: النص المكتوب، أو قراءة الصفحة (OCR) إن كانت سكانر."""
        sid, index = None, None
        with LOCK:
            for p in self.pages:
                if p["uid"] == uid:
                    sid, index = p["sid"], p["index"]
                    break
        if sid is None:
            raise ValueError("الصفحة غير موجودة")
        lines = self._page_text(sid, index)
        with LOCK:
            rotated = self.sources[sid]["doc"][index].rotation % 360 != 0
        scanned = index in self.sources[sid].get("scan_pages", set())
        if (lines is None or index in self.sources[sid].get("damaged", set()) or rotated) and not scanned:
            import turn
            with turn.first(turn.SEEN):
                lines = self._read_scan(sid, index)
        if any(l.get("cell") for l in lines):          # فيها جدول: مرتبة أصلاً (صف صف)
            return lines
        return sorted(lines, key=lambda l: (round(l["rect"][1], 3), -l["rect"][2]))

    def _read_scan(self, sid, index):
        """يقرأ صفحة سكانر مرة وحدة: إذا الخلفية بدت فيها ننتظرها بدل ما نقراها مرتين."""
        import numpy as np
        import pymupdf as fitz
        import scan_layer
        import scan_page
        if not engine.find_tesseract():
            raise RuntimeError("قراءة صفحات السكانر تحتاج Tesseract. ثبّته من شاشة التحويل.")
        engine.prepare_tessdata()
        src = self.sources[sid]
        with LOCK:
            one = src.setdefault("page_locks", {}).setdefault(index, threading.Lock())
        with one:
            if index in src.get("scan_pages", set()) and src["text"].get(index) is not None:
                return src["text"][index]
            version = src["ver"].get(index, 0)
            with LOCK:
                pix = src["doc"][index].get_pixmap(dpi=scan_page.DPI, colorspace=fitz.csGRAY)
                gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
                del pix
            cache = engine.work_dir() / engine.sha1(src["local"])[:16] / "ocr"
            lines = [{"text": l["text"], "norm": norm(l["text"]), "rect": l["rect"], "wb": l.get("wb"),
                      "cell": l.get("cell"), "review": l.get("review")} for l in scan_layer.page(gray, cache)]
            if src["ver"].get(index, 0) == version:    # الصفحة ما تعدلت وإحنا نقرأ (القراءة ما تقفل البرنامج)
                src["text"][index] = lines
                src.setdefault("scan_pages", set()).add(index)
            return lines

    @staticmethod
    def _pdfium(src):
        """pdfium على المحتوى الحالي (بعد التعديلات إن وُجدت). يُستدعى داخل LOCK."""
        import pymupdf as fitz
        import pypdfium2 as pdfium
        if src["pdfium"] is None:
            if src.get("edited"):
                data = src["doc"].tobytes(encryption=fitz.PDF_ENCRYPT_NONE)
                if os.environ.get("MHMD_GLYPH_FIX") != "0":
                    import glyph_fix
                    data = glyph_fix.fixed_bytes(data) or data
            else:
                data = str(engine.text_source(src["local"]))
            src["pdfium"] = pdfium.PdfDocument(data)
        return src["pdfium"]

    @staticmethod
    def _remove_text(page, rect, strict=False):
        """يحذف الحروف التي تقع تحت المستطيل فقط. (الحذف بالمستطيل مباشرة يمسح حروف السطر المجاور
        لأن صناديق الحروف أطول من حبرها.) strict: يشمل الحرف الذي نصفه تقريباً تحت المستطيل."""
        import pymupdf as fitz
        hits = []
        for b in page.get_text("rawdict", clip=rect + (-30, -30, 30, 30))["blocks"]:
            for l in b.get("lines", []):
                for sp in l["spans"]:
                    for ch in sp["chars"]:
                        box = fitz.Rect(ch["bbox"])
                        if box.is_empty:
                            continue
                        c = (box.tl + box.br) / 2
                        inside = rect.contains(c)
                        if not inside and strict:
                            inter = box & rect
                            inside = not inter.is_empty and inter.get_area() >= 0.4 * box.get_area()
                        if inside:
                            hits.append(fitz.Rect(c.x - 0.3, c.y - 0.3, c.x + 0.3, c.y + 0.3))
        for r in hits:
            page.add_redact_annot(r, fill=None)
        if hits:
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE)

    @staticmethod
    def _items(blocks, size):
        items = []
        for b in blocks:
            if b["type"] == "table":
                text = " ".join(c["text"] for row in b["rows"] for c in row if c["text"])
            else:
                text = b["text"]
            text = text.replace("\ue000", "").replace("\ue001", "")
            if text.strip():
                x0, y0, x1, y1 = b["bbox"]
                items.append({"text": text, "norm": norm(text),
                              "rect": [x0 / size[0], y0 / size[1], x1 / size[0], y1 / size[1]]})
        return items

    def search(self, query, whole=False, fuzzy=True):
        """بحث قوي داخل الملف:
        1) العبارة كما هي ولو انقسمت على سطرين (بلا تشكيل/همزات، والأرقام العربية = الإنجليزية).
        2) بدون مسافات: يلقى «الداخلية» لو السكانر قرأها «الد ا خلية»، و«25cm» = «25 cm».
        3) إن ما لقى شي: كل كلمات البحث في نفس السطر بأي ترتيب.
        4) ثم تقريبي (حرف غلط أو ناقص) — مفيد لأخطاء قراءة السكانر.
        whole: كلمة كاملة فقط (لا يطابق «مدرسة» داخل «المدرسة»)."""
        q = " ".join("".join(ch for ch in norm(query) if ch.isalnum() or ch == " ").split())   # بلا علامات ترقيم
        if len(q) < 2:
            return {"results": [], "unread": 0, "count": 0}
        unread = 0
        pages = []
        for n, p in enumerate(self.pages, 1):
            items = self._page_text(p["sid"], p["index"])
            if items is None or p["index"] in self.sources[p["sid"]].get("damaged", ()):
                unread += 1
            if items:
                pages.append((n, p, [self._search_line(it) for it in items]))
        results = []
        # «ال» تسقط ألفها بعد اللام: «للشروط»، «بالمدرسة»… نجرب الكلمة بدونها
        stem = " ".join(w[2:] if w.startswith("ال") and len(w) > 4 else w for w in q.split(" "))
        for kind in ("exact", "compact", "stem", "words", "approx"):
            if kind == "approx" and (whole or not fuzzy or len(q.replace(" ", "")) < 4):
                continue
            if kind == "words" and " " not in q:
                continue
            if kind == "stem" and stem == q:
                continue
            for n, p, lines in pages:
                found = self._match_lines(lines, stem if kind in ("stem", "words") else q, "exact" if kind == "stem" else kind, whole and kind != "stem")
                for (i, a, j, b) in found:
                    results.append(self._result(n, p, lines, i, a, j, b, kind))
                    if len(results) >= 600:
                        return {"results": results, "unread": unread, "count": len(results), "more": True, "kind": kind}
            if results:
                return {"results": results, "unread": unread, "count": len(results), "kind": kind}
        return {"results": [], "unread": unread, "count": 0, "kind": ""}

    @staticmethod
    def _search_line(it):
        folded, where = norm_map(it["text"])
        lead = len(folded) - len(folded.lstrip())
        folded, where = folded.strip(), where[lead:lead + len(folded.strip())]
        return {"t": folded, "w": where, "text": it["text"], "rect": it["rect"], "wb": it.get("wb")}

    @staticmethod
    def _match_lines(lines, q, kind, whole):
        """مواضع التطابق في صفحة: [(سطر البداية، موضعه، سطر النهاية، موضعه)] (مواضع في النص المطبّع)."""
        out = []
        if kind in ("exact", "compact"):
            sep = " " if kind == "exact" else ""
            needle = q if kind == "exact" else q.replace(" ", "")
            if kind == "compact" and needle == q:
                return out                                  # البحث بلا مسافات أصلاً: سبق في «exact» إلا عبر الأسطر
            text, owner = [], []                            # نص الصفحة كاملاً مع صاحب كل حرف (سطر، موضع)
            for li, l in enumerate(lines):
                for k, ch in enumerate(l["t"]):          # علامات الترقيم لا تُحسب، والمسافات تُطوى
                    if ch == " ":
                        if sep and text and text[-1] != " ":
                            text.append(" ")
                            owner.append((li, k))
                        continue
                    if not ch.isalnum():
                        continue
                    text.append(ch)
                    owner.append((li, k))
                if li < len(lines) - 1 and sep and text and text[-1] != " ":
                    text.append(sep)
                    owner.append((li, len(l["t"])))
            page = "".join(text)
            start = 0
            while True:
                k = page.find(needle, start)
                if k < 0:
                    break
                e = k + len(needle) - 1
                if whole:
                    ws = page.rfind(" ", 0, k) + 1               # بداية الكلمة
                    prefix = page[ws:k]                          # السوابق العربية مسموحة: و ف ب ل ك ال
                    ok_start = not prefix or re.fullmatch(r"(و|ف)?(ب|ل|ك)?(ال|ل)?", prefix)
                    ok_end = e + 1 >= len(page) or not page[e + 1].isalnum()
                    if not (ok_start and ok_end):
                        start = k + 1
                        continue
                (i, a), (j, b) = owner[k], owner[e]
                out.append((i, a, j, b + 1))
                start = e + 1
            return out
        if kind == "words":
            words = [w for w in q.split(" ") if len(w) > 1]
            for li, l in enumerate(lines):
                if words and all(w in l["t"] for w in words):
                    pos = [l["t"].find(w) for w in words]
                    out.append((li, min(pos), li, max(p + len(w) for p, w in zip(pos, words))))
            return out
        # تقريبي: نافذة بطول البحث تقريباً، فرق حرف واحد لكل 6 حروف
        target = q.replace(" ", "")
        allow = max(1, len(target) // 6)
        grams = {target[k:k + 2] for k in range(len(target) - 1)}
        for li, l in enumerate(lines):
            t = l["t"]
            if not t or sum(1 for k in range(len(t) - 1) if t[k:k + 2] in grams) < len(grams) * 0.5:
                continue
            k = 0
            while k < len(t):
                best = None
                for size in (len(q) - 1, len(q), len(q) + 1):
                    piece = t[k:k + size]
                    if len(piece) < len(q) - 1:
                        continue
                    d = _edit_distance(piece.replace(" ", ""), target, allow)
                    if d <= allow and (best is None or d < best[0]):
                        best = (d, size)
                if best:
                    out.append((li, k, li, k + best[1]))
                    k += best[1]
                else:
                    k += 1
        return out

    @staticmethod
    def _result(n, p, lines, i, a, j, b, kind):
        """نتيجة للعرض: مقتطف بالحروف الأصلية، ومستطيل التظليل (جزء السطر إن أمكن)."""
        L1, L2 = lines[i], lines[j]
        s0 = L1["w"][min(a, len(L1["w"]) - 1)] if L1["w"] else 0
        s1 = (L2["w"][min(b, len(L2["w"])) - 1] + 1) if L2["w"] else len(L2["text"])
        t1, t2 = L1["text"], L2["text"]
        while s1 < len(t2) and unicodedata.combining(t2[s1]):
            s1 += 1
        if i == j:
            match = t1[s0:s1]
        else:
            match = t1[s0:] + " " + " ".join(lines[k]["text"] for k in range(i + 1, j)) + (" " if j > i + 1 else "") + t2[:s1]
        before = ("… " if s0 > 45 else "") + t1[max(0, s0 - 45):s0]
        after = t2[s1:s1 + 45] + (" …" if s1 + 45 < len(t2) else "")
        rect = None
        if not p["rot"]:
            boxed = i == j and word_span_rect(L1, s0, s1)
            if boxed:
                rect = boxed
            elif i == j:
                r = L1["rect"]
                total = max(len(t1), 1)
                rtl = sum(1 for ch in t1 if "\u0600" <= ch <= "\u06ff") >= sum(1 for ch in t1 if ch.isalpha()) / 2
                w = r[2] - r[0]
                f0, f1 = s0 / total, s1 / total
                x0, x1 = (r[2] - f1 * w, r[2] - f0 * w) if rtl else (r[0] + f0 * w, r[0] + f1 * w)
                pad = w * 0.02
                rect = [max(r[0], x0 - pad), r[1], min(r[2], x1 + pad), r[3]]
            else:
                rs = [lines[k]["rect"] for k in range(i, j + 1)]
                rect = [min(r[0] for r in rs), min(r[1] for r in rs), max(r[2] for r in rs), max(r[3] for r in rs)]
        return {"uid": p["uid"], "n": n, "hits": 1, "kind": kind, "before": before, "match": match, "after": after, "rect": rect}

    def unread_scans(self):
        """صفحات لم يُقرأ نصها كاملاً: سكانر، أو رقمية فيها رموز خاطئة."""
        out = []
        for p in self.pages:
            if self._page_text(p["sid"], p["index"]) is None:
                out.append((p["sid"], p["index"], "scan"))
            elif p["index"] in self.sources[p["sid"]].get("damaged", ()):
                out.append((p["sid"], p["index"], "damaged"))
        return out

    def index_scans(self, priority_uid=None):
        """يقرأ صفحات السكانر (OCR) في الخلفية بالتوازي حتى يشملها البحث بسرعة."""
        if self.indexing:
            return
        todo = list(dict.fromkeys(self.unread_scans()))
        if not todo:
            return
        if not engine.find_tesseract():
            raise RuntimeError("البحث في صفحات السكانر يحتاج Tesseract. ثبّته من شاشة التحويل.")
        engine.prepare_tessdata()
        if priority_uid:
            cur = next(((p["sid"], p["index"]) for p in self.pages if p["uid"] == priority_uid), None)
            if cur:
                pos_map = {(p["sid"], p["index"]): i for i, p in enumerate(self.pages)}
                ci = pos_map.get(cur, 0)
                todo.sort(key=lambda item: abs(pos_map.get((item[0], item[1]), 0) - ci))
        state = self.indexing = {"done": 0, "total": len(todo), "cancel": False}
        sources = self.sources
        count_lock = threading.Lock()

        def process_one(item):
            sid, index, kind = item
            # الملف اللي قدام المستخدم أول، وباقي التبويبات بعده
            while (not state["cancel"] and ACTIVE is not None and ACTIVE is not self and ACTIVE.indexing
                   and not ACTIVE.indexing["cancel"]):
                time.sleep(0.2)
            if state["cancel"] or sid not in sources:
                return
            src = sources[sid]
            import native_extract
            import scan_extract
            try:
                cache = engine.work_dir() / engine.sha1(src["local"])[:16] / "ocr"
                if kind == "scan":
                    self._read_scan(sid, index)
                else:            # إصلاح الرموز الخاطئة من صورة الأسطر المتضررة
                    with LOCK:
                        page = src["doc"][index]
                        size = (page.rect.width, page.rect.height)
                        pd_page = self._pdfium(src)[index]
                    reader = lambda bands, box=None, page=page: scan_extract.page_words(page, cache, LOCK, bands, box)
                    fixed_state = src.setdefault("state", {})
                    with src.setdefault("repair_lock", threading.RLock()), LOCK:
                        native_extract.prepare(pd_page, fixed_state, reader)
                        fixed_state["prepass"] = True
                        blocks = native_extract.extract_page(pd_page, page, lambda n, w, t, wd, s: (n, False),
                                                             fixed_state, reader)
                    if blocks is not None:
                        src["text"][index] = self._items(blocks, size)
                        src.get("damaged", set()).discard(index)
                    else:        # حروف ناقصة من الملف نفسه: تُقرأ الصفحة كاملة من الصورة
                        self.page_lines(next(p["uid"] for p in self.pages if p["sid"] == sid and p["index"] == index))
                        src.get("damaged", set()).discard(index)
            except Exception:
                if kind == "scan":
                    src["text"][index] = []
            finally:
                with count_lock:
                    state["done"] += 1

        def run():
            import os
            from concurrent.futures import ThreadPoolExecutor
            workers = max(1, min(4, (os.cpu_count() or 2) // 4))      # كل صفحة فيها خيوطها: نخلي للمستخدم مكان
            try:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    list(pool.map(process_one, todo))
            finally:
                if self.indexing is state:
                    self.indexing = None
                    # صفحات أضيفت أثناء القراءة (دمج ملف آخر): نكمل عليها
                    if not state["cancel"] and self.pages:
                        self.auto_index()

        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------ geometry
    def _page(self, uid):
        """(صفحة PyMuPDF، معلومات الصفحة في المستند، مصفوفة العرض) — داخل LOCK."""
        import pymupdf as fitz
        _, p = self._find(uid)
        src = self.sources[p["sid"]]
        page = src["doc"][p["index"]]
        matrix = page.rotation_matrix * fitz.Matrix(p["rot"])        # غير مدوّرة ← كما تظهر على الشاشة
        return page, p, matrix

    @staticmethod
    def _to_page(page, matrix, x, y):
        """نقطة على الصفحة كما تظهر (نسبة 0..1) ← إحداثيات الصفحة غير المدوّرة التي تستخدمها أوامر الكتابة."""
        import pymupdf as fitz
        box = fitz.Rect(0, 0, page.cropbox.width, page.cropbox.height) * matrix
        return fitz.Point(x * box.width + box.x0, y * box.height + box.y0) * ~matrix

    def _rect(self, page, matrix, r):
        import pymupdf as fitz
        a = self._to_page(page, matrix, r[0], r[1])
        b = self._to_page(page, matrix, r[2], r[3])
        rect = fitz.Rect(a, b)
        rect.normalize()
        return rect

    # ------------------------------------------------------------ annotate & edit
    def draw_op(self, page, rot, op):
        """يرسم عنصراً واحداً على صفحة PyMuPDF. rot: تدوير العرض الإضافي فوق تدوير الصفحة.
        الإحداثيات نسب من الصفحة كما تظهر، فتعمل مع أي تدوير."""
        import pymupdf as fitz
        kind = op.get("kind")
        matrix = page.rotation_matrix * fitz.Matrix(rot)
        p = {"rot": rot}
        color = rgb(op.get("color"), (1, 0.85, 0) if kind == "highlight" else (0.85, 0.1, 0.1))
        width = max(0.5, min(float(op.get("width") or 2), 20))
        result = {}
        if kind in ("highlight", "underline", "strike"):
            rect = self._rect(page, matrix, op["rect"])
            quads = self._line_quads(page, rect)
            add = {"highlight": page.add_highlight_annot, "underline": page.add_underline_annot,
                   "strike": page.add_strikeout_annot}[kind]
            a = add(quads or rect)
            a.set_colors(stroke=color)
            a.update()
        elif kind == "note":
            pt = self._to_page(page, matrix, *(op.get("point") or op["rect"][:2]))
            a = page.add_text_annot(pt, op.get("text") or "", icon="Comment")
            a.set_colors(stroke=color)
            a.set_info(title="MHMD")
            a.update()
        elif kind == "ink":
            strokes = [[tuple(self._to_page(page, matrix, x, y)) for x, y in stroke]
                       for stroke in op.get("points") or [] if len(stroke) > 1]
            if not strokes:
                raise ValueError("ارسم خطاً أولاً")
            a = page.add_ink_annot(strokes)
            a.set_border(width=width)
            a.set_colors(stroke=color)
            a.set_opacity(float(op.get("opacity") or 1))
            a.update()
        elif kind in ("rect", "ellipse"):
            rect = self._rect(page, matrix, op["rect"])
            a = (page.add_rect_annot if kind == "rect" else page.add_circle_annot)(rect)
            a.set_border(width=width)
            a.set_colors(stroke=color, fill=rgb(op["fill"]) if op.get("fill") else None)
            a.update()
        elif kind in ("line", "arrow"):
            a0 = self._to_page(page, matrix, *op["points"][0])
            a1 = self._to_page(page, matrix, *op["points"][1])
            a = page.add_line_annot(a0, a1)
            a.set_border(width=width)
            a.set_colors(stroke=color, fill=color)
            if kind == "arrow":
                a.set_line_ends(fitz.PDF_ANNOT_LE_NONE, fitz.PDF_ANNOT_LE_CLOSED_ARROW)
            a.update()
        elif kind == "text":
            rect = self._rect(page, matrix, op["rect"])
            result = self._write_text(page, p, rect, op)
        elif kind in ("whiteout", "redact", "replace"):
            rect = self._rect(page, matrix, op["rect"])
            self._remove_text(page, rect, strict=kind == "redact")
            if kind == "redact":       # إخفاء حقيقي: النص والرسوم والصور تحت المستطيل تُحذف من الملف
                page.add_redact_annot(rect, fill=(0, 0, 0))
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS,
                                      graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                                      text=fitz.PDF_REDACT_TEXT_NONE)
            else:                      # تبييض: النص تحته يُحذف، والمستطيل أبيض فوق كل شيء
                page.draw_rect(rect, color=None, fill=(1, 1, 1), overlay=True)
                if kind == "replace" and (op.get("text") or "").strip():
                    result = self._write_text(page, p, rect, op)
        elif kind in ("image", "signature", "stampimg"):
            import base64
            data = op.get("image") or ""
            data = base64.b64decode(data.split(",", 1)[-1])
            rect = self._rect(page, matrix, op["rect"])
            page.insert_image(rect, stream=data, keep_proportion=False,
                              rotate=(page.rotation + rot) % 360)
        elif kind == "erase":
            pt = self._to_page(page, matrix, *op["point"])
            hit = [a for a in page.annots() if pt in a.rect + (-4, -4, 4, 4)]
            if not hit:
                raise ValueError("لا يوجد تعليق في هذا الموضع")
            page.delete_annot(hit[-1])
        else:
            raise ValueError("أداة غير معروفة")
        return result

    def annotate(self, uid, op):
        """عملية فورية على ملف الصفحة نفسها (الإخفاء النهائي، الممحاة...)."""
        _, p = self._find(uid)
        self._remember([p["sid"]])
        try:
            with LOCK:
                page, p, _ = self._page(uid)
                result = self.draw_op(page, p["rot"], op)
            self._changed(p["sid"], [p["index"]])
            self.dirty = True
            return result
        except Exception:
            snap = self.undo.pop()                      # لم يتغير شيء: نلغي نقطة التراجع
            self._restore(snap)
            raise

    # ------------------------------------------------------------ عناصر قابلة للتحريك
    def set_objects(self, objects):
        """عناصر الواجهة (نص، صور، أشكال...) لكل صفحة: تبقى قابلة للتحريك والتعديل، وتُكتب في الملف عند الحفظ."""
        known = {p["uid"] for p in self.pages}
        self.objects = {uid: list(items) for uid, items in (objects or {}).items() if uid in known and items}
        if self.objects:
            self.dirty = True

    def burn(self, uids):
        """يثبّت عناصر صفحات معينة داخل الملف (قبل تدوير الصفحة مثلاً)."""
        done = []
        for uid in uids:
            items = self.objects.pop(uid, None)
            if not items:
                continue
            with LOCK:
                page, p, _ = self._page(uid)
                for op in items:
                    self.draw_op(page, p["rot"], op)
            self._changed(p["sid"], [p["index"]])
            done.append(uid)
        return done

    @staticmethod
    def _line_quads(page, rect):
        """مستطيلات أسطر النص داخل التحديد (لتظليل النص نفسه لا المستطيل)."""
        import pymupdf as fitz
        lines = {}
        for x0, y0, x1, y1, word, block, line, _ in page.get_text("words"):
            w = fitz.Rect(x0, y0, x1, y1)
            inter = w & rect
            if inter.is_empty or inter.get_area() < 0.4 * max(w.get_area(), 0.01):
                continue
            key = (block, line)
            lines[key] = lines[key] | w if key in lines else w
        return [r.quad for r in lines.values()]

    def _write_text(self, page, p, rect, op):
        """كتابة نص (عربي أو إنجليزي) بخط من خطوط الجهاز، مع التشكيل والاتجاه الصحيحين."""
        import pymupdf as fitz
        text = (op.get("text") or "").strip("\n")
        if not text.strip():
            raise ValueError("اكتب النص أولاً")
        fonts = available_fonts()
        font = next((f for f in fonts if f["name"] == op.get("font")), fonts[0] if fonts else None)
        bold = bool(op.get("bold"))
        size = max(4.0, min(float(op.get("size") or 14), 200))
        align = op.get("align") or "right"
        arabic = bool(re.search(r"[؀-ۿ]", text))
        css = "body{margin:0;}"
        archive = None
        family = "sans-serif"
        if font:
            path = Path(font["bold"] if bold and font["bold"] else font["regular"])
            archive = fitz.Archive(str(path.parent))
            css += f"@font-face{{font-family:MH;src:url({path.name});}}"
            family = "MH"
        c = rgb(op.get("color"), (0, 0, 0))
        color = "#%02x%02x%02x" % tuple(int(v * 255) for v in c)
        weight = "bold" if bold and not (font and font["bold"]) else "normal"
        html = (f'<div dir="{"rtl" if arabic else "ltr"}" style="font-family:{family};font-size:{size}pt;'
                f'color:{color};font-weight:{weight};text-align:{align};white-space:pre-wrap;line-height:1.35">{html_escape(text)}</div>')
        spare, scale = page.insert_htmlbox(rect, html, css=css, archive=archive, scale_low=0.3,
                                           rotate=(page.rotation + p["rot"]) % 360)
        if spare < 0:
            raise ValueError("النص أكبر من المربع. كبّر المربع أو صغّر الخط.")
        return {"scaled": round(scale, 2)}

    def text_line(self, uid, point, r=None):
        """السطر تحت المؤشر (أو الأسطر داخل مستطيل) بنصه وخطه وحجمه ولونه ومكانه بالضبط،
        لتحريره في مكانه مثل Word. المستطيل المرجع نسب من الصفحة كما تظهر."""
        import pymupdf as fitz
        import native_extract
        _, p = self._find(uid)
        src = self.sources[p["sid"]]
        lines = self._lines_for(uid)
        with LOCK:
            page, p, matrix = self._page(uid)
            W, H = page.cropbox.width, page.cropbox.height
            inv = ~matrix
            disp = page.rect * matrix
        if r:
            sel = self._rect(page, matrix, r)
        else:
            pt = self._to_page(page, matrix, *point)
        picked = []
        for l in lines or []:
            box = fitz.Rect(l["rect"][0] * W, l["rect"][1] * H, l["rect"][2] * W, l["rect"][3] * H)
            if r:
                c = (box.tl + box.br) / 2
                if sel.x0 - 2 <= c.x <= sel.x1 + 2 and sel.y0 - 2 <= c.y <= sel.y1 + 2:
                    picked.append((box, l))
            elif box.y0 - 1.5 <= pt.y <= box.y1 + 1.5 and box.x0 - 6 <= pt.x <= box.x1 + 6:
                picked.append((box, l))
        if not picked:
            return {"found": False}
        if not r:          # أقرب سطر عمودياً للمؤشر
            picked = [min(picked, key=lambda bl: abs((bl[0].y0 + bl[0].y1) / 2 - pt.y))]
        picked.sort(key=lambda bl: bl[0].y0)
        box = fitz.Rect(picked[0][0])
        for b, _ in picked[1:]:
            box |= b
        text = "\n".join(l["text"] for _, l in picked)
        if sum(1 for ch in text if ch.strip() and native_extract.suspicious(ch)) > 0.3 * max(1, len(text.replace(" ", ""))):
            text = ""
        text = "".join(ch for ch in text if not native_extract.suspicious(ch))
        # الخط والحجم واللون من حروف السطر نفسها (الأكثر حروفاً يفوز)
        votes = {}
        with LOCK:
            spans = [sp for b in page.get_text("dict", clip=box + (-1, -1, 1, 1))["blocks"]
                     for ln in b.get("lines", []) for sp in ln["spans"] if sp["text"].strip()]
        for sp in spans:
            name, bold = font_for(sp["font"])
            bold = bold or bool(sp["flags"] & 16)
            key = (name, bold, round(sp["size"] * 2) / 2, sp["color"])
            votes[key] = votes.get(key, 0) + len(sp["text"].strip())
        if votes:
            name, bold, size, color = max(votes, key=votes.get)
        else:                                          # صفحة سكانر: من ارتفاع السطر
            name, bold, size, color = None, False, round(box.height / 1.3 * 2) / 2, 0
        names = [f["name"] for f in available_fonts()]
        if not name:
            name = "Sakkal Majalla" if "Sakkal Majalla" in names else (names[0] if names else "Arial")
        size = max(6.0, min(float(size), 72.0))
        # المستطيل بإحداثيات العرض (نسب)، بارتفاع يتسع لسطر htmlbox (1.35 من الحجم)
        pad = max(0.0, (size * 1.35 * len(picked) - box.height) / 2)
        box = fitz.Rect(box.x0 - 1, box.y0 - pad, box.x1 + 1, box.y1 + pad)
        d = box * matrix
        d.normalize()
        rect = [round((d.x0 - disp.x0) / disp.width, 5), round((d.y0 - disp.y0) / disp.height, 5),
                round((d.x1 - disp.x0) / disp.width, 5), round((d.y1 - disp.y0) / disp.height, 5)]
        arabic = bool(re.search(r"[\u0600-\u06FF]", text))
        return {"found": True, "text": text, "rect": rect, "font": name, "bold": bold, "size": size,
                "color": "#%06x" % int(color), "align": "right" if arabic else "left",
                "unreadable": not text, "lines": len(picked)}

    def _lines_for(self, uid):
        """أسطر الصفحة بنصها الصحيح: الرقمية مع إصلاح الرموز الخاطئة، والسكانر من القراءة المخزنة."""
        import native_extract
        import scan_extract
        _, p = self._find(uid)
        src = self.sources[p["sid"]]
        with LOCK:
            lines, damaged = native_extract.quick_lines(self._pdfium(src)[p["index"]])
        if lines is None:                                  # سكانر: من نص البحث إن قُرئ
            got = (src.get("text") or {}).get(p["index"]) or []
            return [{"text": x["text"], "rect": x["rect"]} for x in got if x.get("rect")]
        if damaged > 0.001 and engine.find_tesseract():
            try:
                engine.prepare_tessdata()
                cache = engine.work_dir() / engine.sha1(src["local"])[:16] / "ocr"
                with LOCK:
                    mu = src["doc"][p["index"]]
                reader = lambda bands, box=None, mu=mu: scan_extract.page_words(mu, cache, LOCK, bands, box)
                with src.setdefault("repair_lock", threading.RLock()), LOCK:
                    fixed, _ = native_extract.quick_lines(self._pdfium(src)[p["index"]], src.setdefault("state", {}), reader)
                lines = fixed or lines
            except Exception:
                pass
        return lines

    def guide_lines(self, uid):
        """حواف أسطر الصفحة (للمحاذاة الذكية): [[x0, y0, x1, y1]] نسب من الصفحة كما تظهر."""
        import pymupdf as fitz
        try:
            import native_extract
            _, p = self._find(uid)
            src = self.sources[p["sid"]]
            with LOCK:
                lines, _ = native_extract.quick_lines(self._pdfium(src)[p["index"]])
            if lines is None:
                lines = [x for x in (src.get("text") or {}).get(p["index"]) or [] if x.get("rect")]
            with LOCK:
                page, p, matrix = self._page(uid)
                W, H = page.cropbox.width, page.cropbox.height
                disp = page.rect * matrix
            out = []
            for l in lines or []:
                d = fitz.Rect(l["rect"][0] * W, l["rect"][1] * H, l["rect"][2] * W, l["rect"][3] * H) * matrix
                d.normalize()
                out.append([round((d.x0 - disp.x0) / disp.width, 4), round((d.y0 - disp.y0) / disp.height, 4),
                            round((d.x1 - disp.x0) / disp.width, 4), round((d.y1 - disp.y0) / disp.height, 4)])
            return out
        except Exception:
            return []

    def text_at(self, uid, r):
        """النص الموجود داخل مستطيل (لتعبئة نافذة «تعديل النص») وحجم خطه التقريبي."""
        import native_extract
        import scan_extract
        _, p = self._find(uid)
        src = self.sources[p["sid"]]
        with LOCK:
            page, p, matrix = self._page(uid)
            rect = self._rect(page, matrix, r)
            pd_page = self._pdfium(src)[p["index"]]
            lines, damaged = native_extract.quick_lines(pd_page)
            W, H = page.cropbox.width, page.cropbox.height
        if lines and damaged > 0.001 and engine.find_tesseract():
            # الصفحة فيها حروف مخزّنة برموز خاطئة: نصلحها من صورة الأسطر كما في التحويل
            try:
                engine.prepare_tessdata()
                cache = engine.work_dir() / engine.sha1(src["local"])[:16] / "ocr"
                with LOCK:
                    mu = src["doc"][p["index"]]
                reader = lambda bands, box=None, mu=mu: scan_extract.page_words(mu, cache, LOCK, bands, box)
                with LOCK:
                    fixed, _ = native_extract.quick_lines(self._pdfium(src)[p["index"]],
                                                          src.setdefault("state", {}), reader)
                lines = fixed or lines
            except Exception:
                pass
        inside = []
        for l in lines or []:
            x0, y0, x1, y1 = l["rect"][0] * W, l["rect"][1] * H, l["rect"][2] * W, l["rect"][3] * H
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            if rect.x0 - 2 <= cx <= rect.x1 + 2 and rect.y0 - 2 <= cy <= rect.y1 + 2:
                text = l["text"]
                odd = sum(1 for ch in text if ch.strip() and native_extract.suspicious(ch))
                if odd > 0.3 * max(1, len(text.replace(" ", ""))):
                    text = ""                  # خط بحروف مخزّنة برموز: لا نعرض رموزاً، يكتبه المستخدم
                else:
                    text = "".join(ch for ch in text if not native_extract.suspicious(ch))
                inside.append((y0, y1 - y0, text))
        inside.sort()
        heights = sorted(h for _, h, _ in inside)
        size = round(heights[len(heights) // 2] / 1.45 * 2) / 2 if heights else 14
        return {"text": "\n".join(t for _, _, t in inside if t), "size": max(6, min(size, 48)),
                "unreadable": any(not t for _, _, t in inside)}

    # ------------------------------------------------------------ whole-document tools
    def stamp(self, op, uids=None):
        """علامة مائية، أو أرقام صفحات، أو رأس/تذييل، على كل الصفحات أو المحددة."""
        import pymupdf as fitz
        pages = [p for p in self.pages if not uids or p["uid"] in set(uids)]
        if not pages:
            raise ValueError("لا توجد صفحات")
        kind = op.get("kind")
        total = len(self.pages)
        self._remember({p["sid"] for p in pages})
        try:
            with LOCK:
                for p in pages:
                    page = self.sources[p["sid"]]["doc"][p["index"]]
                    matrix = page.rotation_matrix * fitz.Matrix(p["rot"])
                    n = self.pages.index(p) + int(op.get("start") or 1)
                    if kind == "numbers":
                        fmt = op.get("format") or "{n}"
                        text = fmt.replace("{n}", str(n)).replace("{total}", str(total + int(op.get("start") or 1) - 1))
                        pos = op.get("position") or "bottom-center"
                        v = 0.95 if pos.startswith("bottom") else 0.02
                        rect = self._rect(page, matrix, [0.05, v - 0.01, 0.95, v + 0.035])
                        align = {"left": "left", "right": "right"}.get(pos.split("-")[-1], "center")
                        self._write_text(page, p, rect, {"text": text, "size": op.get("size") or 11, "align": align,
                                                         "font": op.get("font"), "color": op.get("color") or "#333333"})
                    elif kind in ("header", "footer"):
                        top = kind == "header"
                        rect = self._rect(page, matrix, [0.06, 0.015 if top else 0.94, 0.94, 0.06 if top else 0.985])
                        text = (op.get("text") or "").replace("{n}", str(n)).replace("{total}", str(total))
                        self._write_text(page, p, rect, {"text": text, "size": op.get("size") or 10,
                                                         "align": op.get("align") or "center", "font": op.get("font"),
                                                         "color": op.get("color") or "#333333"})
                    elif kind == "watermark":
                        text = op.get("text") or "سري"
                        rect = self._rect(page, matrix, [0.08, 0.38, 0.92, 0.62])
                        size = float(op.get("size") or 60)
                        fonts = available_fonts()
                        font = next((f for f in fonts if f["name"] == op.get("font")), fonts[0] if fonts else None)
                        css, archive, family = "body{margin:0;}", None, "sans-serif"
                        if font:
                            path = Path(font["bold"] or font["regular"])
                            archive = fitz.Archive(str(path.parent))
                            css += f"@font-face{{font-family:MH;src:url({path.name});}}"
                            family = "MH"
                        c = rgb(op.get("color"), (0.6, 0.6, 0.6))
                        color = "#%02x%02x%02x" % tuple(int(x * 255) for x in c)
                        html = (f'<div dir="auto" style="font-family:{family};font-size:{size}pt;color:{color};'
                                f'text-align:center;font-weight:bold">{html_escape(text)}</div>')
                        page.insert_htmlbox(rect, html, css=css, archive=archive, scale_low=0.2,
                                            opacity=max(0.05, min(float(op.get("opacity") or 0.18), 1)),
                                            rotate=(page.rotation + p["rot"]) % 360,
                                            overlay=op.get("layer") != "behind")
                    elif kind == "register":           # ختم وارد/صادر: إطار فيه الجهة والنوع والرقم والتاريخ
                        pos = op.get("position") or "auto"
                        # مقاس ثابت بالنقاط (≈5.5×2.8 سم) مهما كان مقاس الصفحة، محوّل لنسبة من الصفحة كما تظهر
                        shown = (page.rect * page.derotation_matrix) * matrix
                        bw = min(0.6, 155 / max(1.0, abs(shown.width)))
                        bh = min(0.3, 80 / max(1.0, abs(shown.height)))
                        if pos == "auto":                # أفرغ مكان في الزوايا (لا يغطي الشعار أو النص)
                            x0, y0 = self._empty_spot(page, p, bw, bh)
                        else:
                            x0 = 0.035 if pos.endswith("left") else 1 - 0.035 - bw
                            y0 = 0.025 if pos.startswith("top") else 1 - 0.025 - bh
                        rect = self._rect(page, matrix, [x0, y0, x0 + bw, y0 + bh])
                        color = rgb(op.get("color"), (0.04, 0.27, 0.45))
                        # خلفية بيضاء شبه شفافة: الختم مقروء، وما تحته يبان (مثل ختم الحبر)
                        page.draw_rect(rect, color=color, fill=(1, 1, 1), fill_opacity=0.78, width=1.3)
                        inner = self._rect(page, matrix, [x0 + 0.008, y0 + 0.008, x0 + bw - 0.008, y0 + bh - 0.004])
                        lines = [x for x in (op.get("org") or "", op.get("title") or "",
                                             f"الرقم: {op.get('number') or ''}", f"التاريخ: {op.get('date') or ''}") if x.strip()]
                        hex_color = "#%02x%02x%02x" % tuple(int(c * 255) for c in color)
                        self._write_text(page, p, inner, {"text": "\n".join(lines), "size": op.get("size") or 13,
                                                          "align": "center", "font": op.get("font"), "bold": True,
                                                          "color": hex_color})
                    else:
                        raise ValueError("أداة غير معروفة")
            for p in pages:
                self._changed(p["sid"], [p["index"]])
            self.dirty = True
            return {"count": len(pages)}
        except Exception:
            self._restore(self.undo.pop())
            raise

    # ------------------------------------------------------------ كلمات السكانر (للإخفاء النهائي)
    def _scan_words(self, pages):
        """كلمات صفحات السكانر (ما فيها طبقة نص) بصيغة PyMuPDF get_text("words") وبإحداثيات الصفحة،
        من قراءة الصورة. تُقرأ بالتوازي وخارج القفل، وتنحفظ للصفحة. يعيد {uid: words} للسكانر فقط."""
        import numpy as np
        import pymupdf as fitz
        import scan_page
        todo, out = [], {}
        with LOCK:
            for p in pages:
                src = self.sources[p["sid"]]
                page = src["doc"][p["index"]]
                cached = src.setdefault("scan_words", {}).get(p["index"])
                if cached is not None:
                    out[p["uid"]] = cached
                elif not page.get_text("words"):
                    todo.append(p)
        if todo:
            if not engine.find_tesseract():
                raise RuntimeError("الإخفاء في صفحات السكانر يحتاج Tesseract. ثبّته من شاشة التحويل.")
            engine.prepare_tessdata()

            def read(p):
                src = self.sources[p["sid"]]
                with LOCK:
                    page = src["doc"][p["index"]]
                    pix = page.get_pixmap(dpi=scan_page.DPI, colorspace=fitz.csGRAY)
                    gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
                    shown, back = page.rect, page.derotation_matrix
                    del pix
                cache = engine.work_dir() / engine.sha1(src["local"])[:16] / "ocr"
                words = []
                for w in scan_page.search_words_from_gray(gray, cache):
                    x0, y0, x1, y1 = w["rect"]
                    r = fitz.Rect(shown.x0 + x0 * shown.width, shown.y0 + y0 * shown.height,
                                  shown.x0 + x1 * shown.width, shown.y0 + y1 * shown.height) * back
                    r.normalize()
                    words.append((r.x0, r.y0, r.x1, r.y1, w["text"], 0, w["line"], w["n"]))
                src["scan_words"][p["index"]] = words
                return p["uid"], words
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=max(1, min(4, (os.cpu_count() or 2) // 2))) as pool:
                for uid, words in pool.map(read, todo):
                    out[uid] = words
        return out

    def _page_words(self, p, scans):
        """كلمات الصفحة: من طبقة النص، أو من قراءة الصورة إذا سكانر. يُستدعى داخل LOCK."""
        if p["uid"] in scans:
            return scans[p["uid"]]
        return self.sources[p["sid"]]["doc"][p["index"]].get_text("words")

    @staticmethod
    def _match_words(words, query):
        """مواضع كلمة أو عبارة بين كلمات صفحة سكانر (تطبيع عربي؛ رقم داخل كلمة أطول يُحسب)."""
        import pymupdf as fitz
        q = norm(query).split()
        if not q:
            return []
        lines = {}
        for w in words:
            lines.setdefault((w[5], w[6]), []).append(w)
        hits = []
        for key in sorted(lines):
            ws = sorted(lines[key], key=lambda w: w[7])
            toks = [norm(w[4]) for w in ws]
            for i in range(len(ws) - len(q) + 1):
                if len(q) == 1:
                    ok = q[0] == toks[i] or (len(q[0]) >= 3 and q[0] in toks[i])
                else:
                    ok = all(a == b for a, b in zip(q, toks[i:i + len(q)]))
                if ok:
                    part = ws[i:i + len(q)]
                    hits.append(fitz.Rect(min(w[0] for w in part), min(w[1] for w in part),
                                          max(w[2] for w in part), max(w[3] for w in part)))
        return hits

    def redact_text(self, query, uids=None):
        """إخفاء كل مواضع كلمة أو رقم في المستند (حذف حقيقي من الملف)."""
        import pymupdf as fitz
        query = (query or "").strip()
        if len(query) < 2:
            raise ValueError("اكتب الكلمة المراد إخفاؤها")
        pages = [p for p in self.pages if not uids or p["uid"] in set(uids)]
        scans = self._scan_words(pages)              # صفحات السكانر: المواضع من قراءة الصورة
        found = []
        with LOCK:
            for p in pages:
                page = self.sources[p["sid"]]["doc"][p["index"]]
                if p["uid"] in scans:
                    hits = [r + (-1, -1, 1, 1) for r in self._match_words(scans[p["uid"]], query)]
                else:
                    hits = page.search_for(query)
                if hits:
                    found.append((p, hits))
        if not found:
            return {"count": 0, "scan_pages": len(scans)}
        self._remember({p["sid"] for p, _ in found})
        with LOCK:
            for p, hits in found:
                page = self.sources[p["sid"]]["doc"][p["index"]]
                for r in hits:
                    page.add_redact_annot(r, fill=(0, 0, 0))
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS)
        for p, _ in found:
            self._changed(p["sid"], [p["index"]])
        self.dirty = True
        for p, _ in found:
            self.sources[p["sid"]].get("scan_words", {}).pop(p["index"], None)
        return {"count": sum(len(h) for _, h in found), "pages": len(found), "scan_pages": len(scans)}

    @staticmethod
    def _empty_spot(page, p, bw, bh):
        """أفرغ موضع لمستطيل بحجم (bw, bh) من الصفحة كما تظهر: الزوايا الأربع وتحتها قليلاً.
        يقيس نسبة الحبر في كل موضع من صورة صغيرة للصفحة ويختار الأقل (الأعلى يساراً عند التساوي).
        يُستدعى داخل LOCK."""
        import numpy as np
        import pymupdf as fitz
        zoom = 300 / max(page.rect.width, page.rect.height)
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom).prerotate(p["rot"]), colorspace=fitz.csGRAY, alpha=False)
        gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        h, w = gray.shape
        # الهامش العلوي ثم السفلي فقط (الختم ما ينزل في متن الكتاب)، على امتداد عرض الصفحة
        xs = [0.02 + i * (1 - bw - 0.04) / 8 for i in range(9)]
        spots = [(x, y) for y in (0.012, 0.025, 0.045) for x in xs]
        spots += [(x, y) for y in (1 - bh - 0.012, 1 - bh - 0.03) for x in xs]
        best, score = spots[0], None
        for k, (x, y) in enumerate(spots):
            pad = 0.01
            box = gray[int(max(0, y - pad) * h):int(min(1, y + bh + pad) * h), int(max(0, x - pad) * w):int(min(1, x + bw + pad) * w)]
            ink = float((box < 200).mean()) if box.size else 1.0
            s = ink + k * 0.0004                    # تفضيل خفيف للترتيب: أعلى قبل أسفل، يسار قبل يمين
            if score is None or s < score:
                best, score = (x, y), s
        return best

    # ------------------------------------------------------------ البيانات الحساسة
    def find_sensitive(self, kinds=None, uids=None):
        """يلقى الأرقام المدنية والهواتف والآيبان والبريد والبطاقات في نص الملف (الصفحات الرقمية).
        يعيد كل نتيجة بمكانها (نسبة من الصفحة كما تظهر) لعرضها قبل الإخفاء."""
        import pymupdf as fitz
        import sensitive
        wanted = set(uids) if uids else None
        items = []
        scan_words = self._scan_words([p for p in self.pages if wanted is None or p["uid"] in wanted])
        scans = len(scan_words)
        with LOCK:
            for n, p in enumerate(self.pages, 1):
                if wanted is not None and p["uid"] not in wanted:
                    continue
                page = self.sources[p["sid"]]["doc"][p["index"]]
                words = self._page_words(p, scan_words)
                if not words:
                    continue
                matrix = page.rotation_matrix * fitz.Matrix(p["rot"])
                size = (page.rect * page.derotation_matrix) * matrix      # الصفحة كما تظهر
                for k, h in enumerate(sensitive.page_hits(words, kinds)):
                    r = fitz.Rect(h["rect"]) * matrix
                    items.append({"id": f"{p['uid']}:{k}", "uid": p["uid"], "n": n, "kind": h["kind"],
                                  "label": sensitive.KINDS[h["kind"]], "text": sensitive.mask(h["text"]),
                                  "rect": [round((r.x0 - size.x0) / size.width, 5), round((r.y0 - size.y0) / size.height, 5),
                                           round((r.x1 - size.x0) / size.width, 5), round((r.y1 - size.y0) / size.height, 5)]})
        counts = {}
        for it in items:
            counts[it["kind"]] = counts.get(it["kind"], 0) + 1
        return {"items": items, "counts": counts, "scan_pages": scans}

    def redact_sensitive(self, kinds=None, uids=None, ids=None):
        """إخفاء نهائي (حذف حقيقي من الملف) للبيانات الحساسة. ids: نتائج مختارة فقط من find_sensitive."""
        import pymupdf as fitz
        import sensitive
        wanted = set(uids) if uids else None
        keep = set(ids) if ids else None
        found = []
        scan_words = self._scan_words([p for p in self.pages if wanted is None or p["uid"] in wanted])
        with LOCK:
            for p in self.pages:
                if wanted is not None and p["uid"] not in wanted:
                    continue
                hits = [h for k, h in enumerate(sensitive.page_hits(self._page_words(p, scan_words), kinds))
                        if keep is None or f"{p['uid']}:{k}" in keep]
                if hits:
                    found.append((p, hits))
        if not found:
            return {"count": 0, "pages": 0}
        self._remember({p["sid"] for p, _ in found})
        with LOCK:
            for p, hits in found:
                page = self.sources[p["sid"]]["doc"][p["index"]]
                for h in hits:
                    pad = 1.2 if p["uid"] in scan_words else 0.6      # السكانر: هامش أوسع شوي حول حبر الكلمة
                    page.add_redact_annot(fitz.Rect(h["rect"]) + (-pad, -pad, pad, pad), fill=(0, 0, 0))
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS)
        for p, _ in found:
            self.sources[p["sid"]].get("scan_words", {}).pop(p["index"], None)
            self._changed(p["sid"], [p["index"]])
        self.dirty = True
        return {"count": sum(len(h) for _, h in found), "pages": len(found)}

    # ------------------------------------------------------------ صور الجوال
    def clean_photo(self, uids=None, mode="document", crop=True, progress=None):
        """صفحات مصوّرة بالجوال → صفحات نظيفة: قص حواف الورقة وتعديل ميلانها وإزالة الظلال.
        الصفحات الناتجة تحل محل الأصلية في مكانها (ويمكن التراجع)."""
        import cv2
        import numpy as np
        import pymupdf as fitz
        import docphoto
        wanted = set(uids) if uids else None
        targets = [p for p in self.pages if wanted is None or p["uid"] in wanted]
        if not targets:
            raise ValueError("لا توجد صفحات")
        sid = uuid.uuid4().hex[:8]
        folder = engine.work_dir() / "open" / sid
        folder.mkdir(parents=True, exist_ok=True)
        out = fitz.open()
        cropped = 0
        for i, p in enumerate(targets):
            with LOCK:
                page = self.sources[p["sid"]]["doc"][p["index"]]
                zoom = min(3.0, 2200 / max(page.rect.width, page.rect.height))
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom).prerotate(p["rot"]), alpha=False,
                                      colorspace=fitz.csRGB)
                img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
                img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
            result, did_crop = docphoto.process(img, mode, crop)
            cropped += did_crop
            ok, data = cv2.imencode(".jpg", result, [cv2.IMWRITE_JPEG_QUALITY, 88])
            if not ok:
                raise RuntimeError("تعذر تجهيز الصورة")
            w, h = docphoto.page_size(result.shape[1], result.shape[0])
            with LOCK:
                pg = out.new_page(width=w, height=h)
                pg.insert_image(pg.rect, stream=data.tobytes())
            if progress:
                progress(i + 1, len(targets))
        local = folder / "source.pdf"
        with LOCK:
            out.save(local, garbage=3, deflate=True)
            out.close()
            doc = fitz.open(local)
            self.sources[sid] = {"path": str(local), "name": "صور منظفة", "local": str(local), "doc": doc,
                                 "pdfium": None, "text": {}, "count": doc.page_count, "ver": {}, "blank": True}
        self._remember()
        index = {p["uid"]: k for k, p in enumerate(targets)}
        new_uids = []
        for i, p in enumerate(self.pages):
            if p["uid"] in index:
                uid = uuid.uuid4().hex[:10]
                self.pages[i] = {"uid": uid, "sid": sid, "index": index[p["uid"]], "rot": 0}
                new_uids.append(uid)
        self.dirty = True
        threading.Thread(target=self.auto_index, daemon=True).start()
        return {"count": len(targets), "cropped": cropped, "uids": new_uids}

    def insert_blank(self, after=None):
        """صفحة فارغة بمقاس الصفحة المجاورة، بعد الصفحة المحددة (أو في الآخر)."""
        import pymupdf as fitz
        pos = len(self.pages)
        size = (595.3, 841.9)
        with LOCK:
            if after:
                i, p = self._find(after)
                pos = i + 1
                r = self.sources[p["sid"]]["doc"][p["index"]].rect
                size = (r.width, r.height) if not p["rot"] % 180 else (r.height, r.width)
            sid = uuid.uuid4().hex[:8]
            folder = engine.work_dir() / "open" / sid
            folder.mkdir(parents=True, exist_ok=True)
            doc = fitz.open()
            doc.new_page(width=size[0], height=size[1])
            local = folder / "source.pdf"
            doc.save(local)
            self.sources[sid] = {"path": str(local), "name": "صفحة فارغة", "local": str(local), "doc": doc,
                                 "pdfium": None, "text": {}, "count": 1, "ver": {}, "blank": True}
        self._remember()
        uid = uuid.uuid4().hex[:10]
        self.pages.insert(pos, {"uid": uid, "sid": sid, "index": 0, "rot": 0})
        self.dirty = True
        return uid

    def has_forms(self):
        with LOCK:
            for src in self.sources.values():
                try:
                    if src["doc"].is_form_pdf:
                        return True
                except Exception:
                    pass
        return False

    SHADE_RGB = (0.25, 0.25, 0.25)

    @classmethod
    def _is_shaded(cls, w):
        c = w.fill_color
        return bool(c) and len(c) == 3 and all(abs(a - b) < 0.02 for a, b in zip(c, cls.SHADE_RGB))

    def forms(self):
        """حقول النماذج بترتيب الصفحات، مع اسم كل حقل من النص المكتوب بجانبه (أو عنوان العمود فوقه)،
        ومكانه في الصفحة (للتظليل أثناء التعبئة)، وخانات الأرقام المتتالية كمجموعة واحدة."""
        import native_extract
        out = []
        with LOCK:
            for n, p in enumerate(self.pages, 1):
                src = self.sources[p["sid"]]
                if src.get("kind") == "image" or src.get("blank"):
                    continue
                page = src["doc"][p["index"]]
                widgets = list(page.widgets() or [])
                if not widgets:
                    continue
                try:
                    labels = native_extract.phrases(self._pdfium(src)[p["index"]])
                except Exception:
                    labels = []
                items = []
                for w in widgets:
                    r = w.rect
                    kind = w.field_type_string
                    value = w.field_value
                    if kind == "CheckBox":
                        value = "shade" if self._is_shaded(w) else ("check" if value not in (None, "", "Off", False) else "")
                    items.append({"uid": p["uid"], "n": n, "xref": w.xref, "field": w.field_name, "type": kind,
                                  "name": self._field_label(r, labels, kind) or w.field_label or w.field_name,
                                  "value": value, "box": [r.x0, r.y0, r.x1, r.y1],
                                  "rect": self._shown_rect(page, p, r),
                                  "choices": list(w.choice_values or []) if kind in ("ComboBox", "ListBox") else None})
                out += self._group_fields(items)
        return out

    @staticmethod
    def _field_label(r, labels, kind):
        """النص على يمين الحقل في نفس السطر (النماذج العربية)، أو على يساره، أو عنوان العمود فوقه."""
        def same_row(t):
            ov = min(r.y1, t["bottom"]) - max(r.y0, t["top"])
            return ov >= 0.4 * min(r.height, t["bottom"] - t["top"])
        right = [t for t in labels if same_row(t) and t["x0"] >= r.x1 - 3]
        if right:
            return min(right, key=lambda t: t["x0"] - r.x1)["text"]
        left = [t for t in labels if same_row(t) and t["x1"] <= r.x0 + 3 and r.x0 - t["x1"] < (120 if kind == "CheckBox" else 60)]
        if left:
            return max(left, key=lambda t: t["x1"])["text"]
        above = [t for t in labels if t["bottom"] <= r.y0 + 3 and r.y0 - t["bottom"] < 140
                 and min(r.x1, t["x1"]) - max(r.x0, t["x0"]) >= 0.3 * min(r.width, t["x1"] - t["x0"])]
        if above:
            return min(above, key=lambda t: r.y0 - t["bottom"])["text"]
        return ""

    @staticmethod
    def _shown_rect(page, p, r):
        """مستطيل الحقل كنسب من الصفحة كما تظهر في البرنامج (بعد تدوير الملف وتدوير المستخدم)."""
        shown = (r * page.rotation_matrix).normalize()
        W, H = page.rect.width, page.rect.height
        x0, y0, x1, y1 = shown.x0 / W, shown.y0 / H, shown.x1 / W, shown.y1 / H
        for _ in range((p.get("rot", 0) // 90) % 4):          # كل 90° مع عقارب الساعة
            x0, y0, x1, y1 = 1 - y1, x0, 1 - y0, x1
        return [round(v, 5) for v in (x0, y0, x1, y1)]

    @staticmethod
    def _group_fields(items):
        """خانات صغيرة متتالية بنفس الاسم في نفس السطر (رقم مدني، رقم العضوية...) = مجموعة تُكتب مرة وحدة
        وتتوزع حروفها من اليسار لليمين. وحقول بنفس الاسم غير ذلك تُرقَّم بترتيب القراءة."""
        rows = {}
        for it in items:
            if it["type"] == "Text":
                b = it["box"]
                key = next((k for k in rows if k[0] == it["name"] and abs(k[1] - (b[1] + b[3]) / 2) < (b[3] - b[1]) * 0.5), None)
                rows.setdefault(key or (it["name"], (b[1] + b[3]) / 2), []).append(it)
        for (name, _), group in rows.items():
            if len(group) >= 3 and all(g["box"][2] - g["box"][0] < 46 for g in group):
                gid = f'g{group[0]["xref"]}'
                for i, g in enumerate(sorted(group, key=lambda g: g["box"][0])):
                    g["seg"], g["seg_i"], g["seg_n"] = gid, i, len(group)
        counts = {}
        for it in items:
            if "seg" not in it:
                counts.setdefault(it["name"], []).append(it)
        for name, same in counts.items():
            if len(same) > 1:
                for i, it in enumerate(sorted(same, key=lambda g: (round(g["box"][1] / 8), -g["box"][2])), 1):
                    it["name"] = f"{name} {i}"
        segs = {}
        ordered = []
        for it in sorted(items, key=lambda g: (round(g["box"][1] / 8), -g["box"][2])):
            if "seg" in it:
                if it["seg"] in segs:
                    continue
                segs[it["seg"]] = True
            ordered.append(it)
        # المجموعة تُمثَّل بأول عنصر فيها ومعه كل الخانات
        for it in ordered:
            if "seg" in it:
                parts = sorted((g for g in items if g.get("seg") == it["seg"]), key=lambda g: g["seg_i"])
                it["parts"] = [{"xref": g["xref"], "value": g["value"] or "", "rect": g["rect"]} for g in parts]
                it["value"] = "".join(g["value"] or "" for g in parts)
                it["type"] = "Digits"
        return ordered

    def fill_forms(self, values):
        """values: [{uid, xref, value}]. خانة الاختيار: "check" (علامة صح) أو "shade" (تظليل المربع) أو "" (فاضي)."""
        import pymupdf as fitz
        touched = set()
        changes = []
        with LOCK:
            for v in values:
                _, p = self._find(v["uid"])
                changes.append((p, v))
        if not changes:
            return {"count": 0}
        self._remember({p["sid"] for p, _ in changes})
        with LOCK:
            for p, v in changes:
                page = self.sources[p["sid"]]["doc"][p["index"]]
                for w in page.widgets() or []:
                    if w.xref != v["xref"]:
                        continue
                    if w.field_type_string == "CheckBox":
                        val = v["value"]
                        state = "check" if val in (True, "true", "on", "Yes", "check") else "shade" if val == "shade" else ""
                        w.field_value = w.on_state() if state == "check" else "Off"
                        # التظليل = خلفية المربع نفسه داكنة (يتبع الحقل في أي برنامج، ويرجع بإلغائه)
                        if state == "shade":
                            w.fill_color = self.SHADE_RGB
                        elif self._is_shaded(w):
                            w.fill_color = (1, 1, 1)
                    else:
                        w.field_value = str(v["value"])
                    w.update()
                    touched.add((p["sid"], p["index"]))
        for sid, index in touched:
            self._changed(sid, [index])
        self.dirty = True
        return {"count": len(touched)}

    def export_images(self, folder, uids=None, dpi=200, fmt="png", progress=None):
        """كل صفحة صورة مستقلة."""
        import pymupdf as fitz
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        pages = [p for p in self.pages if not uids or p["uid"] in set(uids)]
        stem = Path(self.name or "document").stem
        digits = len(str(len(self.pages)))
        fmt = "jpg" if fmt in ("jpg", "jpeg") else "png"
        dpi = max(72, min(int(dpi or 200), 600))
        burned = None
        if any(self.objects.get(p["uid"]) for p in pages):
            # الإضافات (نصوص، تواقيع...) تظهر في الصور: نكتب نسخة مؤقتة ونصوّر منها
            tmp = engine.work_dir() / "open" / ("img-" + uuid.uuid4().hex[:6] + ".pdf")
            self.write(tmp, [p["uid"] for p in pages])
            with LOCK:
                burned = fitz.open(tmp)
        for k, p in enumerate(pages):
            n = self.pages.index(p) + 1
            with LOCK:
                if burned is not None:
                    pix = burned[k].get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), alpha=False)
                else:
                    page = self.sources[p["sid"]]["doc"][p["index"]]
                    pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72).prerotate(p["rot"]), alpha=False)
                target = folder / f"{stem}_{n:0{digits}d}.{fmt}"
                if fmt == "jpg":
                    pix.save(target, jpg_quality=90)
                else:
                    pix.save(target)
            if progress:
                progress(k + 1, len(pages))
        return {"count": len(pages), "folder": str(folder)}

    def annotations(self):
        """التعليقات والملاحظات المحفوظة داخل صفحات PDF."""
        import pymupdf as fitz
        NAMES = {
            "Highlight": "تظليل", "Underline": "تسطير", "StrikeOut": "شطب",
            "Text": "ملاحظة", "FreeText": "نص", "Ink": "رسم",
            "Square": "مستطيل", "Circle": "دائرة", "Line": "خط", "Redact": "إخفاء",
        }
        out = []
        with LOCK:
            for n, p in enumerate(self.pages, 1):
                page = self.sources[p["sid"]]["doc"][p["index"]]
                matrix = page.rotation_matrix * fitz.Matrix(p["rot"])
                disp = page.rect * matrix
                w, h = max(1.0, disp.width), max(1.0, disp.height)
                for a in page.annots() or []:
                    kind = (a.type[1] if a.type and len(a.type) > 1 else "") or "Annot"
                    if kind == "Widget":
                        continue
                    r = a.rect * matrix
                    r.normalize()
                    rect = [round((r.x0 - disp.x0) / w, 4), round((r.y0 - disp.y0) / h, 4),
                            round((r.x1 - disp.x0) / w, 4), round((r.y1 - disp.y0) / h, 4)]
                    info = a.info or {}
                    out.append({"uid": p["uid"], "n": n, "kind": kind.lower(),
                                "label": NAMES.get(kind, kind), "text": (info.get("content") or "").strip(),
                                "rect": rect, "saved": True})
        return out

    def info(self):
        """معلومات المستند لنافذة الخصائص."""
        with LOCK:
            first = next((self.sources[p["sid"]] for p in self.pages), None)
            meta = dict(first["doc"].metadata or {}) if first else {}
        meta.update(self.meta)
        size = sum(Path(s["local"]).stat().st_size for s in self.sources.values() if Path(s["local"]).exists())
        return {"title": meta.get("title") or "", "author": meta.get("author") or "", "subject": meta.get("subject") or "",
                "keywords": meta.get("keywords") or "", "producer": meta.get("producer") or "",
                "pages": len(self.pages), "size": size, "files": len({p["sid"] for p in self.pages})}
