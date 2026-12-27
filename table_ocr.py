"""Ruled-table regions only; OCR produces logical text, never x-sorted prose."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import csv
import io
import json
from difflib import SequenceMatcher
import hashlib
import os
import re
import unicodedata
from pathlib import Path
import shutil
import subprocess
from collections import Counter
from functools import lru_cache

import cv2
import numpy as np

import tess_api
import turn

TESSDATA = Path(__file__).resolve().parent / 'tessdata'
MODEL_KEY = 'bundled-tessdata-best-v032'
NUMBER = re.compile(r'[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?')
OCR_LOCKS = [Lock() for _ in range(256)]
NO_WINDOW = 0x08000000 if os.name == 'nt' else 0   # no console flash per OCR call on Windows


def cc_stats(img, connectivity=8):
    """connectedComponentsWithStats آمنة: صورة فاضية (خلية بعرض أو ارتفاع صفر) لا تكسر التحويل.
    OpenCV يرفضها بخطأ (‎-215 !img.empty()) أو ينهار."""
    if img is None or img.size == 0 or min(img.shape[:2]) == 0:
        shape = img.shape[:2] if img is not None else (0, 0)
        return 1, np.zeros(shape, np.int32), np.zeros((1, 5), np.int32), np.zeros((1, 2), np.float64)
    return cv2.connectedComponentsWithStats(np.ascontiguousarray(img), None, connectivity)


@lru_cache(maxsize=1)
def engine_identity():
    executable = os.environ.get('MHMD_TESSERACT_PATH') or shutil.which('tesseract')
    if not executable:
        raise RuntimeError('Tesseract is required for table regions')
    result = subprocess.run([executable,'--version'],capture_output=True,
                            encoding='utf-8',errors='replace',timeout=30,creationflags=NO_WINDOW)
    if result.returncode:
        raise RuntimeError('Cannot identify Tesseract version')
    return (result.stdout+result.stderr).strip()


def trim_borders(crop):
    image = crop.copy()
    ink = cv2.threshold(image, 0, 255, cv2.THRESH_BINARY_INV+cv2.THRESH_OTSU)[1]
    # Only remove nearly full-length rules in narrow outer edge bands.
    for y in list(range(min(5, len(image)))) + list(range(max(0,len(image)-5),len(image))):
        if (ink[y] > 0).mean() > .8:
            image[y, :] = 255
    for x in list(range(min(5, image.shape[1]))) + list(range(max(0,image.shape[1]-5),image.shape[1])):
        if (ink[:, x] > 0).mean() > .8:
            image[:, x] = 255
    ink = cv2.threshold(image, 0, 255, cv2.THRESH_BINARY_INV+cv2.THRESH_OTSU)[1]
    points = cv2.findNonZero(ink)
    if points is not None:
        x, y, w, h = cv2.boundingRect(points)
        return image[y:y+h, x:x+w]
    return image


def image_line_ranges(crop):
    ink = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY_INV+cv2.THRESH_OTSU)[1]
    rows = np.flatnonzero((ink > 0).sum(axis=1) > max(2, crop.shape[1]*.015))
    groups = []
    for y in rows:
        if groups and y-groups[-1][-1] <= 3:
            groups[-1].append(int(y))
        else:
            groups.append([int(y)])
    spans = [(g[0],g[-1]+1) for g in groups if g[-1]-g[0] >= 4]
    if not spans:
        return []
    # Detached Arabic dots must not become an extra OCR line.
    typical = float(np.percentile([b-a for a,b in spans], 75))
    return [(a,b) for a,b in spans if b-a >= max(5, typical*.35)]


def image_line_count(crop):
    return len(image_line_ranges(crop))


def ocr_text_lines(crop, cache, arabic=True):
    """Independent image-line OCR. No words are copied from another cell."""
    recognized, evidence = [], []
    for number, (y0,y1) in enumerate(image_line_ranges(crop), 1):
        line = crop[max(0,y0-3):min(crop.shape[0],y1+3), :]
        language = 'ara' if arabic else 'eng'
        value = ''
        attempts = []
        # Sparse text recovers edge-touching Arabic lines that PSM 6/7 omit.
        for psm in (7,11):
            reading = ocr_crop(line, cache, psm, language).strip()
            reading = ' '.join(reading.split())
            attempts.append({'psm':psm, 'language':language, 'text':reading})
            if any(ch.isalnum() for ch in reading):
                value = reading
                break
        recognized.append(value)
        evidence.append({'image_line':number, 'selected_text':value, 'attempts':attempts})
    return '\n'.join(recognized), evidence


def sidecar_regions(page, text, grids, scale):
    """Locate existing logical sidecar lines; geometry never reorders letters.

    PDF OCR words can contain visual-order Arabic. Both token spellings are
    used solely for matching locations, never as output text.
    """
    def tokens(s):
        s = unicodedata.normalize('NFKC', s)
        return re.findall(r'[^\W_]+', s.lower(), re.UNICODE)
    rows = []
    for word in sorted(page.get_text('words'), key=lambda w:(w[1]+w[3])/2):
        cy = (word[1]+word[3])/2
        if rows and abs(rows[-1]['y']-cy) < 5:
            row = rows[-1]
        else:
            row = {'y':cy, 'tokens':set(), 'weight':0}
            rows.append(row)
        for token in tokens(word[4]):
            row['tokens'].add(token)
            if re.search(r'[\u0621-\u064a]', token):
                row['tokens'].add(token[::-1])
            row['weight'] += min(len(token), 12)
    def zone(y):
        for i, (_, ys) in enumerate(grids):
            if y < ys[0]-3:
                return ('prose', i)
            if y <= ys[-1]+3:
                return ('table', i)
        return ('prose',len(grids))
    parts = [[] for _ in range(len(grids)+1)]
    unmapped = []
    last_zone = None
    for line in text.splitlines():
        if not line.strip():
            if last_zone and last_zone[0] == 'prose':
                parts[last_zone[1]].append('')
            continue
        ts = set(tokens(line))
        weight = sum(min(len(t),12) for t in ts)
        scored = []
        for row in rows:
            overlap = sum(min(len(t),12) for t in ts if t in row['tokens'])
            scored.append((2*overlap/max(1,weight+row['weight']), zone(row['y']*scale)))
        if not scored:
            unmapped.append(line)
            continue
        scored.sort(key=lambda v:v[0], reverse=True)
        score, (kind, index) = scored[0]
        last_zone = (kind, index) if score >= .38 else None
        if score < .38:
            unmapped.append(line)
        elif kind == 'prose':
            parts[index].append(line)
    return ['\n'.join(p) for p in parts], unmapped


def clusters(values):
    groups = []
    for value in values:
        if groups and value - groups[-1][-1] <= 4:
            groups[-1].append(int(value))
        else:
            groups.append([int(value)])
    return [round(sum(g) / len(g)) for g in groups]


def thin_rules(mask, axis, limit=10):
    """يبقي من القناع المكونات الرفيعة فقط (سمكها ≤ limit بكسل): خطوط لا أشرطة نص."""
    count, labels, stats, _ = cc_stats((mask > 0).astype(np.uint8))
    keep = np.zeros(count, bool)
    for i in range(1, count):
        thick = stats[i, cv2.CC_STAT_HEIGHT] if axis == 0 else stats[i, cv2.CC_STAT_WIDTH]
        keep[i] = thick <= limit
    return (keep[labels] * 255).astype(np.uint8)


def drop_text_columns(ink, xs, ys):
    """عمود وهمي: ضربات حروف وأرقام (ل، 1، حافة رقم) مصفوفة فوق بعض بعدة صفوف تبين كأنها خط عمودي،
    فينقص الرقم من طرفه («300010512345» ← «3000105123»). الخط الحقيقي يغطي صف كامل من حده لحده،
    والحروف تترك فراغ فوقها وتحتها. نحكم بس إذا باقي أعمدة الجدول خطوط متصلة (مو منقطة)."""
    if len(xs) < 4 or len(ys) < 3:
        return xs

    def best_row(x):
        band = (ink[:, max(0, x - 5):x + 6] > 0).any(axis=1)
        return max((band[a + 3:b - 2].mean() for a, b in zip(ys, ys[1:]) if b - a > 12), default=1.0)
    cover = [best_row(x) for x in xs]
    solid = sum(c >= .97 for c in cover)
    if solid < 3 or solid < .5 * len(xs):
        return xs
    return [x for i, (x, c) in enumerate(zip(xs, cover)) if i in (0, len(xs) - 1) or c >= .85]


def find_grids(gray, min_h=.09):
    height, width = gray.shape
    ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, width // 25), 1)))
    vertical = cv2.morphologyEx(ink, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(35, height // 35))))
    local_ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                                    cv2.THRESH_BINARY_INV, 31, 12)
    faint_h = cv2.morphologyEx(cv2.morphologyEx(local_ink, cv2.MORPH_CLOSE,
        np.ones((1, 15), np.uint8)), cv2.MORPH_OPEN,
        np.ones((1, max(40, width//25)), np.uint8))
    faint_v = cv2.morphologyEx(cv2.morphologyEx(local_ink, cv2.MORPH_CLOSE,
        np.ones((15, 1), np.uint8)), cv2.MORPH_OPEN,
        np.ones((max(35, height//35), 1), np.uint8))
    vertical |= faint_v
    # خطوط منقطة (حدود جداول كثير من الكتب): نصل النقاط، ونقبل الناتج فقط إن كان رفيعاً (الأسطر النصية تصير أشرطة عريضة)
    dotted_h = thin_rules(cv2.morphologyEx(cv2.morphologyEx(local_ink, cv2.MORPH_CLOSE, np.ones((1, 41), np.uint8)),
                                           cv2.MORPH_OPEN, np.ones((1, max(120, width // 12)), np.uint8)), axis=0)
    faint_h |= dotted_h
    closed_h = cv2.morphologyEx(local_ink, cv2.MORPH_CLOSE, np.ones((1, 41), np.uint8))
    closed_v = cv2.morphologyEx(local_ink, cv2.MORPH_CLOSE, np.ones((41, 1), np.uint8))
    mask = cv2.dilate(faint_h | vertical, np.ones((3, 3), np.uint8))
    grids = []
    rules_out = faint_h | vertical
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if w < width * .4 or h < height * min_h:
            continue
        cols = (vertical[y:y+h, x:x+w] > 0).sum(axis=0) >= h * .35
        # أعمدة منقطة: نفس فحص القمة الرفيعة
        vb = cv2.dilate((closed_v[y:y+h, x:x+w] > 0).astype(np.uint8), np.ones((1, 9), np.uint8)).mean(axis=0)
        if len(vb) > 40:
            left = np.r_[np.ones(14), vb[:-14]]
            right = np.r_[vb[14:], np.ones(14)]
            cols |= (vb >= .7) & (left < .35) & (right < .35)
        xs = [x + i for i in clusters(np.flatnonzero(cols))]
        strong_rows = (horizontal[y:y+h, x:x+w] > 0).sum(axis=1) >= w * .22
        faint_rows = (faint_h[y:y+h, x:x+w] > 0).sum(axis=1) >= w * .70
        # خط منقط: قمة رفيعة في تغطية الصف بعد وصل النقاط، وما فوقها وتحتها بقليل شبه فارغ
        # (الخط قد يميل قليلاً فيتوزع على عدة صفوف: نجمع شريطاً من 9 صفوف)
        band = cv2.dilate((closed_h[y:y+h, x:x+w] > 0).astype(np.uint8), np.ones((9, 1), np.uint8))
        cov = band.mean(axis=1)
        if len(cov) > 40:
            up = np.r_[np.ones(14), cov[:-14]]
            down = np.r_[cov[14:], np.ones(14)]
            peak = (cov >= .88) & (up < .7) & (down < .7)
            # منقط حقيقي = نقاط قصيرة كثيرة منتظمة؛ سطر نص = ضربات طويلة متفاوتة
            for r in np.flatnonzero(peak):
                row = (local_ink[y + max(0, r - 6):y + r + 7, x:x + w] > 0).any(axis=0).astype(np.int8)
                edges = np.flatnonzero(np.diff(np.r_[0, row, 0]))
                runs = edges[1::2] - edges[0::2]
                if len(runs) < w / 40 or np.median(runs) > 10:
                    peak[r] = False
            faint_rows |= peak
        ys = [y + i for i in clusters(np.flatnonzero(strong_rows | faint_rows))]
        # Text strokes can bridge the dotted-rule detector and split a line of type.
        # Drop the weaker neighbour only when two boundaries enclose a very thin strip.
        if len(ys) >= 5:
            typical = np.median(np.diff(ys))
            solid = horizontal[:, x:x+w]
            strength = {yy: np.any(solid[max(0,yy-4):yy+5] > 0, axis=0).mean() for yy in ys}
            discard = set()
            for a,b in zip(ys,ys[1:]):
                if b-a >= typical*.46 or a==ys[0] or b==ys[-1]: continue
                weak,strong = sorted((a,b),key=strength.get)
                if strength[weak]<.45 and strength[strong]>strength[weak]+.30:
                    discard.add(weak)
                else:
                    weak,strong=sorted((a,b),key=lambda yy: cov[yy-y])
                    if strength[weak]<.1 and cov[strong-y]>.97 and cov[strong-y]-cov[weak-y]>.06:
                        discard.add(weak)
            ys = [yy for yy in ys if yy not in discard]
        if len(xs)>=3 and len(ys)>=4:
            # A dotted divider can be fainter than the text baseline beside it.
            # Locate the band of small ink components across the entire table.
            roi=(gray[y:y+h,x:x+w]<180).astype(np.uint8)
            components=cc_stats(roi)[2][1:]
            dots=components[(components[:,2]>=2)&(components[:,2]<=12)&
                            (components[:,3]<=6)&(components[:,4]>2)]
            centers=dots[:,1]+dots[:,3]*.5
            density=np.convolve(np.bincount(centers.astype(int),minlength=h),np.ones(11),mode="same")
            for i in range(1,len(ys)-1):
                old=ys[i]-y
                radius=int(min(35,(ys[i]-ys[i-1])*.35,(ys[i+1]-ys[i])*.35))
                if radius<3: continue
                lo=max(0,old-radius)
                peak=lo+int(np.argmax(density[lo:old+radius+1]))
                if density[peak]<w/14 or density[peak]<1.18*max(1,density[old]): continue
                band=dots[np.abs(centers-peak)<=6]
                occupied=np.unique(np.minimum(19,band[:,0]*20//w))
                if len(occupied)>=18: ys[i]=y+peak
        xs = drop_text_columns(local_ink, xs, ys)
        if len(xs) >= 3 and len(ys) >= 4:
            # Require a closed grid, not prose with occasional long rules.
            # (0.85 لا 0.9: في الجداول المصوّرة يدخل في الإطار عمود مكتوب باليد أو ظل الحافة،
            #  فتغطي الخطوط 89% منه فيُرفض جدول حقيقي — مثل جداول الكميات الممسوحة بالجوال)
            if xs[-1] - xs[0] > w * .85 and ys[-1] - ys[0] > h * .85:
                grids.append((xs, ys))
                # الخطوط المنقطة الموصولة تُضاف لقناع الحدود (حتى لا تُعد الخلايا مدمجة)
                for yy in ys:
                    rules_out[max(0, yy - 6):yy + 7, x:x + w] |= closed_h[max(0, yy - 6):yy + 7, x:x + w]
                for xx in xs:
                    rules_out[y:y + h, max(0, xx - 6):xx + 7] |= closed_v[y:y + h, max(0, xx - 6):xx + 7]
    return sorted(grids, key=lambda g: g[1][0]), rules_out


def ocr_observation(gray, cache: Path, psm=6, language='ara+eng'):
    # Identical cells can be submitted concurrently. Serialize their cache writes.
    stripe = hashlib.sha256(gray.tobytes()).digest()[0]
    with OCR_LOCKS[stripe]:
        return _ocr_observation(gray, cache, psm, language)


def _ocr_observation(gray, cache: Path, psm=6, language='ara+eng'):
    """Content-addressed cache includes OCR mode and languages."""
    if gray.size == 0:
        return {'text': '', 'confidence': None, 'words': []}
    cache.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(gray.tobytes() + str(gray.shape).encode()
                         + f'{language}:{psm}:{MODEL_KEY}'.encode()
                         + engine_identity().encode()).hexdigest()
    cached = cache / (key + '.observation.json')
    if cached.exists():
        return json.loads(cached.read_text(encoding='utf-8'))
    turn.give_way()                                  # نسخ المستخدم يمشي قبل قراءة الخلفية
    exe = os.environ.get('MHMD_TESSERACT_PATH') or shutil.which('tesseract')
    if not exe:
        raise RuntimeError('Tesseract is required for table regions')
    if any(not (TESSDATA / (lang+'.traineddata')).exists() for lang in language.split('+')):
        raise RuntimeError('Bundled language models are missing from tessdata')
    padded = cv2.copyMakeBorder(gray, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
    res = tess_api.recognize(
        padded, TESSDATA, lang=language, psm=psm, dpi=None,
        preserve_interword_spaces=False, want_text=True, exe_path=exe,
    )
    if res is not None:
        words = []
        for row in csv.DictReader(io.StringIO(res['tsv']), delimiter='\t', quoting=csv.QUOTE_NONE):
            if row['level'] == '5' and row['text'].strip() and float(row['conf']) >= 0:
                words.append({'text': row['text'], 'confidence': float(row['conf'])})
        weight = sum(len(w['text']) for w in words)
        confidence = sum(w['confidence'] * len(w['text']) for w in words) / weight if weight else None
        observation = {'text': res['text'], 'confidence': confidence, 'words': words}
        cached.write_text(json.dumps(observation, ensure_ascii=False), encoding='utf-8')
        return observation
    png = cache / (key + '.png')
    if not cv2.imwrite(str(png), padded):
        raise RuntimeError('Cannot write OCR crop')
    try:
        result = subprocess.run([exe, str(png), str(cache/key), '--tessdata-dir', str(TESSDATA), '-l', language,
                                 '--psm', str(psm), '-c', 'tessedit_create_txt=1',
                                 '-c', 'tessedit_create_tsv=1'], capture_output=True,
                                encoding='utf-8', errors='replace',
                                env={**os.environ, 'OMP_THREAD_LIMIT': '1'}, timeout=180,
                                creationflags=NO_WINDOW)
        if result.returncode:
            raise RuntimeError(result.stderr[-1000:])
        words = []
        for row in csv.DictReader(io.StringIO((cache/(key+'.tsv')).read_text(encoding='utf-8')),
                                  delimiter='\t', quoting=csv.QUOTE_NONE):
            if row['level'] == '5' and row['text'].strip() and float(row['conf']) >= 0:
                words.append({'text':row['text'], 'confidence':float(row['conf'])})
        weight = sum(len(w['text']) for w in words)
        confidence = sum(w['confidence']*len(w['text']) for w in words)/weight if weight else None
        observation = {'text':(cache/(key+'.txt')).read_text(encoding='utf-8'),
                       'confidence':confidence, 'words':words}
        cached.write_text(json.dumps(observation, ensure_ascii=False), encoding='utf-8')
        return observation
    finally:
        for suffix in ('.png', '.txt', '.tsv'):
            (cache/(key+suffix)).unlink(missing_ok=True)


def ocr_crop(gray, cache: Path, psm=6, language='ara+eng'):
    return ocr_observation(gray, cache, psm, language)['text']


def normalize_observed_text(text):
    # Formatting only: require all three observed letters, never invent a suffix.
    text = re.sub(r'ذ\s*\.\s*م\s*\.\s*م(?:\s*\.)?', 'ذ.م.م', text)
    return re.sub(r'(?<!\d)[%٪]\s*(\d+(?:\.\d+)?)', r'\1%', text)


def isolated_dash(crop):
    """Only an isolated short horizontal mark well inside the cell qualifies."""
    if crop is None or crop.size == 0 or min(crop.shape[:2]) < 3:
        return False
    ink = cv2.threshold(crop,0,255,cv2.THRESH_BINARY_INV+cv2.THRESH_OTSU)[1]
    count,_,stats,_ = cc_stats(ink)
    components = [s for s in stats[1:] if s[cv2.CC_STAT_AREA] > 2]
    if len(components) != 1:
        return False
    x,y,w,h,area = map(int,components[0])
    height,width = crop.shape
    return (w >= max(6,1.8*h) and h <= min(8,height*.12)
            and w <= width*.3 and area/(w*h) >= .6
            and width*.15 < x+w/2 < width*.85
            and height*.15 < y+h/2 < height*.85)


def candidate_score(candidate, candidates, expected, arabic):
    text = candidate['text']
    lines = sum(bool(line.strip()) for line in text.splitlines())
    normalized = ' '.join(text.split())
    confidence = candidate.get('confidence')
    confidence = confidence if confidence is not None else 0
    word_confidences = sorted(w['confidence'] for w in candidate.get('words',[])
                              if any(ch.isalnum() for ch in w['text']))
    # A short corrupt word must not disappear inside a long high-confidence name.
    weakest = word_confidences[0] if word_confidences else confidence
    confidence = .7*confidence + .3*weakest
    alternatives = [' '.join(c['text'].split()) for c in candidates if c is not candidate and c['text'].strip()]
    agreement = sum(SequenceMatcher(None,normalized,s).ratio() for s in alternatives)/max(1,len(alternatives))
    letters = sum(ch.isalpha() for ch in text)
    script_text = re.sub(r'\([A-Za-z]\)', '', text)
    foreign = len(re.findall(r'[A-Za-z]' if arabic else r'[\u0621-\u064a]', script_text))
    noise = 15*foreign/max(1,letters)
    if arabic:
        noise += min(16,8*sum(w['confidence'] < 60 and bool(re.search(r'[A-Za-z]',w['text']))
                             and not re.fullmatch(r'\([A-Za-z]\)',w['text'])
                             for w in candidate.get('words',[])))
    # Complete image lines first. Length alone never increases the quality score.
    return (min(lines,max(1,expected)), confidence + 12*agreement - noise)


def ocr_cell(crop, cache):
    """قراءة خلية. خلية فاضية أو صغيرة جداً لا تكسر تحويل الملف كله، والخطأ في خلية
    واحدة يجعلها «للمراجعة» (مظللة) بدل إيقاف التحويل."""
    if crop is None or crop.size == 0 or min(crop.shape[:2]) < 3:
        return dict(text="", numeric=False, issues=[], expected_lines=0, candidates=[])
    try:
        return _ocr_cell(crop, cache)
    except (cv2.error, ValueError, IndexError, ZeroDivisionError):
        return dict(text="", numeric=False, issues=["unreadable_cell"], expected_lines=0, candidates=[])


def _ocr_cell(crop, cache):
    if isolated_dash(crop):
        return {'text':'-', 'numeric':False, 'issues':[], 'expected_lines':0,
                'candidates':[{'method':'isolated-horizontal-mark','text':'-'}]}
    # Ignore scanner specks and thin remnants attached to the cell perimeter.
    if crop.size:
        mask = (crop < 175).astype(np.uint8)
        h,w = mask.shape
        _,_,components,_ = cc_stats(mask)
        visible = False
        for x,y,cw,ch,area in components[1:]:
            if area < 6: continue
            border = (x<5 or y<5 or x+cw>w-5 or y+ch>h-5)
            if border and ((cw>ch*6 and ch<10) or (ch>cw*6 and cw<10)): continue
            visible = True
            break
        if not visible:
            return dict(text="",numeric=False,issues=[],expected_lines=0,candidates=[])
    original = ocr_crop(crop, cache).strip()
    tight = trim_borders(crop)
    expected = image_line_count(tight)
    candidates = [{'method': 'raw-block', 'text': original}]
    issues = []
    # Numeric retries read observed pixels; they never insert a decimal point.
    numeric_like = bool(re.search(r'\d', original) and
                        not re.search(r'[A-Za-z\u0621-\u064a]{3}', original))
    if numeric_like and crop.shape[1]>8*crop.shape[0]:
        smaller=cv2.resize(crop,None,fx=.8,fy=.8,interpolation=cv2.INTER_CUBIC)
        probe=ocr_observation(smaller,cache,6,"ara")
        if (probe["confidence"] or 0)>76 and len(re.findall(r"[ء-ي]",probe["text"]))>=18:
            numeric_like=False
    if numeric_like and expected <= 1 and len(original) <= 14:
        # «%105.25» تنقرا «9105.25»: علامة % تنعرف من شكلها والرقم ينقرا لحاله
        import scan_extract
        word = {'t': re.sub(r'\s+', '', original), 'c': 0, 'x0': 0, 'y0': 0, 'x1': tight.shape[1], 'y1': tight.shape[0]}
        framed = cv2.copyMakeBorder(tight, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
        word = {**word, 'x0': 12, 'y0': 12, 'x1': word['x1'] + 12, 'y1': word['y1'] + 12}
        line = {'words': [word]}
        unsure = scan_extract.fix_percent(framed, line, cache)
        if line['words'][0].get('ltr'):
            text = line['words'][0]['t']
            return {'text': text, 'numeric': True, 'issues': [], 'expected_lines': expected,
                    'candidates': candidates + [{'method': 'percent-shape', 'text': text}]}
        if unsure:
            issues.append('numeric_disagreement')
    if numeric_like:
        binary = cv2.threshold(tight, 0, 255, cv2.THRESH_BINARY+cv2.THRESH_OTSU)[1]
        spans = image_line_ranges(tight)
        if len(spans) > 1:
            # A long amount wrapped onto two lines inside a narrow cell: read each image
            # line on its own and join the pieces. Digits are never invented.
            for name, image in [('gray-wrapped', tight), ('binary-wrapped', binary)]:
                parts = [ocr_crop(cv2.resize(image[max(0,a-3):b+3, :], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC),
                                  cache, 7, 'eng').strip() for a, b in spans]
                if all(re.fullmatch(r'[\d.,%+\-]+', part) for part in parts):
                    candidates.append({'method': name, 'text': ''.join(parts)})
            candidates[0]['text'] = ''.join(original.split()) if re.fullmatch(r'[\d.,%+\-\s]+', original) else original
        else:
            large = cv2.resize(tight, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
            for name, image in [('gray-number', tight), ('binary-number', binary), ('large-number', large)]:
                candidates.append({'method': name, 'text': ocr_crop(image, cache, 7, 'eng').strip()})
        valid = [c['text'] for c in candidates if NUMBER.fullmatch(c['text'])]
        if valid:
            text, votes = Counter(valid).most_common(1)[0]
            if len(set(valid)) > 1:
                issues.append('numeric_disagreement')
            if votes < 2:
                issues.append('single_numeric_reading')
        else:
            text = original
            issues.append('invalid_numeric_format')
    else:
        def add(method, image, psm=6, language='ara+eng'):
            obs = ocr_observation(image,cache,psm,language)
            candidate = {'method':method, 'text':normalize_observed_text(obs['text'].strip()),
                         'raw_text':obs['text'].strip(),
                         'confidence':obs['confidence'], 'words':obs['words']}
            candidates.append(candidate)
            return candidate
        original_info = ocr_observation(crop,cache)
        candidates[0].update(confidence=original_info['confidence'], words=original_info['words'])
        candidates[0]['raw_text'] = original
        candidates[0]['text'] = normalize_observed_text(original)
        add('tight-block',tight)
        if expected:
            # Arabic-only reading first: mixed-language OCR turns short Arabic headers into Latin noise.
            add('ara-block',tight,6,'ara')
        evidence_text = ' '.join(c['text'] for c in candidates)
        arabic_letters = len(re.findall(r'[\u0621-\u064a]',evidence_text))
        latin_letters = len(re.findall(r'[A-Za-z]',evidence_text))
        arabic = arabic_letters >= latin_letters or not evidence_text.strip()
        ara_only = next((c for c in candidates if c['method'] == 'ara-block'), None)
        if ara_only and len(re.findall(r'[\u0621-\u064a]', ara_only['text'])) >= 1 and (ara_only.get('confidence') or 0) >= 50:
            arabic = True
        language = 'ara' if arabic else 'eng'
        if expected:
            add('script-block',tight,6,language)
        def select():
            pool = candidates
            if arabic:
                # A reading with no Arabic letter and no digit cannot win in an Arabic cell.
                with_arabic = [c for c in candidates if re.search(r'[\u0621-\u064a\d]', c['text'])]
                pool = with_arabic or candidates
            return max(pool,key=lambda c:candidate_score(c,candidates,expected,arabic))
        chosen = select()
        # Mixed-script OCR is unreliable for small Arabic headers and suffixes.
        # Read the same pixels with independent preprocessing, even if no line is missing.
        if expected and (arabic or (chosen.get('confidence') or 0) < 75):
            binary = cv2.threshold(tight,0,255,cv2.THRESH_BINARY+cv2.THRESH_OTSU)[1]
            add('binary-block',binary,6,language)
            reduced = cv2.resize(tight,(max(1,round(tight.shape[1]*.5)),
                                       max(1,round(tight.shape[0]*.5))),interpolation=cv2.INTER_CUBIC)
            add('reduced-block',reduced,6,language)
            adaptive = cv2.adaptiveThreshold(tight,255,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                             cv2.THRESH_BINARY,31,13)
            add('adaptive-block',adaptive,6,language)
            chosen = select()
        if expected and (sum(bool(l.strip()) for l in chosen['text'].splitlines()) < expected
                         or (chosen.get('confidence') or 0) < 65
                         or any(w['confidence'] < 45 for w in chosen.get('words',[]))):
            line_text,line_readings = ocr_text_lines(tight,cache,arabic)
            # Per-line confidence is measured from the same OCR call as its text.
            words = []
            for (y0,y1),line_evidence in zip(image_line_ranges(tight),line_readings):
                attempt = line_evidence['attempts'][-1]
                line = tight[max(0,y0-3):min(tight.shape[0],y1+3),:]
                words.extend(ocr_observation(line,cache,attempt['psm'],attempt['language'])['words'])
            weight = sum(len(w['text']) for w in words)
            confidence = sum(w['confidence']*len(w['text']) for w in words)/weight if weight else None
            candidates.append({'method':'image-lines','text':normalize_observed_text(line_text),
                               'confidence':confidence,'words':words,'line_readings':line_readings})
            chosen = select()
        if crop.shape[1] > 8*crop.shape[0]:
            # Preserve the untrimmed band: a short second line may occupy only the centre.
            for factor in (.65,.8):
                image=cv2.resize(crop,None,fx=factor,fy=factor,interpolation=cv2.INTER_CUBIC)
                add(f'wide-arabic-{factor}',image,6,'ara')
            chosen=select() if arabic else chosen
            strong=[v for v in candidates if v['method'].startswith('wide-arabic')
                    and (v.get('confidence') or 0)>=86 and len(re.findall(r'[ء-ي]',v['text']))>=18 and len(v['text'].split())>=5]
            if strong:
                best=max(strong,key=lambda v: candidate_score(v,candidates,expected,arabic))
                if (len(re.findall('[ء-ي]',best['text']))>1.25*len(re.findall('[ء-ي]',chosen['text']))
                    or (best.get('confidence') or 0)>(chosen.get('confidence') or 0)+7):
                    chosen=best
            if strong:
                spans=image_line_ranges(crop)
                if 1<len(spans)<=4:
                    fragments=[]
                    for top,bottom in spans:
                        band=crop[max(top-4,0):min(bottom+4,crop.shape[0]),:]
                        band=trim_borders(band)
                        if min(band.shape)<4: break
                        fragments.append(ocr_observation(band,cache,7,'ara'))
                    if len(fragments)==len(spans) and all((f['confidence'] or 0)>=78 for f in fragments):
                        full='\n'.join(f['text'].strip() for f in fragments)
                        present=' '.join(chosen['text'].split())
                        joined=' '.join(full.split())
                        if (len(joined)>len(present)+4 and len(present)>0
                            and SequenceMatcher(None,present,joined).ratio()>.78):
                            chosen={**chosen,'text':full,'method':'separate-lines'}
        text = chosen['text']
        if arabic and len(text.split())>=5:
            # Vote only on aligned Arabic tokens; retain line breaks and number strings.
            words=text.split()
            votes=[Counter() for word in words]
            for candidate in candidates:
                if candidate['method']=='script-block': continue  # repeats the Arabic-only reading
                other=candidate['text'].split()
                matches=SequenceMatcher(None,words,other,autojunk=False)
                for tag,a,b,c,d in matches.get_opcodes():
                    if tag not in ('equal','replace') or b-a!=d-c: continue
                    for i in range(b-a):
                        votes[a+i][other[c+i]]+=1
            parts=re.split(r'(\s+)',text); index=0
            for i,word in enumerate(parts):
                if not word or word.isspace(): continue
                tally=votes[index]; index+=1
                if not tally: continue
                winner,count=tally.most_common(1)[0]
                if (count>=3 and count>sum(tally.values())*.6 and re.fullmatch(r'[ء-ي]+',winner)
                    and re.fullmatch(r'[ء-ي]+',word) and SequenceMatcher(None,winner,word).ratio()>=.55):
                    parts[i]=winner
            text=''.join(parts)
        if expected and sum(bool(l.strip()) for l in text.splitlines()) < expected:
            issues.append('possible_missing_lines')
        if chosen['method'] == 'image-lines':
            issues.append('line_ocr_recovered_text')
        elif chosen['method'] in ('reduced-block','adaptive-block'):
            issues.append('transformed_ocr_recovered_text')
        distinct = {' '.join(c['text'].split()) for c in candidates if c['text'].strip()}
        if len(distinct) > 1:
            issues.append('text_disagreement')
        if text and (chosen.get('confidence') or 0) < 65:
            issues.append('low_text_confidence')
    if not text.strip():
        ink = cv2.threshold(tight, 0, 255, cv2.THRESH_BINARY_INV+cv2.THRESH_OTSU)[1]
        points = cv2.findNonZero(ink)
        if points is not None:
            _, _, w, h = cv2.boundingRect(points)
            if w > 3*h and h < crop.shape[0]*.15:
                text = '-'
                issues = []
            elif expected:
                issues.append('unread_ink')
    return {'text': text, 'numeric': numeric_like, 'issues': sorted(set(issues)),
            'expected_lines': expected, 'candidates': candidates}


def render_table_page(page, page_no, cache, clean_line, prose_renderer, sidecar_text, debug_directory=None):
    pix = page.get_pixmap(dpi=300, colorspace=__import__('fitz').csGRAY)
    gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    grids, rules = find_grids(gray)
    if not grids:
        return '', []
    prose, unmapped = sidecar_regions(page, sidecar_text, grids, pix.height/page.rect.height)
    cache.mkdir(parents=True, exist_ok=True)
    clean = gray.copy()
    # Keep glyph pixels intact. Crop inside each cell instead of erasing rules:
    # morphological rule masks can also contain strokes of digits or letters.
    out = [f'## الصفحة {page_no}', '',
           '> استخراج تجريبي لجداول ذات حدود؛ راجع الأرقام مع المصدر. ترتيب الأعمدة مطابق لمواقعها من اليسار إلى اليمين، والخلايا المدمجة موزعة على شبكة ثابتة.', '']
    summary = []
    previous = 0
    for table_index, (xs, ys) in enumerate(grids, 1):
        # Prose is OCRed as a region in logical order, never sorted by x.
        if ys[0] > previous + 15:
            text = prose[table_index-1]
            body = prose_renderer(text, page_no).split('\n\n', 1)[-1].strip()
            if body:
                out += [body, '']
        rows, columns = len(ys)-1, len(xs)-1
        parents = list(range(rows*columns))
        def root(i):
            while parents[i] != i:
                parents[i] = parents[parents[i]]
                i = parents[i]
            return i
        def merge(a, b):
            parents[root(b)] = root(a)
        for row in range(rows):
            for col in range(columns):
                if col+1 < columns:
                    strip = rules[ys[row]+5:ys[row+1]-5, xs[col+1]-3:xs[col+1]+4]
                    if strip.size and (strip > 0).any(axis=1).mean() < .5:
                        merge(row*columns+col, row*columns+col+1)
                if row+1 < rows:
                    strip = rules[ys[row+1]-3:ys[row+1]+4, xs[col]+5:xs[col+1]-5]
                    if strip.size and (strip > 0).any(axis=0).mean() < .5:
                        merge(row*columns+col, (row+1)*columns+col)
        groups = {}
        for i in range(rows*columns):
            groups.setdefault(root(i), []).append(i)
        anchors, jobs = [], []
        for slots in groups.values():
            rr, cc = [i//columns for i in slots], [i%columns for i in slots]
            if len(slots) != (max(rr)-min(rr)+1)*(max(cc)-min(cc)+1):
                raise RuntimeError('Ambiguous non-rectangular merged cell')
            anchors.append(min(slots))
            jobs.append(clean[ys[min(rr)]+6:ys[max(rr)+1]-6,
                              xs[min(cc)]+6:xs[max(cc)+1]-6])
        with ThreadPoolExecutor(max_workers=4) as pool:
            recognized = list(pool.map(lambda crop: ocr_cell(crop, cache), jobs))
        texts = ['']*(rows*columns)
        results = dict(zip(anchors, recognized))
        # Infer only a column's observed formatting, never the numeric value.
        for col in range(columns):
            entries = [r for anchor,r in results.items() if anchor % columns == col
                       and r['numeric'] and NUMBER.fullmatch(r['text'])]
            formats = Counter(len(r['text'].split('.')[-1]) if '.' in r['text'] else 0 for r in entries)
            if len(entries) >= 3:
                digits, count = formats.most_common(1)[0]
                if digits and count / len(entries) >= .6:
                    for result in entries:
                        actual = len(result['text'].split('.')[-1]) if '.' in result['text'] else 0
                        if actual != digits:
                            result['issues'].append('numeric_column_format_outlier')
        reviews = []
        crops_by_anchor = dict(zip(anchors,jobs))
        for anchor, result in results.items():
            text = result['text']
            if result['issues']:
                record = {'row':anchor//columns+1, 'column':anchor%columns+1,
                    'selected_text':text, 'issues':result['issues'],
                    'expected_image_lines':result['expected_lines'],
                    'readings':result['candidates']}
                if debug_directory is not None and not result['numeric']:
                    debug_directory.mkdir(parents=True, exist_ok=True)
                    image_name = f'p{page_no}_t{table_index}_r{anchor//columns+1}_c{anchor%columns+1}.png'
                    if not cv2.imwrite(str(debug_directory/image_name), crops_by_anchor[anchor]):
                        raise RuntimeError('Cannot save diagnostic cell image')
                    record['crop_image'] = str(Path(debug_directory.name)/image_name)
                reviews.append(record)
                text = text + ' ⚠' if text else '⚠'
            texts[anchor] = text
        out += ['| ' + ' | '.join(f'عمود {i+1}' for i in range(columns)) + ' |',
                '| ' + ' | '.join(['---']*columns) + ' |']
        for start in range(0, len(texts), columns):
            cells = []
            for text in texts[start:start+columns]:
                lines = [normalize_observed_text(clean_line(line)) for line in text.splitlines() if line.strip()]
                cells.append('<br>'.join(lines).replace('|', '&#124;'))
            out.append('| ' + ' | '.join(cells) + ' |')
        summary.append({'rows': len(ys)-1, 'columns': columns,
                        'table_index': table_index,
                        'cell_reviews': reviews,
                        'merged_cells': [slots for slots in groups.values() if len(slots)>1],
                        'bbox_pixels': [xs[0], ys[0], xs[-1], ys[-1]],
                        'review_required': True})
        out.append('')
        if reviews:
            out += [f'> ⚠ {len(reviews)} خلية تحتاج مراجعة؛ التفاصيل في ملف review.json المصاحب.', '']
        previous = ys[-1]+5
    if previous < gray.shape[0]-15:
        text = prose[-1]
        body = prose_renderer(text, page_no).split('\n\n', 1)[-1].strip()
        if body:
            out += [body, '']
    if unmapped:
        out += ['### نص إضافي يحتاج مراجعة موضعه', '',
                prose_renderer('\n'.join(unmapped), page_no).split('\n\n',1)[-1].strip(), '']
        summary[0]['unmapped_sidecar_lines'] = unmapped
    return '\n'.join(out).strip()+'\n', summary
