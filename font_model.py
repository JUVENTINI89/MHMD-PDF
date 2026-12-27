# -*- coding: utf-8 -*-
"""مصنّف الخط لصور الأسطر (للـPDF الممسوح).

الفكرة: صورة السطر ← تُقص على الحبر ← تُصغّر لارتفاع ثابت ← تُقطّع لمربعات متداخلة ←
سمات HOG + سماكة الخط + كثافة الحبر لكل مربع ← مصنّف خطي ← متوسط احتمالات المربعات = خط السطر.
لا يحتاج نص السطر، فلا تؤثر عليه أخطاء OCR، ويعمل مع الخطوط القديمة مثل Sultan.

التدريب يتم مرة واحدة (train_font_model.py) على صور مرسومة بخطوط الجهاز نفسها.
"""

from pathlib import Path

import numpy as np

H = 40          # ارتفاع السطر بعد التصغير
STEP = 20       # إزاحة المربعات
MODEL_PATH = Path(__file__).resolve().parent / "font_model.json"

def hog(win, cell=10, bins=9):
    """HOG بسيط (OpenCV 5 حذف HOGDescriptor): خلايا 10×10، 9 اتجاهات، تطبيع L2 لكل خلية."""
    import cv2
    g = win.astype(np.float32)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=1)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=1)
    mag = np.hypot(gx, gy)
    ang = (np.degrees(np.arctan2(gy, gx)) % 180) / (180 / bins)
    b0 = np.floor(ang).astype(int) % bins
    out = []
    for y in range(0, win.shape[0], cell):
        for x in range(0, win.shape[1], cell):
            h = np.bincount(b0[y:y + cell, x:x + cell].ravel(), mag[y:y + cell, x:x + cell].ravel(), bins)
            out.append(h / (np.linalg.norm(h) + 1e-3))
    return np.concatenate(out)


def ink_crop(gray):
    """قناع الحبر (255 = حبر) مقصوص على حدوده، أو None."""
    import cv2
    g = gray if gray.dtype == np.uint8 else gray.astype(np.uint8)
    _, m = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    ys, xs = np.nonzero(m)
    if len(xs) < 20:
        return None
    return m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def stroke(mask):
    import cv2
    m = (mask > 0).astype(np.uint8)
    if not m.any():
        return 0.0
    d = cv2.distanceTransform(m, cv2.DIST_L2, 3)
    return float(2 * d[m > 0].mean()) / mask.shape[0]


def patches(mask):
    """سمات المربعات لسطر واحد: مصفوفة (عدد المربعات × السمات)."""
    import cv2
    if mask is None or mask.shape[0] < 8:
        return None
    w = max(H, int(round(mask.shape[1] * H / mask.shape[0])))
    small = cv2.resize(mask, (w, H), interpolation=cv2.INTER_AREA)
    glob = [stroke(mask), (mask > 0).mean()]
    feats = []
    for x in range(0, w - H + 1, STEP):
        win = small[:, x:x + H]
        if (win > 64).mean() < 0.03:
            continue  # مربع فارغ (مسافة بين كلمات)
        f = hog(win)
        thumb = cv2.resize(win, (10, 10), interpolation=cv2.INTER_AREA).ravel() / 255.0
        feats.append(np.concatenate([f, thumb, [(win > 64).mean()], glob]))
    return np.array(feats, dtype=np.float32) if feats else None


def core_height(mask):
    """ارتفاع «جسم» السطر: الصفوف التي كثافة حبرها ≥ ربع أكثف صف. أثبت من الارتفاع الكلي
    لأنه لا يتأثر بوجود حروف صاعدة (ا ل ك) أو نازلة (ي ر و) في السطر."""
    rows = (mask > 0).mean(axis=1)
    return int((rows >= 0.25 * rows.max()).sum()) if rows.max() > 0 else mask.shape[0]


class FontModel:
    """النموذج محفوظ كأرقام فقط (JSON): متوسط/انحراف للتطبيع + أوزان خطية. لا يحتاج scikit-learn."""

    def __init__(self, mean, scale, coef, intercept, classes, height_ratio):
        self.mean, self.scale = np.asarray(mean, np.float32), np.asarray(scale, np.float32)
        self.coef, self.intercept = np.asarray(coef, np.float32), np.asarray(intercept, np.float32)
        self.classes = [tuple(c) for c in classes]
        self.height_ratio = {tuple(k): v for k, v in height_ratio}

    @classmethod
    def from_sklearn(cls, pipe, classes, height_ratio):
        sc, lr = pipe.steps[0][1], pipe.steps[-1][1]
        return cls(sc.mean_, sc.scale_, lr.coef_, lr.intercept_, classes, list(height_ratio.items()))

    def proba(self, X):
        z = ((X - self.mean) / self.scale) @ self.coef.T + self.intercept
        z -= z.max(axis=1, keepdims=True)
        e = np.exp(z)
        return e / e.sum(axis=1, keepdims=True)

    def predict(self, mask, dpi):
        """→ (العائلة، عريض، الحجم بالنقطة، الثقة، أفضل 3) أو None."""
        X = patches(mask)
        if X is None:
            return None
        logp = np.log(self.proba(X) + 1e-6).mean(axis=0)
        p = np.exp(logp - logp.max()); p /= p.sum()
        order = np.argsort(-p)
        fam, bold = self.classes[order[0]]
        # الحجم: ارتفاع الحبر بالنقاط ÷ نسبة الخط (ارتفاع الحبر لكل 1pt من حجمه، مقاسة وقت التدريب)
        ink_pt = mask.shape[0] * 72 / dpi
        size = ink_pt / self.height_ratio[(fam, bold)]
        top3 = [(self.classes[i][0], self.classes[i][1], round(float(p[i]), 3)) for i in order[:3]]
        return fam, bold, round(size * 2) / 2, round(float(p[order[0]]), 3), top3

    def save(self, path=MODEL_PATH):
        import json
        Path(path).write_text(json.dumps({
            "mean": self.mean.tolist(), "scale": self.scale.tolist(), "coef": self.coef.tolist(),
            "intercept": self.intercept.tolist(), "classes": self.classes,
            "height_ratio": [[list(k), v] for k, v in self.height_ratio.items()]}), encoding="utf-8")


_model = None


def load(path=MODEL_PATH):
    global _model
    if _model is None and Path(path).exists():
        import json
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        _model = FontModel(d["mean"], d["scale"], d["coef"], d["intercept"], d["classes"], d["height_ratio"])
    return _model
