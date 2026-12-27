# -*- coding: utf-8 -*-
"""MHMD — تنظيف صور المستندات الملتقطة بالجوال: يلقى حواف الورقة ويعدّل ميلانها (منظور)،
ويزيل الظلال والإضاءة غير المتساوية، فتطلع الصفحة كأنها من سكانر. القراءة (OCR) والطباعة تتحسن بعدها."""
import cv2
import numpy as np

A4_RATIO = 297 / 210


def _order(pts):
    """الزوايا بالترتيب: أعلى يسار، أعلى يمين، أسفل يمين، أسفل يسار."""
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    s, d = pts.sum(1), np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], dtype=np.float32)


def find_page(img, min_area=0.25):
    """زوايا الورقة في الصورة، أو None إذا الورقة تملأ الصورة أصلاً أو ما انعرفت حوافها."""
    h, w = img.shape[:2]
    scale = 900 / max(h, w)
    small = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA) if scale < 1 else img
    scale = min(scale, 1.0)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    best, best_area = None, 0.0
    total = gray.shape[0] * gray.shape[1]
    # طريقتان: حواف (ورقة على خلفية مزخرفة) وعتبة (ورقة بيضاء على خلفية داكنة)
    edges = cv2.dilate(cv2.Canny(gray, 40, 120), np.ones((3, 3), np.uint8), iterations=2)
    thresh = cv2.morphologyEx(cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1],
                              cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    for mask in (edges, thresh):
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in sorted(contours, key=cv2.contourArea, reverse=True)[:6]:
            area = cv2.contourArea(c)
            if area < min_area * total or area <= best_area:
                continue
            approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
            if len(approx) == 4 and cv2.isContourConvex(approx):
                best, best_area = approx, area
    if best is None:
        return None
    quad = _order(best) / scale
    # الورقة تملأ الصورة تقريباً (سكانر أو صورة مقصوصة): لا داعي للقص
    hh, ww = h - 1, w - 1
    corners = np.array([[0, 0], [ww, 0], [ww, hh], [0, hh]], dtype=np.float32)
    if np.max(np.abs(quad - corners)) < 0.02 * max(h, w):
        return None
    return quad


def warp(img, quad):
    """يفرد الورقة لمستطيل بمقاسها الحقيقي."""
    tl, tr, br, bl = quad
    width = int(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
    height = int(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))
    if width < 50 or height < 50:
        return img
    dst = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype=np.float32)
    m = cv2.getPerspectiveTransform(quad.astype(np.float32), dst)
    out = cv2.warpPerspective(img, m, (width, height), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    # الحافة نفسها فيها بكسلات من الطاولة (ظل الورقة): نقص 1% من كل جهة فلا يطلع إطار أسود
    dx, dy = max(2, width // 100), max(2, height // 100)
    return out[dy:height - dy, dx:width - dx]


def _flatten(channel):
    """يقسم القناة على خلفيتها (الإضاءة) فتختفي الظلال، ويبقى الحبر."""
    h, w = channel.shape
    small = cv2.resize(channel, (max(32, w // 4), max(32, h // 4)), interpolation=cv2.INTER_AREA)
    k = max(15, min(small.shape[:2]) // 14 | 1)
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    bg = cv2.medianBlur(bg, 5)
    bg = cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR)
    out = channel.astype(np.float32) / np.maximum(bg.astype(np.float32), 16.0) * 255.0
    return np.clip(out, 0, 255).astype(np.uint8)


def clean(img, mode="document"):
    """document: أبيض وأسود نظيف (أفضل للقراءة والطباعة). color: يحافظ على الألوان (أختام، شعارات)."""
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if mode == "color":
        flat = cv2.merge([_flatten(c) for c in cv2.split(img)])
        # تمديد بسيط: الورق أبيض صافي، والحبر أغمق
        lut = np.clip((np.arange(256) - 20) * 255.0 / 215.0, 0, 255).astype(np.uint8)
        return cv2.LUT(flat, lut)
    gray = _flatten(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    # تباين أعلى بدون ما ينكسر الخط الخفيف (لا عتبة قاسية)
    lut = np.clip((np.arange(256) - 40) * 255.0 / 190.0, 0, 255) ** 1.0
    gray = cv2.LUT(gray, lut.astype(np.uint8))
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def process(img, mode="document", crop=True):
    """صورة BGR → (الصورة المنظفة، هل انقصّت الحواف)."""
    quad = find_page(img) if crop else None
    if quad is not None:
        img = warp(img, quad)
    return clean(img, mode), quad is not None


def page_size(width_px, height_px):
    """مقاس الصفحة بالنقاط: عرض A4، والطول حسب نسبة الصورة (A4 تماماً إذا كانت قريبة منها)."""
    w = 595.28
    ratio = height_px / max(1, width_px)
    if abs(ratio - A4_RATIO) < 0.06:
        ratio = A4_RATIO
    elif abs(1 / ratio - A4_RATIO) < 0.06:
        ratio = 1 / A4_RATIO
        w = 841.89
    return w, w * ratio
