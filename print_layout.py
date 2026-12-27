"""MHMD — الطباعة بحجم ورق مختار، قص الهوامش البيضاء، ونمط الهويات (وجه وظهر على ورقة واحدة)."""
import io
from pathlib import Path

MM = 72 / 25.4                                   # نقطة PDF لكل مليمتر
PAPERS = {"A3": (297, 420), "A4": (210, 297), "A5": (148, 210), "B4": (250, 353), "B5": (176, 250),
          "Letter": (215.9, 279.4), "Legal": (215.9, 355.6)}
CARD = (85.6, 54.0)                              # بطاقة الهوية/البنك (ISO ID-1)


def paper_size(name, landscape=False):
    w, h = PAPERS.get(name, PAPERS["A4"])
    return (h, w) if landscape else (w, h)


# ---------------------------------------------------------------- قص الهوامش
def content_box(page, pad=0.012):
    """مربع المحتوى غير الأبيض في الصفحة (نسب 0..1 من الصفحة كما تُعرض). None إذا الصفحة فاضية."""
    import pymupdf as fitz
    import numpy as np
    scale = 600 / max(page.rect.width, page.rect.height)
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY, alpha=False)
    a = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
    return gray_box(a, pad)


def image_box(data, pad=0.012):
    """نفس content_box لكن من صورة الصفحة المعروضة (JPEG/PNG)."""
    import cv2
    import numpy as np
    a = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    return gray_box(a, pad) if a is not None else None


def gray_box(a, pad=0.012):
    import numpy as np
    h, w = a.shape[:2]
    ink = a < 232
    # نقاط الغبار المتفرقة في السكانر لا تُحسب: الصف/العمود يحتاج بضع نقاط على الأقل
    rows = np.where(ink.sum(1) >= max(2, w // 400))[0]
    cols = np.where(ink.sum(0) >= max(2, h // 400))[0]
    if not len(rows) or not len(cols):
        return None
    x0, x1 = cols[0] / w, (cols[-1] + 1) / w
    y0, y1 = rows[0] / h, (rows[-1] + 1) / h
    return [float(v) for v in (max(0, x0 - pad), max(0, y0 - pad), min(1, x1 + pad), min(1, y1 + pad))]


def _clip_rect(page, box):
    """نسب على الصفحة المعروضة (بعد التدوير) ← مستطيل في إحداثيات الصفحة الأصلية."""
    import pymupdf as fitz
    r = page.rect                                  # أبعاد العرض (بعد التدوير)
    shown = fitz.Rect(r.x0 + box[0] * r.width, r.y0 + box[1] * r.height,
                      r.x0 + box[2] * r.width, r.y0 + box[3] * r.height)
    return (shown * page.derotation_matrix).normalize()


def fit_document(src, paper="A4", orient="auto", fit="fit", margin=5, boxes=None):
    """مستند جديد: كل صفحة على ورقة بالحجم المختار.
    orient: auto | portrait | landscape. fit: fit (ملاءمة) | fill (تعبئة مع قص الزائد) | actual (الحجم الأصلي).
    boxes: {رقم الصفحة: [x0,y0,x1,y1]} جزء الصفحة المطلوب (نسب)، يُكبَّر ليملأ الورقة."""
    import pymupdf as fitz
    out = fitz.open()
    boxes = boxes or {}
    for n, page in enumerate(src):
        box = boxes.get(n)
        clip = _clip_rect(page, box) if box else None
        shown = page.rect if not box else fitz.Rect(0, 0, page.rect.width * (box[2] - box[0]),
                                                    page.rect.height * (box[3] - box[1]))
        land = (shown.width > shown.height) if orient == "auto" else orient == "landscape"
        pw, ph = (v * MM for v in paper_size(paper, land))
        sheet = out.new_page(width=pw, height=ph)
        m = max(0.0, float(margin)) * MM
        area = fitz.Rect(m, m, pw - m, ph - m)
        sw, sh = shown.width, shown.height
        if fit == "actual":
            s = 1.0
        elif fit == "fill":
            s = max(area.width / sw, area.height / sh)
        else:
            s = min(area.width / sw, area.height / sh)
        w, h = sw * s, sh * s
        target = fitz.Rect(area.x0 + (area.width - w) / 2, area.y0 + (area.height - h) / 2, 0, 0)
        target.x1, target.y1 = target.x0 + w, target.y0 + h
        # ما يخرج عن الورقة (تعبئة/الحجم الأصلي) يُقص تلقائياً عند حدودها
        sheet.show_pdf_page(target, src, n, clip=clip, keep_proportion=False, rotate=-page.rotation)
    return out


# ---------------------------------------------------------------- الهويات
def load_image(data):
    """bytes (صورة بأي صيغة) ← مصفوفة BGR."""
    import cv2
    import numpy as np
    arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if arr is None:
        import pymupdf as fitz
        with fitz.open(stream=data) as d:          # صيغ لا يفهمها OpenCV (أو PDF): عبر PyMuPDF
            pix = d[0].get_pixmap(dpi=300, alpha=False)
        arr = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        arr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
    return arr


def _order(pts):
    """أربع نقاط ← أعلى-يسار، أعلى-يمين، أسفل-يمين، أسفل-يسار، والضلع الأطول أفقي."""
    import numpy as np
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    c = pts.mean(0)
    ang = np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0])
    pts = pts[np.argsort(ang)]                     # باتجاه عقارب الساعة (المحور y للأسفل)
    start = int(np.argmin(pts.sum(1)))             # الأقرب للزاوية العليا اليسرى
    pts = np.roll(pts, -start, axis=0)
    top = np.linalg.norm(pts[1] - pts[0])
    side = np.linalg.norm(pts[3] - pts[0])
    if side > top * 1.05:                         # البطاقة مصوّرة بالطول: نجعل الطول أفقياً
        pts = np.roll(pts, -1, axis=0)
    return pts


def detect_cards(img, limit=2):
    """يبحث عن البطاقات في الصورة. يعيد قائمة (أعلى ثم أسفل)، كل عنصر 4 زوايا كنسب 0..1."""
    import cv2
    import numpy as np
    H, W = img.shape[:2]
    s = 1000 / max(H, W)
    small = cv2.resize(img, (max(1, int(W * s)), max(1, int(H * s))), interpolation=cv2.INTER_AREA) if s < 1 else img.copy()
    s = min(s, 1.0)
    h, w = small.shape[:2]
    total = h * w
    found = []

    def add(quad, area):
        quad = _order(quad)
        cx, cy = quad.mean(0)
        for q, _ in found:                         # نفس البطاقة مرتين
            if np.linalg.norm(q.mean(0) - (cx, cy)) < 0.15 * max(w, h):
                return
        found.append((quad, area))

    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    # 1) صورة جوال: حواف البطاقة واضحة → شكل رباعي كبير
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blur, 30, 110)
    edges = cv2.dilate(edges, np.ones((5, 5), np.uint8))
    for c in sorted(cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0], key=cv2.contourArea, reverse=True)[:8]:
        area = cv2.contourArea(c)
        if area < 0.08 * total or area > 0.97 * total:
            continue
        approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        if len(approx) == 4 and cv2.isContourConvex(approx):
            add(approx.reshape(4, 2), area)
    # 2) سكانر: البطاقة على خلفية بيضاء → الكتل غير البيضاء
    if len(found) < limit:
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        mask = ((gray < 225) | (hsv[:, :, 1] > 40)).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        for c in sorted(cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0], key=cv2.contourArea, reverse=True)[:6]:
            area = cv2.contourArea(c)
            if area < 0.015 * total or area > 0.95 * total:
                continue
            (cx, cy), (rw, rh), _ = rect = cv2.minAreaRect(c)
            ratio = max(rw, rh) / max(1, min(rw, rh))
            if 1.2 < ratio < 2.2:                  # شكل بطاقة تقريباً (85.6/54 = 1.59)
                add(cv2.boxPoints(rect), area)
    found = sorted(found, key=lambda t: -t[1])[:limit]
    found.sort(key=lambda t: (t[0][:, 1].mean(), t[0][:, 0].mean()))
    result = [[[float(x / w), float(y / h)] for x, y in q] for q, _ in found]
    return result or [[[0, 0], [1, 0], [1, 1], [0, 1]]]


def quad_ratio(img, corners):
    """نسبة العرض للارتفاع للمستطيل المحدد في الصورة (متوسط الأضلاع المتقابلة)."""
    import numpy as np
    H, W = img.shape[:2]
    q = np.array([[x * W, y * H] for x, y in corners], dtype=np.float64)
    w = (np.linalg.norm(q[1] - q[0]) + np.linalg.norm(q[2] - q[3])) / 2
    h = (np.linalg.norm(q[3] - q[0]) + np.linalg.norm(q[2] - q[1])) / 2
    return max(w, 1) / max(h, 1), w


def is_card(ratio, tol=0.12):
    r = CARD[0] / CARD[1]
    return abs(ratio - r) / r < tol or abs(1 / max(ratio, 1e-6) - r) / r < tol


def warp_card(img, corners, rotate=0, px_w=None):
    """يقص المحدد ويعدّل ميلانه (منظور). البطاقة تأخذ نسبتها الحقيقية 85.6×54؛ أي مستند آخر
    (جواز، ورقة، شهادة) يحتفظ بنسبته كما هي بدقة كافية للقراءة. ثم يدوّره مع عقارب الساعة."""
    import cv2
    import numpy as np
    H, W = img.shape[:2]
    src = np.array([[x * W, y * H] for x, y in corners], dtype=np.float32)
    ratio, measured = quad_ratio(img, corners)
    if is_card(ratio):
        ratio = CARD[0] / CARD[1] if ratio >= 1 else CARD[1] / CARD[0]
        px_w = px_w or 1300
    else:
        px_w = px_w or int(min(2600, max(1300, measured)))   # لا نصغّر المستند: دقته الأصلية (بحد معقول)
    px_h = max(1, int(round(px_w / ratio)))
    dst = np.array([[0, 0], [px_w - 1, 0], [px_w - 1, px_h - 1], [0, px_h - 1]], dtype=np.float32)
    out = cv2.warpPerspective(img, cv2.getPerspectiveTransform(src, dst), (px_w, px_h),
                              flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    k = (int(rotate) // 90) % 4
    if k:
        out = np.rot90(out, -k).copy()
    return out


def enhance(img):
    """تفتيح الخلفية وتوضيح النص قليلاً (للصور المعتمة من الجوال)."""
    import cv2
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=1.6, tileGridSize=(6, 6)).apply(l)
    return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)


def id_document(cards, paper="A4", scale=1.0, layout="stack", position="top", border=True, dpi=360, extra=None):
    """واجهة قديمة: بطاقة واحدة (وجه وظهر) ومستند اختياري تحتها."""
    entries = [{"type": "card", "images": list(cards)}] if cards else []
    if extra:
        entries.append({"type": "doc", **extra})
    return id_sheet(entries, paper, scale, layout, position, border, dpi)


def id_sheet(entries, paper="A4", scale=1.0, layout="side", position="top", border=True, dpi=360):
    """ورقة (أو أكثر) فيها بطاقات ومستندات بالترتيب من الأعلى:
      {"type": "card", "images": [وجه, ظهر]} — البطاقة بمقاسها الحقيقي 85.6×54 مم (× scale)،
          الوجه والظهر جنب بعض إن اتسعت الورقة (layout="side") وإلا فوق بعض.
      {"type": "doc", "image": BGR} أو {"type": "doc", "pdf": مسار, "page": n} — مستند (دفتر سيارة، ورقة، جواز)
          بنسبته الحقيقية في المساحة الباقية بعرض الصفحة؛ إن كان سيصغر كثيراً ينتقل لورقة جديدة.
    صورة في خانة بطاقة نسبتها ليست بطاقة تُعامل كمستند صغير بعرض نصف الصفحة."""
    import cv2
    import pymupdf as fitz
    pw, ph = paper_size(paper)
    margin = 14.0
    gap = 8 * max(1.0, scale * 0.8)
    avail_w, room = pw - 2 * margin, ph - 2 * margin
    doc = fitz.open()
    state = {"page": None, "y": 0.0, "used": False}

    def new_page():
        state["page"] = doc.new_page(width=pw * MM, height=ph * MM)
        state["y"] = margin
        state["used"] = False

    def put(img, x, y, w, h, frame=True):
        rect = fitz.Rect(x * MM, y * MM, (x + w) * MM, (y + h) * MM)
        px_w = max(1, int(w / 25.4 * dpi))
        px_h = max(1, int(h / 25.4 * dpi))
        im = cv2.resize(img, (px_w, px_h), interpolation=cv2.INTER_AREA if img.shape[1] > px_w else cv2.INTER_CUBIC)
        ok, jpg = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 93])
        state["page"].insert_image(rect, stream=jpg.tobytes())
        if border and frame:
            state["page"].draw_rect(rect, color=(0.72, 0.72, 0.72), width=0.4)

    def card_size(img, max_w):
        h, w = img.shape[:2]
        if is_card(w / h):
            cw, ch = (CARD[0], CARD[1]) if w >= h else (CARD[1], CARD[0])
            cw, ch = cw * scale, ch * scale
        else:                                       # صورة ليست بطاقة في خانة البطاقة: بعرض المساحة المتاحة
            cw = max_w
            ch = cw * h / w
        if cw > max_w:
            cw, ch = max_w, ch * max_w / cw
        if ch > room:
            cw, ch = cw * room / ch, room
        return cw, ch

    # صف لكل بطاقة (وجه وظهر جنب بعض)، أو صف لكل وجه إن ما اتسعت
    rows = []
    for e in entries:
        if e.get("type") == "card" and e.get("images"):
            imgs = e["images"]
            sizes = [card_size(im, avail_w) for im in imgs]
            if layout == "side" and len(imgs) > 1 and not all(is_card(im.shape[1] / im.shape[0]) for im in imgs):
                half = (avail_w - gap * (len(imgs) - 1)) / len(imgs)      # مستند في خانة بطاقة: نصف العرض لكل واحد
                sizes = [card_size(im, half) for im in imgs]
            if layout == "side" and len(imgs) > 1 and sum(w for w, _ in sizes) + gap * (len(imgs) - 1) <= avail_w + 0.1:
                rows.append(("cards", list(zip(imgs, sizes))))
            else:
                full = [card_size(im, avail_w) for im in imgs]
                rows += [("cards", [(im, sz)]) for im, sz in zip(imgs, full)]
        elif e.get("type") == "doc":
            rows.append(("doc", e))

    only_cards = all(kind == "cards" for kind, _ in rows)
    new_page()
    if only_cards and position != "top":            # بطاقات فقط في ورقة وحدة: توسيط عمودي
        total = sum(max(h for _, (w, h) in items) for _, items in rows) + gap * (len(rows) - 1)
        if total <= room:
            state["y"] = (ph - total) / 2
    elif only_cards or rows and rows[0][0] == "cards":
        state["y"] = 22 if position == "top" else margin

    for kind, item in rows:
        if kind == "cards":
            row_h = max(h for _, (w, h) in item)
            row_w = sum(w for _, (w, h) in item) + gap * (len(item) - 1)
            if state["used"] and state["y"] + row_h > ph - margin:
                new_page()
            x = (pw + row_w) / 2                       # بالترتيب العربي: الوجه يمين والظهر يساره
            for im, (w, h) in item:
                x -= w
                put(im, x, state["y"] + (row_h - h) / 2, w, h)
                x -= gap
            state["y"] += row_h + gap * 1.5
            state["used"] = True
            continue
        # مستند
        if "pdf" in item:
            src = fitz.open("pdf", Path(item["pdf"]).read_bytes())   # من الذاكرة: لا يبقى الملف ممسوكاً
            sp = src[int(item.get("page", 0))]
            ew, eh = sp.rect.width, sp.rect.height
        else:
            eh, ew = item["image"].shape[:2]
        full_k = min(avail_w / ew, room / eh)               # حجمه لو أخذ ورقة كاملة
        space = ph - margin - state["y"]
        k = min(avail_w / ew, max(space, 0) / eh)
        if state["used"] and k < full_k * 0.55:            # الباقي يصغّره كثيراً: ورقة جديدة
            new_page()
            space = room
            k = full_k
        w, h = ew * k, eh * k
        x = (pw - w) / 2
        if "pdf" in item:
            state["page"].show_pdf_page(fitz.Rect(x * MM, state["y"] * MM, (x + w) * MM, (state["y"] + h) * MM),
                                        src, int(item.get("page", 0)))   # يبقى نصاً حاداً
        else:
            put(item["image"], x, state["y"], w, h)
        state["y"] += h + gap * 1.5
        state["used"] = True
    return doc


def thumb_jpeg(img, size=900):
    import cv2
    h, w = img.shape[:2]
    s = min(1.0, size / max(h, w))
    if s < 1:
        img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return jpg.tobytes()
