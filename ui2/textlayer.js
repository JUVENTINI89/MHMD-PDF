/* 2.8.6: صفحة السكانر تتحدد فوراً: الطبقة المؤقتة (data-scan) فيها أماكن الكلمات بدون نصها، والنسخ يقرأ
   المحدد بس. لما تخلص قراءة الصفحة بالخلفية تنبدل الطبقة والتحديد يبقى مكانه. */
/* MHMD — تحديد النص ونسخه في وضع القراءة (طبقة نص شفافة فوق صورة الصفحة، مثل Acrobat).
   صفحات السكانر تنقرى تلقائياً بالخلفية (الظاهرة أولاً) عشان التحديد يكون جاهز بدون انتظار.
   بعد التحديد: نسخ، ترجمة، بحث. */
"use strict";

const TL = { cache: new Map(), loading: new Set(), queue: [], busy: false, real: new Map(), after: [] };
const tlKey = p => `${S.docId}|${p.uid}|${p.v}|${p.rot || 0}`;

function textLayerOn() { return hasDoc() && S.view === "doc" && S.mode === "read"; }

/* الصفحات الظاهرة (والقريبة منها) فقط */
function ensureTextLayers() {
  if (!textLayerOn()) { document.querySelectorAll(".tlayer").forEach(x => x.remove()); return; }
  const desk = $("desk"), near = Math.max(400, desk.clientHeight), top = desk.scrollTop - near, bottom = desk.scrollTop + desk.clientHeight + near;
  const seen = el => el.offsetTop + el.offsetHeight >= desk.scrollTop && el.offsetTop <= desk.scrollTop + desk.clientHeight;
  // الظاهرة على الشاشة أولاً، واللي قبلها وبعدها تتجهز بعد ما تخلص
  const list = [...$("pages").querySelectorAll(".page")].filter(el => el.offsetTop + el.offsetHeight >= top && el.offsetTop <= bottom).sort((a, b) => seen(b) - seen(a));
  for (const el of list) {
    const p = S.ws.pages.find(x => x.uid === el.dataset.uid); if (!p) continue;
    const key = tlKey(p), have = el.querySelector(".tlayer");
    if (have && have.dataset.key === key && Math.abs(+have.dataset.w - el.clientWidth) < 2) continue;
    if (TL.cache.has(key)) buildTextLayer(el, p, TL.cache.get(key), key);
    else if (!TL.real.has(key)) { if (seen(el) || !TL.real.size) TL.real.set(key, firstLayer(p, key)); else TL.more = true; }
    else if (have) have.remove(), TL.quick && TL.quick.key === key && buildTextLayer(el, p, TL.quick.d, key);
  }
}
/* أول مرة: أماكن الكلمات فوراً (أي ملف)، وبعدها النص نفسه يحل مكانها. فالضغطتين والسحب يشتغلون من أول لحظة. */
async function firstLayer(p, key) {
  try {
    try {
      const q = await post("/api/ws/text_layer", { uid: p.uid, quick: true });
      if (q.lines.length && tlKey(p) === key && !TL.cache.has(key)) { TL.quick = { key, d: q }; buildTextLayer(pageEl(p.uid), p, q, key); }
    } catch (e) { /* النص نفسه جاي */ }
    const d = await loadTextLayer(p, false);
    if (!d) return;
    await dragOver();
    if (tlKey(p) !== key) return;
    const now = pageEl(p.uid)?.querySelector(".tlayer[data-quick]");
    if (d.scan && now && now.dataset.key === key) delete now.dataset.quick;      // سكانر: نفس الأماكن، ما في داعي تنبني من جديد
    else if (!TL.cache.has(key) || !d.scan) buildTextLayer(pageEl(p.uid), p, d, key);
    if (d.scan) queueOcr(p);
  } finally { TL.real.delete(key); if (TL.more && !TL.real.size) { TL.more = false; setTimeout(ensureTextLayers, 0); } }
}
/* المستخدم يسحب الحين: ما نبدل الطبقة تحت يده */
async function dragOver() {
  while (TL.down || Date.now() - (TL.press || 0) < 450) {      // بين الضغطتين بعد
    if (TL.down) await new Promise(ok => TL.after.push(ok)); else await new Promise(ok => setTimeout(ok, 120));
  }
}
/* ضغطتين قبل ما تجهز الطبقة: الكلمة اللي تحت الماوس تتحدد أول ما تجهز */
function selectWordAt(uid, pt) {
  TL.want = { uid, pt, t: Date.now() };
  const el = pageEl(uid), layer = el && el.querySelector(".tlayer");
  if (layer) wantedWord(el, layer); else ensureTextLayers();
}
function wantedWord(el, layer) {
  const w = TL.want; if (!w || w.uid !== el.dataset.uid) return;
  if (Date.now() - w.t > 8000) { TL.want = null; return; }
  const [x, y] = w.pt, s = [...layer.querySelectorAll("span")].find(q => { const b = q._box; return x >= b[0] - .004 && x <= b[2] + .004 && y >= b[1] - .004 && y <= b[3] + .004; });
  if (!s) return;
  TL.want = null;
  const r = document.createRange(); r.selectNodeContents(s);
  const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
  if (S.settings.autoCopy !== false) copySelection();
}
/* قراءة صفحات السكانر بالخلفية، وحدة وحدة، الظاهرة على الشاشة أولاً */
function queueOcr(p, urgent) {
  const key = tlKey(p);
  if (TL.cache.has(key)) return;
  TL.queue = TL.queue.filter(x => x.key !== key);
  TL.queue[urgent ? "unshift" : "push"]({ key, uid: p.uid });
  runOcrQueue();
}
async function runOcrQueue() {
  if (TL.busy) return;
  TL.busy = true;
  try {
    while (TL.queue.length && textLayerOn()) {
      const job = TL.queue.shift();
      const p = S.ws.pages.find(x => x.uid === job.uid);
      if (!p || tlKey(p) !== job.key || TL.cache.has(job.key)) continue;
      const d = await loadTextLayer(p, true);
      if (d && tlKey(p) === job.key) {
        const el = pageEl(p.uid);
        await dragOver();
        if (el && tlKey(p) === job.key) buildTextLayer(pageEl(p.uid), p, d, job.key);
      }
    }
  } finally { TL.busy = false; }
}
async function loadTextLayer(p, ocr) {
  const key = tlKey(p), lk = key + (ocr ? "|ocr" : "");
  if (TL.loading.has(lk)) return null;
  TL.loading.add(lk);
  try {
    const d = await post("/api/ws/text_layer", { uid: p.uid, ocr });
    if (!d.scan || ocr) TL.cache.set(key, d);
    return d;
  } catch (e) { if (ocr) toast(e.message, true); return null; }
  finally { TL.loading.delete(lk); }
}
function buildTextLayer(el, p, d, key) {
  if (!el || !textLayerOn()) return;
  const keep = heldSelection(el);
  el.querySelectorAll(".tlayer").forEach(x => x.remove());
  const layer = document.createElement("div");
  layer.className = "tlayer"; layer.dataset.key = key; layer.dataset.w = el.clientWidth;
  if (d.scan) layer.dataset.scan = "1";
  if (d.quick) layer.dataset.quick = "1";
  const W = el.clientWidth, H = el.clientHeight, vertical = d.angle === 90 || d.angle === 270;
  const frag = document.createDocumentFragment();
  let li = 0, cell = "", doubt = 0;
  const put = (text, x0, y0, x1, y1) => {
    const bw = (x1 - x0) * W, bh = (y1 - y0) * H;
    const span = document.createElement("span");
    span.textContent = text;
    const w = vertical ? bh : bw, h = vertical ? bw : bh;
    span.style.cssText = `left:${(x0 + x1) / 2 * 100}%;top:${(y0 + y1) / 2 * 100}%;font-size:${Math.max(4, h * 0.82)}px;line-height:${h}px;height:${h}px`;
    span._box = [x0, y0, x1, y1];
    span.dataset.w = w; span.dataset.a = d.angle || 0; span.dataset.l = li;
    if (cell) span.dataset.c = cell;
    if (doubt) span.dataset.q = 1;
    frag.appendChild(span);
  };
  for (const l of d.lines) {
    const [x0, y0, x1, y1] = l.r;
    cell = l.c ? l.c.join(".") : ""; doubt = l.q;
    const words = l.t.split(" ");
    if (l.wb && l.wb.length === words.length && l.wb[0]) {
      // كل كلمة بمكانها الحقيقي (مع المسافة اللي بعدها)، فالتحديد يقع على الكلام نفسه
      const rtl = d.scan || (l.t.match(/[\u0600-\u06ff]/g) || []).length >= (l.t.match(/[A-Za-z]/g) || []).length;
      const groups = [];
      words.forEach((w, i) => { if (l.wb[i] || !groups.length) groups.push({ text: w, box: l.wb[i] || [x0, x1] }); else groups[groups.length - 1].text += " " + w; });
      groups.forEach((g, i) => {
        const next = groups[i + 1];
        let [a, b] = g.box;
        if (next) { if (rtl) a = Math.min(a, next.box[1]); else b = Math.max(b, next.box[0]); }
        put(next ? g.text + " " : g.text, a, y0, b, y1);
        frag.lastChild._box = [g.box[0], y0, g.box[1], y1];
      });
    } else if (!vertical && words.length > 1) {
      // ما وصلت أماكن الكلمات: نوزعها على عرض السطر بنسبة طولها، فالتحديد يبقى كلمة كلمة
      const rtl = (l.t.match(/[\u0600-\u06ff]/g) || []).length >= (l.t.match(/[A-Za-z]/g) || []).length;
      const size = words.map(w => textWidth(w) + textWidth(" ")), all = size.reduce((a, b) => a + b, 0) - textWidth(" ");
      let at = 0;
      words.forEach((w, i) => {
        const a = at / all, b = Math.min(1, (at + size[i]) / all), ink = Math.min(1, (at + textWidth(w)) / all); at += size[i];
        const X = f => rtl ? x1 - f * (x1 - x0) : x0 + f * (x1 - x0);
        put(i < words.length - 1 ? w + " " : w, Math.min(X(a), X(b)), y0, Math.max(X(a), X(b)), y1);
        frag.lastChild._box = [Math.min(X(a), X(ink)), y0, Math.max(X(a), X(ink)), y1];
      });
    } else {
      put(l.t, x0, y0, x1, y1);
      if (vertical) layer.dataset.turned = "1";
    }
    frag.appendChild(document.createElement("br"));
    li++;
  }
  layer.appendChild(frag);
  el.appendChild(layer);
  // كل سطر يتمدد/ينضغط ليطابق عرضه في الصورة (حتى يقع التحديد على الكلام نفسه)
  for (const span of layer.querySelectorAll("span")) {
    const natural = span.getBoundingClientRect().width || 1;
    const sx = (+span.dataset.w || natural) / natural;
    span.style.transform = `translate(-50%,-50%) rotate(${span.dataset.a}deg) scaleX(${sx.toFixed(4)})`;
  }
  if (keep) restoreSelection(layer, keep);
  wantedWord(el, layer);
}

let _tw;
function textWidth(s) { _tw = _tw || document.createElement("canvas").getContext("2d"); _tw.font = "20px Arial"; return _tw.measureText(s).width || 1; }

/* 2.8.9: التحديد يمشي على مكان الكلمة بالصفحة، مو على حساب المتصفح. المتصفح يحسب المؤشر على نص شفاف بخط غير
   خط الملف، وبالعربي يقلب البداية والنهاية ويضيع بالفراغ بين الأسطر. الحين: أقرب سطر للماوس، ثم أقرب كلمة فيه.
   ضغطة وسحب = كلمات كاملة، ضغطتين = كلمة، ثلاث = السطر، Shift = كمّل التحديد، Alt مع السحب = حرف حرف. */
const PICK = { on: false };
function pickModel(layer) {
  if (layer._rows) return layer._rows;
  const rows = new Map();
  for (const s of layer.querySelectorAll("span")) {
    const b = s._box, o = rows.get(s.dataset.l);
    if (o) { o.w.push(s); o.b = [Math.min(o.b[0], b[0]), Math.min(o.b[1], b[1]), Math.max(o.b[2], b[2]), Math.max(o.b[3], b[3])]; }
    else rows.set(s.dataset.l, { w: [s], b: [...b] });
  }
  return layer._rows = [...rows.values()];
}
/* أقرب كلمة لنقطة على الشاشة: { s: الكلمة، in: المؤشر فوقها } */
function pickWord(layer, cx, cy) {
  const r = layer.getBoundingClientRect(), x = cx - r.left, y = cy - r.top, W = r.width, H = r.height;
  const out = (v, a, b) => v < a ? a - v : v > b ? v - b : 0;
  let row = null, bd = Infinity;
  for (const o of pickModel(layer)) {
    const dy = out(y, o.b[1] * H, o.b[3] * H), dx = out(x, o.b[0] * W, o.b[2] * W);
    const d = dy * 4 + dx + Math.abs((o.b[1] + o.b[3]) / 2 * H - y) * .01;       // صندوقين متداخلين: الأقرب لوسطه
    if (d < bd) { bd = d; row = o; }
  }
  if (!row) return null;
  let s = null, best = Infinity;
  for (const w of row.w) { const d = out(x, w._box[0] * W, w._box[2] * W); if (d < best) { best = d; s = w; } }
  return { s, in: best <= 3 && out(y, s._box[1] * H, s._box[3] * H) <= 3 };
}
function pickLayerAt(cx, cy) {
  let best = null, bd = Infinity;
  for (const l of document.querySelectorAll("#pages .tlayer")) {
    const r = l.getBoundingClientRect(), d = Math.max(r.top - cy, 0, cy - r.bottom) * 4 + Math.max(r.left - cx, 0, cx - r.right);
    if (d < bd) { bd = d; best = l; }
  }
  return best;
}
/* الطبقة ممكن تنبدل (المؤقتة بالنص): نرجع لنفس الكلمة بمكانها */
function pickLive(s) {
  if (s.isConnected) return s;
  const layer = pageEl(PICK.uid)?.querySelector(".tlayer");
  return layer ? nearestSpan(layer, s._box) : null;
}
function pickRange(a, b) {
  if (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_PRECEDING) [a, b] = [b, a];
  const t = b.firstChild, sel = window.getSelection();
  const len = t.data.replace(/\s+$/, "").length;
  if (sel.anchorNode === a.firstChild && sel.anchorOffset === 0 && sel.focusNode === t && sel.focusOffset === len) return;
  sel.setBaseAndExtent(a.firstChild, 0, t, len);
}
function pickRow(s) { const o = pickModel(s.closest(".tlayer")).find(q => q.w.includes(s)); return [o.w[0], o.w[o.w.length - 1]]; }
function pickMove() {
  PICK.raf = 0;
  if (!PICK.on) return;
  const desk = $("desk"), d = desk.getBoundingClientRect(), { x, y } = PICK;
  // قرب الطرف: الصفحة تمشي مع السحب
  const push = y < d.top + 28 ? y - d.top - 28 : y > d.bottom - 28 ? y - d.bottom + 28 : 0;
  if (push && PICK.moved) { desk.scrollTop += Math.max(-40, Math.min(40, push * .6)); PICK.raf = requestAnimationFrame(pickMove); }
  if (!PICK.moved) return;
  const layer = pickLayerAt(x, y), hit = layer && pickWord(layer, x, y), a = pickLive(PICK.a);
  if (!hit || !a) return;
  if (!PICK.go) {            // بدا السحب من مكان فاضي: ما يتحدد شي لين يوصل كلمة
    if (!PICK.in && !hit.in && hit.s === a) return;
    PICK.go = true;
  }
  if (PICK.line) { const p = pickRow(a), q = pickRow(hit.s), back = p[0].compareDocumentPosition(q[0]) & Node.DOCUMENT_POSITION_PRECEDING; pickRange(back ? q[0] : p[0], back ? p[1] : q[1]); }
  else pickRange(a, hit.s);
}
$("pages").addEventListener("mousedown", e => {
  const layer = e.target.closest(".tlayer");
  if (!layer || e.button !== 0 || e.altKey || !textLayerOn() || layer.dataset.turned) return;
  const hit = pickWord(layer, e.clientX, e.clientY); if (!hit) return;
  e.preventDefault();                                   // تحديد المتصفح ما يشتغل
  if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur();
  const held = e.shiftKey && PICK.a && !window.getSelection().isCollapsed && pickLive(PICK.a);
  if (held) { PICK.in = PICK.go = true; }
  else { PICK.a = hit.s; PICK.in = hit.in; PICK.go = false; PICK.uid = layer.closest(".page").dataset.uid; }
  Object.assign(PICK, { on: true, moved: !!held, x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, line: e.detail >= 3 && hit.in });
  if (held) pickMove();
  else if (e.detail >= 2 && hit.in) { if (PICK.line) pickRange(...pickRow(hit.s)); else pickRange(hit.s, hit.s); }
});
window.addEventListener("pointermove", e => {
  if (!PICK.on) return;
  if (!(e.buttons & 1)) { PICK.on = false; return; }
  // كل مواقع الماوس الوسطى ما تهم: آخر مكان بس، مرة بكل رسمة شاشة
  PICK.x = e.clientX; PICK.y = e.clientY;
  if (!PICK.moved && Math.hypot(PICK.x - PICK.x0, PICK.y - PICK.y0) < 3) return;
  PICK.moved = true;
  if (!PICK.raf) PICK.raf = requestAnimationFrame(pickMove);
});
window.addEventListener("pointerup", e => {
  if (!PICK.on) return;
  PICK.x = e.clientX; PICK.y = e.clientY;
  if (PICK.raf) { cancelAnimationFrame(PICK.raf); }
  pickMove(); if (PICK.raf) cancelAnimationFrame(PICK.raf);
  PICK.on = false; PICK.raf = 0; PICK.up = PICK.moved ? e.timeStamp : -1;
}, true);
window.addEventListener("blur", () => { PICK.on = false; });

/* التحديد يبقى على نفس الكلام لما تنبدل الطبقة المؤقتة بطبقة النص المقروء */
function endSpan(node, off, last) {
  if (!node) return null;
  if (node.nodeType === 3) return node.parentElement.closest(".tlayer span");
  let n = node.childNodes[last ? off - 1 : off] || node;
  while (n && n.nodeType === 1 && n.tagName !== "SPAN") n = last ? n.previousSibling : n.nextSibling;
  return n && n.nodeType === 1 && n._box ? n : null;
}
function heldSelection(el) {
  const sel = window.getSelection(); if (!sel || sel.isCollapsed || !sel.rangeCount) return null;
  const r = sel.getRangeAt(0), old = el.querySelector(".tlayer"); if (!old) return null;
  const a = old.contains(r.startContainer) ? endSpan(r.startContainer, r.startOffset, false) : null;
  const b = old.contains(r.endContainer) ? endSpan(r.endContainer, r.endOffset, true) : null;
  if (!a && !b) return null;
  return { a: a && a._box, b: b && b._box, sn: r.startContainer, so: r.startOffset, en: r.endContainer, eo: r.endOffset };
}
function nearestSpan(layer, box) {
  const cx = (box[0] + box[2]) / 2, cy = (box[1] + box[3]) / 2; let best = null, bd = 1e9;
  for (const s of layer.querySelectorAll("span")) {
    const q = s._box, dx = Math.max(q[0] - cx, 0, cx - q[2]), dy = Math.max(q[1] - cy, 0, cy - q[3]);
    const dist = dy * 6 + dx + Math.abs((q[1] + q[3]) / 2 - cy) * .5;
    if (dist < bd) { bd = dist; best = s; }
  }
  return bd < .15 ? best : null;
}
function restoreSelection(layer, k) {
  try {
    const a = k.a && nearestSpan(layer, k.a), b = k.b && nearestSpan(layer, k.b);
    if ((k.a && !a) || (k.b && !b)) return;
    const r = document.createRange();
    if (a) r.setStart(a.firstChild, 0); else r.setStart(k.sn, k.so);
    if (b) r.setEnd(b.firstChild, b.firstChild.length); else r.setEnd(k.en, k.eo);
    const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
  } catch (e) { /* الصفحة الثانية من التحديد انشالت */ }
}

/* كلمات التحديد: من الطبقات الجاهزة نصها، ومن المؤقتة أماكنها (تنقرا الحين) */
function selLayers() {
  const sel = window.getSelection(); if (!sel || sel.isCollapsed || !sel.rangeCount) return [];
  const r = sel.getRangeAt(0);
  return [...document.querySelectorAll("#pages .tlayer")].filter(l => r.intersectsNode(l));
}
function selPending() { return selLayers().some(l => l.dataset.scan); }
async function selectionText() {
  // ملف رقمي نصه على وصول: ننتظره بدل ما نقرا الصورة
  for (const l of selLayers()) if (l.dataset.quick && TL.real.has(l.dataset.key)) await TL.real.get(l.dataset.key);
  if (!selPending()) return selectedText();
  const r = window.getSelection().getRangeAt(0), parts = [];
  for (const layer of selLayers()) {
    if (!layer.dataset.scan) { parts.push(layerText(layer, r).text); continue; }
    const spans = [...layer.querySelectorAll("span")].filter(s => {
      if (!r.intersectsNode(s)) return false;
      const w = document.createRange(); w.selectNodeContents(s);      // طرف التحديد لامس الكلمة بدون ما ياخذ منها شي
      return r.compareBoundaryPoints(Range.START_TO_END, w) > 0 && r.compareBoundaryPoints(Range.END_TO_START, w) < 0;
    });
    if (!spans.length) continue;
    const rows = new Map();
    for (const s of spans) {
      const q = s._box, o = rows.get(s.dataset.l);
      rows.set(s.dataset.l, o ? [Math.min(o[0], q[0]), Math.min(o[1], q[1]), Math.max(o[2], q[2]), Math.max(o[3], q[3])] : [...q]);
    }
    const d = await post("/api/ws/read_area", { uid: layer.closest(".page").dataset.uid, rows: [...rows.values()] });
    parts.push(d.text || "");
    if (d.review) TL.doubt = true;
  }
  return parts.join("\n").replace(/ +\n/g, "\n").trim();
}
/* نسخ التحديد: الجاهز فوراً، والسكانر بعد قراءة المحدد. آخر طلب هو اللي ينسخ. */
async function copySelection() {
  const turn = TL.turn = (TL.turn || 0) + 1, range = window.getSelection().rangeCount ? window.getSelection().getRangeAt(0) : null;
  TL.doubt = !!range && selLayers().some(l => !l.dataset.scan && !l.dataset.turned && layerText(l, range).doubt);
  const slow = setTimeout(() => { if (turn === TL.turn) toast("ينسخ…"); }, 500);
  try {
    const text = await selectionText();
    if (turn !== TL.turn) return;
    clearTimeout(slow);
    if (!text) return toast("ما لقيت نصاً في التحديد", true);
    await copyText(text);
    if (turn !== TL.turn) return;
    const what = text.length > 40 ? "النص المحدد" : "«" + text + "»";
    toast(TL.doubt ? `نُسخ ${what}. راجعه على الورقة، فيه كلام أو رقم مو واضح` : `نُسخ ${what}`, TL.doubt);
  } catch (e) { if (turn === TL.turn) toast(e.message || "تعذر النسخ", true); }
  finally { clearTimeout(slow); }
}

/* بداية السحب ونهايته: الصفحة اللي عليها الماوس تتقدم بالدور، والطبقة ما تنبدل وقت السحب */
$("pages").addEventListener("pointerdown", e => {
  const layer = e.target.closest(".tlayer"); if (!layer || e.button !== 0 || !textLayerOn()) return;
  TL.down = true; TL.press = Date.now();
  if (!layer.dataset.scan) return;
  const el = layer.closest(".page"), p = S.ws.pages.find(x => x.uid === el.dataset.uid);
  if (p) queueOcr(p, true);
});
function dragDone() { TL.down = false; const f = TL.after.splice(0); if (f.length) setTimeout(() => f.forEach(ok => ok()), 30); }
window.addEventListener("pointerup", dragDone);
window.addEventListener("pointercancel", dragDone);
window.addEventListener("blur", dragDone);

/* التحديد يلقط كلمات كاملة: خط الطبقة الشفافة مو نفس خط الملف، فأطراف السحب تطيح أحياناً بنص كلمة
   («والمستخدمين» تنسخ «دمين»). بعد السحب نوسّع الطرفين لحدود الكلمة. Alt مع السحب = بدون توسيع. */
const WORD_CH = /[^\s\u00a0،,.:;؛!?؟()\[\]«»"'\-–—/]/;
function snapToWords(sel) {
  if (!sel || sel.isCollapsed || !sel.rangeCount) return false;
  const r = sel.getRangeAt(0);
  const inLayer = n => { const e = n && (n.nodeType === 1 ? n : n.parentElement); return !!(e && e.closest && e.closest(".tlayer")); };
  if (!inLayer(r.startContainer) || !inLayer(r.endContainer)) return false;
  let sn = r.startContainer, so = r.startOffset, en = r.endContainer, eo = r.endOffset;
  if (sn.nodeType === 3) { const t = sn.data; while (so > 0 && WORD_CH.test(t[so - 1]) && WORD_CH.test(t[so] ?? " ")) so--; }
  if (en.nodeType === 3) { const t = en.data; while (eo < t.length && WORD_CH.test(t[eo]) && eo > 0 && WORD_CH.test(t[eo - 1])) eo++; }
  if (so === r.startOffset && eo === r.endOffset) return false;
  const nr = document.createRange();
  nr.setStart(sn, so); nr.setEnd(en, eo);
  sel.removeAllRanges(); sel.addRange(nr);
  return true;
}
document.addEventListener("pointerup", e => {
  if (e.button !== 0 || !textLayerOn() || !e.target.closest || !(e.target.closest("#pages") || PICK.up === e.timeStamp)) return;
  setTimeout(() => {
    if (!e.altKey) snapToWords(window.getSelection());
    if (S.settings.autoCopy !== false && selLayers().length && selectedText()) copySelection();
  }, 0);
});
/* Ctrl+C وكليك يمين: نفس النص المنظف (بدون مسافات زايدة آخر الأسطر) */
document.addEventListener("copy", e => {
  const text = selectedText();
  if (!text || !e.clipboardData) return;
  const host = window.getSelection().getRangeAt(0).commonAncestorContainer;
  const el = host.nodeType === 1 ? host : host.parentElement;
  if (!el || !el.closest || !el.closest(".tlayer")) return;
  e.preventDefault();
  if (selPending()) { copySelection(); return; }        // سكانر لسه ما انقرا: نقرأ المحدد وننسخه
  e.clipboardData.setData("text/plain", text);
});

/* 2.9.0: نص التحديد من الطبقة نفسها. خلايا الجدول بينها Tab والصف بسطر، فينلصق جدول بـ Excel وWord. */
function layerText(layer, r) {
  const w = document.createRange(); w.selectNodeContents(layer);
  if (layer.contains(r.startContainer)) w.setStart(r.startContainer, r.startOffset);
  if (layer.contains(r.endContainer)) w.setEnd(r.endContainer, r.endOffset);
  const at = document.createRange();
  let out = "", last = null, doubt = false;
  for (const s of layer.querySelectorAll("span")) {
    at.selectNodeContents(s);
    if (w.compareBoundaryPoints(Range.START_TO_END, at) <= 0 || w.compareBoundaryPoints(Range.END_TO_START, at) >= 0) continue;
    let t = s.textContent;
    if (s.contains(w.endContainer)) t = t.slice(0, w.endOffset);
    if (s.contains(w.startContainer)) t = t.slice(w.startOffset);
    if (!t) continue;
    if (last && last.dataset.l !== s.dataset.l) {
      const a = (last.dataset.c || "").split("."), b = (s.dataset.c || "").split(".");
      const row = a.length === 3 && b.length === 3 && a[0] === b[0] && a[1] === b[1];
      out = out.replace(/[ ]+$/, "") + (!row ? "\n" : a[2] === b[2] ? " " : "\t".repeat(Math.max(1, b[2] - a[2])));
    }
    out += t; last = s; doubt = doubt || !!s.dataset.q;
  }
  return { text: out, doubt };
}

/* شريط صغير فوق التحديد */
function selectedText() {
  const sel = window.getSelection();
  if (!sel || sel.isCollapsed || !sel.rangeCount) return "";
  const node = sel.getRangeAt(0).commonAncestorContainer;
  const host = (node.nodeType === 1 ? node : node.parentElement);
  if (!host || !host.closest || !(host.closest(".tlayer") || host.closest("#pages"))) return "";
  const layers = selLayers().filter(l => !l.dataset.scan && !l.dataset.turned);
  if (!layers.length) return sel.toString().replace(/[ \t]+\n/g, "\n").trim();
  return selLayers().map(l => layerText(l, sel.getRangeAt(0)).text).join("\n").replace(/ +\n/g, "\n").trim();
}
function placeSelBar() {
  const bar = $("selBar"), text = selectedText();
  if (!text || !textLayerOn()) { bar.hidden = true; return; }
  const r = window.getSelection().getRangeAt(0).getBoundingClientRect();
  bar.hidden = false;
  const bw = bar.offsetWidth, bh = bar.offsetHeight;
  bar.style.left = Math.max(8, Math.min(innerWidth - bw - 8, r.left + r.width / 2 - bw / 2)) + "px";
  bar.style.top = (r.top - bh - 10 > 60 ? r.top - bh - 10 : r.bottom + 10) + "px";
}
document.addEventListener("selectionchange", () => { clearTimeout(TL.selT); TL.selT = setTimeout(placeSelBar, 120); });
$("desk").addEventListener("scroll", () => { $("selBar").hidden = true; clearTimeout(TL.scrollT); TL.scrollT = setTimeout(ensureTextLayers, 120); }, { passive: true });
$("selBar").addEventListener("pointerdown", e => e.preventDefault());       // لا يضيع التحديد
$("selBar").addEventListener("click", e => {
  const b = e.target.closest("button[data-a]"); if (!b) return;
  if (!selectedText()) return;
  if (b.dataset.a === "copy") copySelection();
  else run(async () => { const text = await selectionText(); if (text) selBarAction(b.dataset.a, text); });
  $("selBar").hidden = true;
});
window.addEventListener("resize", () => { clearTimeout(TL.rsT); TL.rsT = setTimeout(ensureTextLayers, 200); });
document.addEventListener("pointerdown", e => {
  if (e.target.closest("#selBar")) return;
  $("selBar").hidden = true;
  // الضغط داخل تحديد قديم يبدأ تحديداً جديداً (مو سحب للنص المحدد)
  if (e.button === 0 && !e.shiftKey && e.target.closest(".tlayer")) window.getSelection().removeAllRanges();
}, true);
$("pages").addEventListener("dragstart", e => { if (e.target.closest && e.target.closest(".tlayer") || e.target.nodeType === 3) e.preventDefault(); });
document.addEventListener("keydown", e => { if (e.key === "Escape" && selectedText()) { $("selBar").hidden = true; window.getSelection().removeAllRanges(); } });

/* كليك يمين: نافذة البرنامج تخفي قائمة ويندوز، فهذي قائمتنا (نسخ، قص، لصق، تحديد الكل…) */
function copyText(text) {
  return (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject())
    .catch(() => { document.execCommand("copy"); });
}
function selBarAction(a, text) {
  if (a === "copy") copyText(text).finally(() => toast(`نُسخ ${text.length > 40 ? "النص المحدد" : "«" + text + "»"}`));
  if (a === "search") {
    if (!S.drawerOpen || S.drawer !== "search") openDrawer("search");
    $("q").value = text.split("\n")[0].slice(0, 80); search();
  }
}
function selectPageText(el) {
  const layer = el && el.querySelector(".tlayer"); if (!layer || !layer.querySelector("span")) return false;
  const r = document.createRange(); r.selectNodeContents(layer);
  const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
  return true;
}
function openMenu(items, x, y) {
  const m = $("ctxMenu");
  m.innerHTML = items.map(q => `<button data-a="${q[0]}"><span>${q[1]}</span></button>`).join("");
  m._field = m._page = null; m.hidden = false; $("selBar").hidden = true;
  m.style.left = Math.max(6, Math.min(innerWidth - m.offsetWidth - 6, x - m.offsetWidth)) + "px";
  m.style.top = Math.max(6, Math.min(innerHeight - m.offsetHeight - 6, y)) + "px";
  return m;
}
/* التبويب: كليك يمين، أو سحبه لتحت = نافذة لحاله (مثل المتصفح) */
document.addEventListener("contextmenu", e => {
  const t = e.target.closest("#tabs [data-doc]"); if (!t) return;
  e.preventDefault(); e.stopImmediatePropagation();
  openMenu([["tabout", "افتحه بنافذة لحاله"], ["tabclose", "إغلاق"]], e.clientX, e.clientY)._tab = t.dataset.doc;
}, true);
$("tabs").addEventListener("pointerdown", e => {
  const t = e.target.closest("[data-doc]"); if (!t || e.button !== 0 || e.target.closest("[data-closedoc]")) return;
  const y = e.clientY, id = t.dataset.doc; let out = false;
  const move = q => { const now = q.clientY - y > 70 || q.clientY < 0 || q.clientX < 0 || q.clientX > innerWidth; if (now !== out) { out = now; document.body.classList.toggle("tab-out", out); if (out) toast("افلته هني وينفتح بنافذة لحاله"); } };
  const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); window.removeEventListener("pointercancel", stop); document.body.classList.remove("tab-out"); if (out) tabOut(id); };
  const stop = () => { out = false; up(); };
  window.addEventListener("pointermove", move); window.addEventListener("pointerup", up); window.addEventListener("pointercancel", stop);
});
document.addEventListener("contextmenu", e => {
  if (e.target.closest("#saveBtn")) return;
  const field = e.target.closest("input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=color]), textarea, [contenteditable=true], [contenteditable='']");
  const page = e.target.closest("#pages .page");
  const text = field ? fieldSelection(field) : selectedText();
  if (!field && !page && !text) return;
  e.preventDefault();
  const items = [];
  if (field) {
    const ro = field.readOnly || field.disabled;
    items.push(["cut", "قص", "Ctrl+X", !text || ro], ["copy", "نسخ", "Ctrl+C", !text], ["paste", "لصق", "Ctrl+V", ro], "-", ["all", "تحديد الكل", "Ctrl+A"]);
  } else {
    items.push(["copy", "نسخ", "Ctrl+C", !text]);
    if (text) items.push(["search", "بحث في الملف"]);
    if (page && textLayerOn()) items.push("-", ["pageall", "تحديد كل نص الصفحة"]);
    if (page && S.view === "doc") items.push("-", ["pageout", "افتح الصفحة بنافذة لحالها"], ["pagesave", "احفظ الصفحة ملف PDF"]);
  }
  const m = $("ctxMenu");
  m.innerHTML = items.map(x => x === "-" ? "<hr>" : `<button data-a="${x[0]}" ${x[3] ? "disabled" : ""}><span>${x[1]}</span>${x[2] ? `<kbd>${x[2]}</kbd>` : ""}</button>`).join("");
  m._field = field; m._page = page;
  m.hidden = false; $("selBar").hidden = true;
  const w = m.offsetWidth, h = m.offsetHeight;
  m.style.left = Math.max(6, Math.min(innerWidth - w - 6, e.clientX - w)) + "px";
  m.style.top = Math.max(6, Math.min(innerHeight - h - 6, e.clientY)) + "px";
});
function fieldSelection(f) {
  if (f.isContentEditable) return window.getSelection().toString();
  try { return f.value.slice(f.selectionStart, f.selectionEnd); } catch (_) { return ""; }
}
$("ctxMenu").addEventListener("pointerdown", e => e.preventDefault());
$("ctxMenu").addEventListener("click", async e => {
  const b = e.target.closest("button[data-a]"), m = $("ctxMenu"); if (!b || b.disabled) return;
  m.hidden = true;
  const a = b.dataset.a, f = m._field;
  if (a === "tabout") return tabOut(m._tab);
  if (a === "tabclose") return closeDoc(m._tab);
  if (f) {
    f.focus();
    if (a === "all") { if (f.select) f.select(); else document.execCommand("selectAll"); return; }
    const t = fieldSelection(f);
    if (a === "copy") return copyText(t);
    if (a === "cut") { await copyText(t); document.execCommand("delete"); return; }
    if (a === "paste") {
      try { const clip = await navigator.clipboard.readText(); document.execCommand("insertText", false, clip); }
      catch (_) { toast("استخدم Ctrl+V للصق", true); }
      return;
    }
    return;
  }
  if (a === "pageout") return pageOut([m._page.dataset.uid]);
  if (a === "pagesave") return save({ uids: [m._page.dataset.uid] });
  if (a === "pageall") { if (!selectPageText(m._page)) toast("نص هذه الصفحة لسه يتجهز… لحظات", true); return; }
  if (!selectedText()) return;
  if (a === "copy") return copySelection();
  const text = await selectionText(); if (text) selBarAction(a, text);
});
document.addEventListener("pointerdown", e => { if (!e.target.closest("#ctxMenu")) $("ctxMenu").hidden = true; }, true);
document.addEventListener("keydown", e => { if (e.key === "Escape") $("ctxMenu").hidden = true; });
$("desk").addEventListener("scroll", () => { $("ctxMenu").hidden = true; }, { passive: true });
