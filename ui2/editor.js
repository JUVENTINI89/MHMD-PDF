/* MHMD — المحرر: كل ما يُضاف عنصر حي فوق الصفحة (نص، تبييض، صورة، توقيع، تعليق، رسم)،
   يُحدد ويُحرّك ويُكبّر، والنص يُكتب في مكانه مثل Word، مع شريط تنسيق ومحاذاة ذكية.
   الإحداثيات نسب (0..1) من الصفحة كما تظهر، وتُكتب في الملف عند الحفظ أو التحويل. */
"use strict";

let objs = {};                 // uid → [عنصر]
let hist = [], future = [];    // سجل تراجع واحد للعناصر وعمليات الملف
let sels = [], sel = null;     // العناصر المحددة (sel = آخرها)
let editing = null;            // {uid, id, before, fresh} نص قيد الكتابة
let clip = null, lastUndoN = 0;
let syncTimer = null, syncing = Promise.resolve();
const guideCache = {};
const newId = () => Math.random().toString(36).slice(2, 10);
const snap = () => { const o = {}; for (const k in objs) o[k] = objs[k].slice(); return o; };
const findObj = s => s && (objs[s.uid] || []).find(o => o.id === s.id);
const isSel = (uid, id) => sels.some(s => s.uid === uid && s.id === id);
const objsDirty = () => Object.values(objs).some(a => a.length);
const tabDirty = id => Object.values(((tabState[id] || {}).objs) || {}).some(a => a.length);

/* ---------- ربط بحالة التبويب */
function editorState() { return { objs, hist, future, lastUndoN }; }
function loadEditorState(t) {
  objs = t.objs || {}; hist = t.hist || []; future = t.future || []; lastUndoN = t.lastUndoN || 0;
  sels = []; sel = null; editing = null;
}
function restoreObjects(o) { if (o && !Object.keys(objs).length) { objs = {}; for (const k in o) objs[k] = o[k].slice(); drawAllObjs(); } }
function syncEditorWithState(state, fromHistory) {
  const before = snap();
  if (state.objects) {               // عناصر ثُبّتت داخل الملف (مثلاً قبل تدوير صفحة)
    const o = {}; for (const k in state.objects) o[k] = state.objects[k].slice();
    for (const k in objs) if (!(k in o) && !state.pages.some(p => p.uid === k)) o[k] = objs[k];
    objs = o;
  }
  if (!fromHistory && typeof state.undo_n === "number") {
    if (state.undo_n > lastUndoN) { hist.push({ kind: "server", before, after: snap() }); future = []; }
    else if (state.undo_n === 0 && state.redo_n === 0 && lastUndoN) { hist = hist.filter(h => h.kind !== "server"); future = []; }
  }
  if (typeof state.undo_n === "number") lastUndoN = state.undo_n;
}
async function flushIfPending() { if (syncTimer) await flushObjs(); else await syncing; }
function finishEditIfAny() { if (editing) finishEdit(); }

function setSels(list) {
  const pagesBefore = new Set(sels.map(s => s.uid));
  sels = list.filter(Boolean); sel = sels[sels.length - 1] || null;
  for (const u of new Set([...pagesBefore, ...sels.map(s => s.uid)])) drawObjs(u);
  if (S.view === "doc") renderToolbar();
  placeFmt();
}
function pushHist(before, kind = "obj") { hist.push({ kind, before, after: snap() }); future = []; updateUndo(); syncObjs(); }
function updateUndo() { $("undo").disabled = !hist.length && !editing; $("redo").disabled = !future.length; }
function syncObjs() { clearTimeout(syncTimer); syncTimer = setTimeout(flushObjs, 250); renderDirty(); }
function renderDirty() { $("dirty").hidden = !(S.ws.dirty || objsDirty()); renderTabs(); }
function flushObjs() {
  clearTimeout(syncTimer); syncTimer = null;
  const body = JSON.stringify({ objects: objs });
  syncing = syncing.then(() => api("/api/ws/objects", { method: "POST", headers: { "Content-Type": "application/json" }, body }).catch(() => {}));
  return syncing;
}
async function undo() {
  finishEditIfAny();
  const e = hist.pop(); if (!e) return;
  if (e.kind === "server") { const r = await run(() => post("/api/ws/undo")); if (!r) { hist.push(e); return; } lastUndoN = r.undo_n; setWs(r, true); }
  objs = e.before; sels = []; sel = null; future.push(e);
  drawAllObjs(); updateUndo(); flushObjs(); renderToolbar(); placeFmt(); renderDirty();
}
async function redo() {
  finishEditIfAny();
  const e = future.pop(); if (!e) return;
  if (e.kind === "server") { const r = await run(() => post("/api/ws/redo")); if (!r) { future.push(e); return; } lastUndoN = r.undo_n; setWs(r, true); }
  objs = e.after; sels = []; sel = null; hist.push(e);
  drawAllObjs(); updateUndo(); flushObjs(); renderToolbar(); placeFmt(); renderDirty();
}
$("undo").onclick = () => undo();
$("redo").onclick = () => redo();

/* ---------- إنشاء وتعديل */
function addObj(uid, o, select = true) {
  const before = snap();
  o.id = o.id || newId();
  (objs[uid] = (objs[uid] || []).slice()).push(o);
  pushHist(before);
  if (select) setSels([{ uid, id: o.id }]); else drawObjs(uid);
  return o;
}
function patchObjs(list, patch, record = true) {
  const before = record ? snap() : null;
  for (const s of list) objs[s.uid] = (objs[s.uid] || []).map(o => o.id === s.id ? Object.assign({}, o, typeof patch === "function" ? patch(o) : patch) : o);
  if (record) pushHist(before);
  for (const u of new Set(list.map(s => s.uid))) drawObjs(u);
}
const updateObj = (s, patch, record = true) => patchObjs([s], patch, record);
function deleteSel() {
  if (!sels.length) return;
  const before = snap();
  for (const s of sels) objs[s.uid] = (objs[s.uid] || []).filter(o => o.id !== s.id && !(o.pair === s.id && o.kind === "whiteout"));
  const pages = new Set(sels.map(s => s.uid)); sels = []; sel = null;
  pushHist(before); for (const u of pages) drawObjs(u); renderToolbar(); placeFmt();
}
function duplicateSel() {
  if (!sels.length) return;
  const before = snap(), made = [];
  for (const s of sels) {
    const o = findObj(s); if (!o) continue;
    const c = JSON.parse(JSON.stringify(o)); c.id = newId(); delete c.pair; moveBy(c, 0.015, 0.015);
    (objs[s.uid] = (objs[s.uid] || []).slice()).push(c); made.push({ uid: s.uid, id: c.id });
  }
  pushHist(before); setSels(made);
}
function moveBy(o, dx, dy) {
  if (o.rect) o.rect = [o.rect[0] + dx, o.rect[1] + dy, o.rect[2] + dx, o.rect[3] + dy];
  if (o.points) o.points = o.kind === "ink" ? o.points.map(st => st.map(([x, y]) => [x + dx, y + dy])) : o.points.map(([x, y]) => [x + dx, y + dy]);
  if (o.point) o.point = [o.point[0] + dx, o.point[1] + dy];
}
function bounds(o) {
  if (o.kind === "ink") { const all = o.points.flat(); return [Math.min(...all.map(p => p[0])), Math.min(...all.map(p => p[1])), Math.max(...all.map(p => p[0])), Math.max(...all.map(p => p[1]))]; }
  if (o.kind === "line" || o.kind === "arrow") { const [a, b] = o.points; return [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])]; }
  return o.rect;
}

/* ---------- الرسم على الشاشة */
const loadedFonts = new Set();
function ensureFont(name, bold) {
  const key = name + (bold ? "|b" : "");
  if (!name || loadedFonts.has(key)) return;
  loadedFonts.add(key);
  const st = document.createElement("style");
  st.textContent = `@font-face { font-family: "MH ${name}${bold ? " B" : ""}"; src: url("/api/ws/fontfile?name=${encodeURIComponent(name)}&bold=${bold ? 1 : 0}&t=${window.TOKEN}"); }`;
  document.head.appendChild(st);
}
function drawAllObjs() { for (const el of $("pages").children) drawObjs(el.dataset.uid); }
function objBox(uid) { const el = pageEl(uid); return el && el.querySelector(".objs"); }
function drawObjs(uid) {
  const el = pageEl(uid), box = objBox(uid), p = pageOf(uid);
  if (!el || !box || !p) return;
  if (editing && editing.uid === uid) return;
  const k = el.clientWidth / p.w;
  let h = "";
  for (const o of objs[uid] || []) h += objHtml(o, k, el.clientWidth, el.clientHeight);
  for (const s of sels) if (s.uid === uid) { const o = findObj(s); if (o) h += selHtml(o, sels.length === 1); }
  box.innerHTML = h + `<div class="guides"></div>`;
}
const HANDLES = [[0, 0], [0.5, 0], [1, 0], [1, 0.5], [1, 1], [0.5, 1], [0, 1], [0, 0.5]];
const HANDLE_CURSOR = ["nwse-resize", "ns-resize", "nesw-resize", "ew-resize", "nwse-resize", "ns-resize", "nesw-resize", "ew-resize"];
function selHtml(o, handlesOn) {
  const [x0, y0, x1, y1] = bounds(o);
  const pos = `left:${x0 * 100}%;top:${y0 * 100}%;width:${(x1 - x0) * 100}%;height:${(y1 - y0) * 100}%`;
  let handles = "";
  if (handlesOn && (o.kind === "line" || o.kind === "arrow")) {
    for (const [x, y] of o.points) handles += `<i style="left:${(x - x0) / Math.max(1e-6, x1 - x0) * 100}%;top:${(y - y0) / Math.max(1e-6, y1 - y0) * 100}%"></i>`;
  } else if (handlesOn && o.kind !== "note") {
    for (const [hx, hy] of HANDLES) handles += `<i style="left:${hx * 100}%;top:${hy * 100}%"></i>`;
  }
  return `<div class="selbox" data-sel="${o.id}" style="${pos}">${handles}</div>`;
}
function textCss(o, k) {
  ensureFont(o.font, o.bold);
  const fam = `"MH ${o.font}${o.bold ? " B" : ""}", "${o.font}", sans-serif`;
  return `font-family:${esc(fam)};font-size:${o.size * k}px;color:${o.color};text-align:${o.align === "justify" ? "justify" : o.align};font-weight:${o.bold ? 700 : 400}`;
}
function objHtml(o, k, W, H) {
  const [x0, y0, x1, y1] = bounds(o);
  const pos = `left:${x0 * 100}%;top:${y0 * 100}%;width:${(x1 - x0) * 100}%;height:${(y1 - y0) * 100}%`;
  const sw = Math.max(1, (o.width || 2) * k);
  const id = `data-id="${o.id}"`;
  switch (o.kind) {
    case "text": {
      const dir = /[؀-ۿ]/.test(o.text) || (!o.text && o.align !== "left") ? "rtl" : "ltr";
      return `<div class="o text" ${id} dir="${dir}" style="${pos};${textCss(o, k)}">${esc(o.text)}</div>`;
    }
    case "whiteout": return `<div class="o whiteout" ${id} style="${pos}"></div>`;
    case "highlight": return `<div class="o highlight" ${id} style="${pos};background:${o.color}"></div>`;
    case "underline": case "strike": return `<div class="o ${o.kind}" ${id} style="${pos};border-color:${o.color};color:${o.color}"></div>`;
    case "image": case "signature": case "stampimg": return `<div class="o" ${id} style="${pos}"><img src="${o.image}" alt="" draggable="false"></div>`;
    case "note": return `<div class="o note" ${id} style="left:${o.rect[0] * 100}%;top:${o.rect[1] * 100}%" title="${esc(o.text)}"></div>`;
    case "rect": case "ellipse": {
      const shape = o.kind === "rect" ? `<rect x="0" y="0" width="100%" height="100%"` : `<ellipse cx="50%" cy="50%" rx="50%" ry="50%"`;
      return `<div class="o" ${id} style="${pos}"><svg>${shape} fill="none" stroke="${o.color}" stroke-width="${sw}"/></svg></div>`;
    }
    case "line": case "arrow": {
      const w = Math.max(1e-6, x1 - x0), hgt = Math.max(1e-6, y1 - y0);
      const [a, b] = o.points.map(([x, y]) => [(x - x0) / w * 100, (y - y0) / hgt * 100]);
      const mid = "m" + o.id;
      const head = o.kind === "arrow" ? `<defs><marker id="${mid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="${o.color}"/></marker></defs>` : "";
      return `<div class="o" ${id} style="${pos}"><svg>${head}<line x1="${a[0]}%" y1="${a[1]}%" x2="${b[0]}%" y2="${b[1]}%" stroke="${o.color}" stroke-width="${sw}" stroke-linecap="round" ${o.kind === "arrow" ? `marker-end="url(#${mid})"` : ""}/></svg></div>`;
    }
    case "ink": {
      const pts = o.points.map(st => st.map(([x, y]) => `${x * W},${y * H}`).join(" "));
      return `<div class="o" ${id} style="left:0;top:0;width:100%;height:100%"><svg>${pts.map(p => `<polyline points="${p}" fill="none" stroke="${o.color}" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round"/>`).join("")}</svg></div>`;
    }
  }
  return "";
}
/* أثناء السحب: نحدّث العنصر المتحرك وإطاره فقط — أنعم وأسرع */
function moveEls(uid, list) {
  const el = pageEl(uid), box = objBox(uid), p = pageOf(uid); if (!el || !box || !p) return;
  const k = el.clientWidth / p.w;
  for (const o of list) {
    const node = box.querySelector(`[data-id="${o.id}"]`);
    const [x0, y0, x1, y1] = bounds(o);
    if (node) {
      if (["line", "arrow", "ink"].includes(o.kind)) node.outerHTML = objHtml(o, k, el.clientWidth, el.clientHeight);
      else if (o.kind === "note") { node.style.left = o.rect[0] * 100 + "%"; node.style.top = o.rect[1] * 100 + "%"; }
      else Object.assign(node.style, { left: x0 * 100 + "%", top: y0 * 100 + "%", width: (x1 - x0) * 100 + "%", height: (y1 - y0) * 100 + "%" });
    }
    const sb = box.querySelector(`[data-sel="${o.id}"]`);
    if (sb) sb.outerHTML = selHtml(o, sels.length === 1);
  }
  placeFmt();
}

/* ---------- الضغط على العناصر */
function hitTest(uid, pt, el) {
  const list = (objs[uid] || []).slice().reverse();
  const tx = 11 / el.clientWidth, ty = 11 / el.clientHeight;
  const s = sels.length === 1 && sel.uid === uid && findObj(sel);
  if (s) {
    const [x0, y0, x1, y1] = bounds(s);
    if (s.kind === "line" || s.kind === "arrow") {
      for (let i = 0; i < 2; i++) if (Math.abs(s.points[i][0] - pt[0]) < tx && Math.abs(s.points[i][1] - pt[1]) < ty) return { obj: s, end: i };
    } else if (s.kind !== "note") {
      for (let i = 0; i < HANDLES.length; i++) {
        const hx = x0 + HANDLES[i][0] * (x1 - x0), hy = y0 + HANDLES[i][1] * (y1 - y0);
        if (Math.abs(hx - pt[0]) < tx && Math.abs(hy - pt[1]) < ty) return { obj: s, handle: i };
      }
    }
  }
  for (const o of list) {
    let [x0, y0, x1, y1] = bounds(o);
    if (o.kind === "note") { x1 = x0 + 22 / el.clientWidth; y1 = y0 + 22 / el.clientHeight; }
    if (o.kind === "line" || o.kind === "arrow" || o.kind === "ink") {
      const segs = o.kind === "ink" ? o.points : [o.points];
      for (const st of segs) for (let i = 1; i < st.length; i++) if (distSeg(pt, st[i - 1], st[i], el) < 7) return { obj: o };
      continue;
    }
    if (o.kind === "whiteout" && list.some(t => t.kind === "text" && t !== o && contains(bounds(t), pt))) continue;
    if (pt[0] >= x0 - tx && pt[0] <= x1 + tx && pt[1] >= y0 - ty && pt[1] <= y1 + ty) return { obj: o };
  }
  return null;
}
const contains = (r, p) => p[0] >= r[0] && p[0] <= r[2] && p[1] >= r[1] && p[1] <= r[3];
function distSeg(p, a, b, el) {
  const W = el.clientWidth, H = el.clientHeight;
  const px = p[0] * W, py = p[1] * H, ax = a[0] * W, ay = a[1] * H, bx = b[0] * W, by = b[1] * H;
  const dx = bx - ax, dy = by - ay, L = dx * dx + dy * dy || 1;
  const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / L));
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}
function selectObj(uid, o, add) {
  if (!o) return setSels([]);
  const s = { uid, id: o.id };
  if (add) {
    if (isSel(uid, o.id)) return setSels(sels.filter(x => !(x.uid === uid && x.id === o.id)));
    return setSels([...sels.filter(x => x.uid === uid), s]);
  }
  if (isSel(uid, o.id)) { sel = s; return; }
  setSels([s]);
}

/* بعد إضافة عنصر نرجع لوضع «تحديد»: الضغطة التالية تمسك العنصر (تحريك/تكبير) بدل إضافة نسخة جديدة.
   للإضافة مرة ثانية: اضغط زر الأداة من جديد. */
function doneTool() {
  S.placing = null; S.tool = null;
  renderToolbar(); applyCursor();
}

/* ---------- المؤشر على الصفحة */
function norm(el, e) {
  const r = el.getBoundingClientRect();
  return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))];
}
let drag = null, redactWarned = false;
$("pages").addEventListener("pointerdown", e => {
  if (e.button !== 0) return;
  const pg = e.target.closest(".page"); if (!pg) return;
  // أثناء الكتابة: الضغط داخل النص للكتابة، وخارجه (مقابض الإطار أو مكان فاضي) يُعالج هنا كالعادة
  if (editing) { const n = editNode(); if (n && n.contains(e.target)) return; finishEdit(); }
  const layer = pg.querySelector(".layer"), uid = pg.dataset.uid;
  const t = toolOf();
  S.current = uid; renderPill();
  if (document.activeElement && !typing(document.activeElement)) document.activeElement.blur();
  const pt = norm(layer, e);
  loadGuides(uid);
  if (!(t && t.kind === "ink") && !(t && t.kind === "place" && S.placing)) {
    const hit = hitTest(uid, pt, pg);
    if (hit) {
      e.preventDefault();
      if (S.tool === "erase") { setSels([{ uid, id: hit.obj.id }]); deleteSel(); return; }
      const was = isSel(uid, hit.obj.id) && sels.length === 1;
      selectObj(uid, hit.obj, e.shiftKey);
      if (!isSel(uid, hit.obj.id)) return;
      layer.setPointerCapture(e.pointerId);
      const group = sels.filter(s => s.uid === uid).map(findObj).filter(Boolean);
      drag = { uid, layer, start: pt, mode: hit.end !== undefined ? "end" : hit.handle !== undefined ? "resize" : "move",
               handle: hit.handle, end: hit.end, orig: JSON.parse(JSON.stringify(hit.obj)),
               origs: JSON.parse(JSON.stringify(group)), before: snap(), moved: false, client: [e.clientX, e.clientY],
               clickText: hit.obj.kind === "text" && hit.handle === undefined, wasSelected: was };
      return;
    }
  }
  if (sels.length && !e.shiftKey) setSels([]);
  if (!t) return;
  e.preventDefault();
  if (t.kind === "click") return clickTool(uid, pt);
  if (t.kind === "place" && !S.placing) { if (S.tool === "signature") openSignDialog("signature"); else pickImage(S.tool); return; }
  layer.setPointerCapture(e.pointerId);
  drag = { uid, layer, start: pt, points: [pt], kind: t.kind, svg: layer.querySelector("svg"), client: [e.clientX, e.clientY] };
});
$("pages").addEventListener("dblclick", e => {
  const text = e.target.closest(".tlayer");     // القراءة: الضغطتين تحدد الكلمة
  if (text) {
    const p = text.closest(".page"), at = norm(text, e);
    setTimeout(() => { if (window.getSelection().isCollapsed) selectWordAt(p.dataset.uid, at); }, 0);
    return;
  }
  const layer = e.target.closest(".layer"); if (!layer) return;
  const uid = layer.parentElement.dataset.uid, hit = hitTest(uid, norm(layer, e), layer.parentElement);
  if (!hit) {          // ضغطتان على أي سطر في الملف: تعديله في مكانه (مثل Word)
    // القراءة ما تفتح التحرير أبداً. طبقة النص لسه ما جهزت؟ الكلمة تتحدد أول ما تجهز
    if (S.mode === "read") return selectWordAt(uid, norm(layer, e));
    if (S.mode === "edit") editSourceLine(uid, { uid, point: norm(layer, e) }, { x: e.clientX, y: e.clientY });
    return;
  }
  if (hit.obj.kind === "text") startEdit({ uid, id: hit.obj.id }, { point: { x: e.clientX, y: e.clientY } });
  else { setSels([{ uid, id: hit.obj.id }]); editObj(sel); }
});
$("pages").addEventListener("pointermove", e => {
  if (drag) return;
  const layer = e.target.closest(".layer"); if (!layer) return;
  const uid = layer.parentElement.dataset.uid, hit = hitTest(uid, norm(layer, e), layer.parentElement);
  layer.style.cursor = !hit ? "" : hit.handle !== undefined ? HANDLE_CURSOR[hit.handle] : hit.end !== undefined ? "crosshair" : S.tool === "erase" ? "not-allowed" : "move";
});
function transformed(d, pt, o0) {
  const o = JSON.parse(JSON.stringify(o0 || d.orig));
  const dx = pt[0] - d.start[0], dy = pt[1] - d.start[1];
  if (d.mode === "move") { moveBy(o, dx, dy); return o; }
  if (d.mode === "end") { o.points[d.end] = [d.orig.points[d.end][0] + dx, d.orig.points[d.end][1] + dy]; return o; }
  const [x0, y0, x1, y1] = bounds(d.orig), [hx, hy] = HANDLES[d.handle];
  let nx0 = x0, ny0 = y0, nx1 = x1, ny1 = y1;
  if (hx === 0) nx0 = x0 + dx; if (hx === 1) nx1 = x1 + dx;
  if (hy === 0) ny0 = y0 + dy; if (hy === 1) ny1 = y1 + dy;
  const keep = ["image", "signature", "stampimg"].includes(o.kind) && hx !== 0.5 && hy !== 0.5;
  if (keep) {
    const sc = Math.max((nx1 - nx0) / (x1 - x0), (ny1 - ny0) / (y1 - y0));
    const w = (x1 - x0) * sc, h = (y1 - y0) * sc;
    if (hx === 0) nx0 = x1 - w; else nx1 = x0 + w;
    if (hy === 0) ny0 = y1 - h; else ny1 = y0 + h;
  }
  if (nx1 - nx0 < 0.01 || ny1 - ny0 < 0.006) return null;
  if (o.kind === "ink") {
    const fx = (nx1 - nx0) / Math.max(1e-6, x1 - x0), fy = (ny1 - ny0) / Math.max(1e-6, y1 - y0);
    o.points = d.orig.points.map(st => st.map(([x, y]) => [nx0 + (x - x0) * fx, ny0 + (y - y0) * fy]));
  } else o.rect = [nx0, ny0, nx1, ny1];
  return o;
}
$("pages").addEventListener("pointermove", e => {
  if (!drag) return;
  let pt = norm(drag.layer, e);
  if (drag.mode) {
    const far = Math.hypot(e.clientX - drag.client[0], e.clientY - drag.client[1]) > 3;
    if (!drag.moved && !far) return;
    drag.moved = true;
    const el = drag.layer.parentElement, tolX = 6 / el.clientWidth, tolY = 6 / el.clientHeight;
    let gx = null, gy = null;
    if (!e.altKey && drag.mode !== "end") {            // المحاذاة الذكية (Alt يلغيها)
      const tg = snapTargets(drag.uid, new Set(drag.origs.map(o => o.id)));
      const probe = transformed(drag, pt);
      if (probe) {
        const [x0, y0, x1, y1] = bounds(probe);
        const hx = drag.mode === "resize" ? HANDLES[drag.handle][0] : null, hy = drag.mode === "resize" ? HANDLES[drag.handle][1] : null;
        const ex = drag.mode === "move" ? [x0, (x0 + x1) / 2, x1] : hx === 0 ? [x0] : hx === 1 ? [x1] : [];
        const ey = drag.mode === "move" ? [y0, (y0 + y1) / 2, y1] : hy === 0 ? [y0] : hy === 1 ? [y1] : [];
        const sx = snapDelta(ex, tg.xs, tolX), sy = snapDelta(ey, tg.ys, tolY);
        if (sx) { pt = [pt[0] + sx.d, pt[1]]; gx = sx.at; }
        if (sy) { pt = [pt[0], pt[1] + sy.d]; gy = sy.at; }
      }
    }
    const moved = [];
    if (drag.mode === "move") for (const o0 of drag.origs) moved.push(transformed(drag, pt, o0));
    else { const o = transformed(drag, pt); if (!o) return; moved.push(o); }
    const ids = new Map(moved.map(o => [o.id, o]));
    objs[drag.uid] = objs[drag.uid].map(x => ids.get(x.id) || x);
    moveEls(drag.uid, moved);
    showGuides(drag.uid, gx, gy);
    return;
  }
  drag.end = pt;
  const W = drag.layer.clientWidth, H = drag.layer.clientHeight;
  const [x0, y0] = drag.start, x = Math.min(x0, pt[0]) * W, y = Math.min(y0, pt[1]) * H, w = Math.abs(pt[0] - x0) * W, h = Math.abs(pt[1] - y0) * H;
  const tool = S.tool, st = S.style;
  const color = ["highlight", "underline", "strike"].includes(tool) ? st.color : tool === "redact" ? "#000" : tool === "whiteout" ? "#999" : st.pen;
  if (drag.kind === "ink") {
    drag.points.push(pt);
    drag.svg.innerHTML = `<polyline points="${drag.points.map(p => p[0] * W + "," + p[1] * H).join(" ")}" fill="none" stroke="${st.pen}" stroke-width="${st.width * W / 600}" stroke-linecap="round" stroke-linejoin="round"/>`;
  } else if (drag.kind === "line") {
    drag.svg.innerHTML = `<line x1="${x0 * W}" y1="${y0 * H}" x2="${pt[0] * W}" y2="${pt[1] * H}" stroke="${st.pen}" stroke-width="${Math.max(1.5, st.width * W / 600)}"/>`;
  } else if (tool === "ellipse") {
    drag.svg.innerHTML = `<ellipse cx="${x + w / 2}" cy="${y + h / 2}" rx="${w / 2}" ry="${h / 2}" fill="none" stroke="${st.pen}" stroke-width="2"/>`;
  } else {
    const fill = tool === "highlight" ? st.color + "55" : tool === "redact" ? "#000a" : tool === "whiteout" ? "#fff" : "none";
    const dash = ["text", "replace", "signature", "image", "stampimg"].includes(tool) ? `stroke-dasharray="6 4"` : "";
    drag.svg.innerHTML = `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}" stroke="${color}" stroke-width="1.6" ${dash}/>`;
  }
});
$("pages").addEventListener("pointerup", async e => {
  if (!drag) return;
  const d = drag; drag = null;
  if (d.mode) {
    showGuides(d.uid, null, null);
    if (d.moved) { hist.push({ kind: "obj", before: d.before, after: snap() }); future = []; updateUndo(); syncObjs(); drawObjs(d.uid); placeFmt(); }
    else if (d.clickText && !e.shiftKey && sels.length === 1 && d.wasSelected && (S.mode === "edit" || S.mode === "read"))
      startEdit({ uid: d.uid, id: d.orig.id }, { point: { x: e.clientX, y: e.clientY } });
    return;
  }
  const end = d.end || d.start;
  const small = Math.abs(end[0] - d.start[0]) < 0.008 && Math.abs(end[1] - d.start[1]) < 0.006;
  let rect = [Math.min(d.start[0], end[0]), Math.min(d.start[1], end[1]), Math.max(d.start[0], end[0]), Math.max(d.start[1], end[1])];
  const clear = () => { d.svg.innerHTML = ""; };
  const pg = pageOf(d.uid), tool = S.tool, st = S.style;
  if (d.kind === "ink") { clear(); if (d.points.length < 2) return; return addObj(d.uid, { kind: "ink", points: [d.points], color: st.pen, width: st.width }, false); }
  if (d.kind === "line") { clear(); if (small) return; const ln = addObj(d.uid, { kind: tool, points: [d.start, end], color: st.pen, width: st.width }); doneTool(); return ln; }
  if (d.kind === "place") {
    clear();
    const ar = S.placing.w / S.placing.h;
    if (small) {
      const w = tool === "signature" ? 0.26 : 0.22, h = w * pg.w / pg.h / ar;
      rect = [d.start[0] - w / 2, d.start[1] - h / 2, d.start[0] + w / 2, d.start[1] + h / 2];
    } else { const w = rect[2] - rect[0], h = w * pg.w / pg.h / ar; rect = [rect[0], rect[1], rect[2], rect[1] + h]; }
    const placed = addObj(d.uid, { kind: tool === "signature" ? "signature" : tool === "stampimg" ? "stampimg" : "image", rect, image: S.placing.data });
    doneTool();               // وُضع مرة واحدة: الضغطات التالية تحدد وتحرّك وتكبّر (لا تضيف نسخة جديدة)
    return placed;
  }
  if (tool === "text") {                          // نص جديد يُكتب في مكانه مباشرة
    clear();
    const lineH = st.size * 1.35 / pg.h;
    if (small) {
      const w = Math.min(0.45, d.start[0] - 0.03) > 0.12 ? Math.min(0.45, d.start[0] - 0.03) : 0.3;
      rect = [Math.max(0, d.start[0] - w), d.start[1] - lineH * 0.6, d.start[0], d.start[1] + lineH * 0.4];
    } else rect = [rect[0], rect[1], rect[2], Math.max(rect[3], rect[1] + lineH)];
    const before = snap();
    const o = { id: newId(), kind: "text", rect, text: "", font: st.font, size: st.size, bold: !!st.bold, color: st.textColor || "#000000", align: "right" };
    (objs[d.uid] = (objs[d.uid] || []).slice()).push(o);
    drawObjs(d.uid);
    doneTool();
    return startEdit({ uid: d.uid, id: o.id }, { before, fresh: true });
  }
  if (tool === "replace") { clear(); return editSourceLine(d.uid, small ? { uid: d.uid, point: d.start } : { uid: d.uid, rect }, { x: e.clientX, y: e.clientY }); }
  if (small) return clear();
  if (tool === "redact") {
    if (!redactWarned) {
      redactWarned = true;
      if (!await ask("إخفاء نهائي", "ما تحت المستطيل (نص وصور) يُحذف من الملف ولا يمكن استرجاعه من الملف المحفوظ. تقدر تتراجع الحين قبل الحفظ.", "إخفاء")) return clear();
    }
    return annotate(d.uid, { kind: "redact", rect }, clear);
  }
  clear();
  const o = { kind: tool, rect };
  if (["highlight", "underline", "strike"].includes(tool)) o.color = st.color;
  if (["rect", "ellipse"].includes(tool)) { o.color = st.pen; o.width = st.width; }
  addObj(d.uid, o, !["highlight", "underline", "strike", "whiteout"].includes(tool));
  if (["rect", "ellipse"].includes(tool)) doneTool();
});
async function annotate(uid, op, done) {
  const el = pageEl(uid); if (el) el.classList.add("busy");
  try { const r = await post("/api/ws/annotate", { uid, op }); setWs(r); }
  catch (e) { toast(e.message, true); if (el) el.classList.remove("busy"); }
  finally { if (done) done(); }
}
function clickTool(uid, pt) {
  if (S.tool === "erase") return annotate(uid, { kind: "erase", point: pt });
  if (S.tool === "note") {
    $("noteVal").value = ""; $("noteDlg").showModal(); $("noteVal").focus();
    $("noteGo").onclick = () => { const text = $("noteVal").value.trim(); $("noteDlg").close();
      if (text) addObj(uid, { kind: "note", rect: [pt[0], pt[1], pt[0] + 0.03, pt[1] + 0.02], point: pt, text, color: "#e0a100" }); };
  }
}
/* تعديل سطر من الملف في مكانه: تبييض الأصل + نص بنفس خطه وحجمه ولونه */
async function editSourceLine(uid, request, point) {
  const doc = S.docId;
  const slow = setTimeout(() => toast("جارٍ قراءة النص…"), 600);
  const r = await run(() => post("/api/ws/text_line", request));
  clearTimeout(slow); $("toast").hidden = true;
  if (!r || !r.found) return toast(pageOf(uid)?.scan ? "صفحة سكانر: انتظر حتى تنتهي قراءتها ثم حاول" : "ما في نص هنا. اضغط على السطر نفسه.", true);
  if (S.docId !== doc || !pageEl(uid)) return;
  if (S.mode === "read") { S.mode = "edit"; S.tool = "replace"; renderModes(); renderToolbar(); applyCursor(); }
  const before = snap(), wid = newId(), tid = newId();
  const list = (objs[uid] || []).slice();
  list.push({ id: wid, kind: "whiteout", rect: r.rect, pair: tid });
  list.push({ id: tid, kind: "text", rect: r.rect, text: r.text, font: r.font, size: r.size, bold: r.bold, color: r.color || "#000000", align: r.align, pair: wid });
  objs[uid] = list;
  drawObjs(uid);
  if (r.unreadable) toast("هذا السطر مخزّن بحروف لا تُقرأ: اكتبه من جديد", true);
  return startEdit({ uid, id: tid }, { before, selectAll: !r.text, point });
}

/* ---------- الكتابة في المكان (مثل Word) */
function startEdit(s, opts = {}) {
  const o = findObj(s); if (!o || o.kind !== "text") return;
  if (editing) finishEdit();
  setSels([s]);
  const box = objBox(s.uid), node = box && box.querySelector(`[data-id="${o.id}"]`); if (!node) return;
  editing = { uid: s.uid, id: o.id, before: opts.before || snap(), fresh: !!opts.fresh };
  pageEl(s.uid).classList.add("editing");
  node.classList.add("edit");
  node.contentEditable = "plaintext-only";
  if (node.contentEditable !== "plaintext-only") node.contentEditable = "true";
  node.spellcheck = false;
  const sb = box.querySelector(`[data-sel="${o.id}"]`); if (sb) sb.classList.add("editing");
  node.focus();
  const r = document.createRange();
  if (opts.selectAll) r.selectNodeContents(node);
  else if (opts.point && document.caretRangeFromPoint) {
    const c = document.caretRangeFromPoint(opts.point.x, opts.point.y);
    if (c && node.contains(c.startContainer)) r.setStart(c.startContainer, c.startOffset); else { r.selectNodeContents(node); r.collapse(false); }
  } else { r.selectNodeContents(node); r.collapse(false); }
  const s2 = getSelection(); s2.removeAllRanges(); s2.addRange(r);
  node.addEventListener("input", growEdit);
  node.addEventListener("paste", pastePlain);
  node.addEventListener("keydown", editKeys);
  renderToolbar(); placeFmt(); updateUndo();
}
function editNode() { if (!editing) return null; const box = objBox(editing.uid); return box && box.querySelector(`[data-id="${editing.id}"]`); }
function growEdit() {
  const node = editNode(); if (!node) return;
  const el = pageEl(editing.uid), o = findObj(editing);
  node.style.height = "auto";
  const need = (node.scrollHeight + 2) / el.clientHeight;
  const h = Math.max(need, (o.size * 1.35 * el.clientWidth / pageOf(editing.uid).w + 2) / el.clientHeight);
  node.style.height = h * 100 + "%";
  const sb = objBox(editing.uid).querySelector(`[data-sel="${o.id}"]`);
  if (sb) sb.style.height = h * 100 + "%";
  node.dir = /[؀-ۿ]/.test(node.innerText) ? "rtl" : (node.innerText.trim() ? "ltr" : node.dir);
  placeFmt();
}
function pastePlain(e) { e.preventDefault(); document.execCommand("insertText", false, (e.clipboardData || window.clipboardData).getData("text/plain")); }
function editKeys(e) {
  if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finishEdit(); return; }
  const mod = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
  if (mod && k === "b") { e.preventDefault(); fmtApply({ bold: !findObj(editing).bold }); }
  else if (mod && (k === "]" || k === "[")) { e.preventDefault(); fmtApply({ size: Math.max(6, findObj(editing).size + (k === "]" ? 1 : -1)) }); }
  else if (mod && k === "e") { e.preventDefault(); fmtApply({ align: "center" }); }
  else if (mod && k === "r") { e.preventDefault(); fmtApply({ align: "right" }); }
  else if (mod && k === "l") { e.preventDefault(); fmtApply({ align: "left" }); }
  else if (mod && k === "j") { e.preventDefault(); fmtApply({ align: "justify" }); }
}
function finishEdit() {
  if (!editing) return;
  const node = editNode(), s = { uid: editing.uid, id: editing.id }, before = editing.before;
  const el = pageEl(s.uid);
  const text = node ? node.innerText.replace(/ /g, " ").replace(/\n$/, "") : "";
  const o = findObj(s);
  let rect = o ? o.rect : null;
  if (node && el && o) {
    node.style.height = "auto";
    const h = (node.scrollHeight + 3) / el.clientHeight;
    rect = [o.rect[0], o.rect[1], o.rect[2], o.rect[1] + Math.max(h, 0.01)];
  }
  el && el.classList.remove("editing");
  editing = null;
  if (!text.trim()) {                      // نص فارغ: يُحذف (ومعه التبييض المرافق)
    objs[s.uid] = (objs[s.uid] || []).filter(x => x.id !== s.id && !(x.pair === s.id && x.kind === "whiteout" && !x.keep));
    sels = []; sel = null;
  } else objs[s.uid] = (objs[s.uid] || []).map(x => x.id === s.id ? Object.assign({}, x, { text, rect }) : x);
  const changed = JSON.stringify(before[s.uid] || []) !== JSON.stringify(objs[s.uid] || []);
  if (changed) { hist.push({ kind: "obj", before, after: snap() }); future = []; syncObjs(); }
  drawObjs(s.uid); renderToolbar(); placeFmt(); updateUndo();
}
document.addEventListener("pointerdown", e => {
  if (!editing) return;
  const node = editNode();
  if (node && node.contains(e.target)) return;
  if (e.target.closest("#fmtbar")) return;
  if (e.target.closest("#pages .page")) return;      // داخل الصفحة: معالج الصفحة ينهي الكتابة ثم يكمل (مقابض الإطار)
  finishEdit();
}, true);

/* ---------- شريط التنسيق العائم */
function fmtTargets() { return (editing ? [editing] : sels).filter(s => { const o = findObj(s); return o && o.kind === "text"; }); }
function placeFmt() {
  const bar = $("fmtbar"), list = fmtTargets();
  if (!list.length || S.view !== "doc" || S.mode === "pages") { bar.hidden = true; return; }
  const s = list[list.length - 1], o = findObj(s);
  const node = objBox(s.uid)?.querySelector(`[data-id="${o.id}"]`);
  if (!node) { bar.hidden = true; return; }
  const key = [o.id, o.font, o.size, o.bold, o.color, o.align].join("|");
  if (bar.dataset.for !== key) {
    bar.dataset.for = key;
    const fonts = S.fonts.includes(o.font) ? S.fonts : [o.font, ...S.fonts];
    $("fmtFont").innerHTML = fonts.map(f => `<option ${f === o.font ? "selected" : ""}>${esc(f)}</option>`).join("");
    $("fmtSize").value = o.size;
    $("fmtBold").classList.toggle("on", !!o.bold);
    $("fmtColor").value = o.color || "#000000";
    for (const b of bar.querySelectorAll("[data-align]")) b.classList.toggle("on", b.dataset.align === (o.align || "right"));
  }
  bar.hidden = false;
  const r = node.getBoundingClientRect(), desk = $("desk").getBoundingClientRect();
  const bw = bar.offsetWidth, bh = bar.offsetHeight;
  let top = r.top - bh - 10; if (top < desk.top + 4) top = r.bottom + 10;
  let left = r.left + r.width / 2 - bw / 2;
  left = Math.max(desk.left + 6, Math.min(left, desk.right - bw - 6));
  bar.style.top = top + "px"; bar.style.left = left + "px";
}
function fmtApply(patch) {
  const list = fmtTargets(); if (!list.length) return;
  if ("font" in patch) S.style.font = patch.font;          // آخر تنسيق يصير تنسيق النص التالي (مثل Word)
  if ("size" in patch) S.style.size = patch.size;
  if ("bold" in patch) S.style.bold = patch.bold;
  if ("color" in patch) S.style.textColor = patch.color;
  if (editing) {
    const s = editing, node = editNode();
    objs[s.uid] = objs[s.uid].map(x => x.id === s.id ? Object.assign({}, x, patch) : x);
    const o = findObj(s), el = pageEl(s.uid);
    node.style.cssText = node.style.cssText.replace(/font-family:[^;]*;|font-size:[^;]*;|color:[^;]*;|text-align:[^;]*;|font-weight:[^;]*;?/g, "") + ";" + textCss(o, el.clientWidth / pageOf(s.uid).w);
    growEdit(); node.focus();
  } else patchObjs(list, patch);
  placeFmt();
}
$("fmtbar").addEventListener("mousedown", e => { if (!e.target.closest("select,input")) e.preventDefault(); });
$("fmtbar").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  const o = findObj(fmtTargets().slice(-1)[0]); if (!o) return;
  if (b.id === "fmtBold") fmtApply({ bold: !o.bold });
  else if (b.dataset.align) fmtApply({ align: b.dataset.align });
  else if (b.dataset.step) fmtApply({ size: Math.max(6, Math.min(96, (+o.size || 14) + +b.dataset.step)) });
  else if (b.dataset.c) fmtApply({ color: b.dataset.c });
  else if (b.id === "fmtDel") { if (editing) finishEdit(); deleteSel(); }
});
$("fmtFont").addEventListener("change", e => fmtApply({ font: e.target.value }));
$("fmtSize").addEventListener("change", e => { const v = parseFloat(e.target.value); if (v > 3 && v < 200) fmtApply({ size: v }); });
$("fmtColor").addEventListener("input", e => fmtApply({ color: e.target.value }));

/* ---------- المحاذاة الذكية */
async function loadGuides(uid) {
  if (guideCache[uid]) return guideCache[uid];
  guideCache[uid] = [];
  try { const r = await post("/api/ws/guides", { uid }); guideCache[uid] = r.lines || []; } catch (e) { /* بلا أسطر */ }
  return guideCache[uid];
}
function snapTargets(uid, skip) {
  const xs = [0.5], ys = [0.5];
  const lines = guideCache[uid] || [];
  if (lines.length) {
    xs.push(Math.min(...lines.map(l => l[0])), Math.max(...lines.map(l => l[2])));
    for (const l of lines) { xs.push(l[0], l[2]); ys.push(l[1], l[3]); }
  }
  for (const o of objs[uid] || []) {
    if (skip.has(o.id)) continue;
    const [x0, y0, x1, y1] = bounds(o);
    xs.push(x0, x1, (x0 + x1) / 2); ys.push(y0, y1, (y0 + y1) / 2);
  }
  return { xs, ys };
}
function snapDelta(edges, targets, tol) {
  let best = null;
  for (const e of edges) for (const t of targets) { const d = t - e; if (Math.abs(d) <= tol && (!best || Math.abs(d) < Math.abs(best.d))) best = { d, at: t }; }
  return best;
}
function showGuides(uid, gx, gy) {
  const g = objBox(uid)?.querySelector(".guides"); if (!g) return;
  g.innerHTML = (gx != null ? `<i class="gv" style="left:${gx * 100}%"></i>` : "") + (gy != null ? `<i class="gh" style="top:${gy * 100}%"></i>` : "");
}
function editObj(s) {
  const o = findObj(s); if (!o) return;
  if (o.kind === "text") return startEdit(s, { selectAll: false });
  if (o.kind === "note") {
    $("noteVal").value = o.text; $("noteDlg").showModal(); $("noteVal").focus();
    $("noteGo").onclick = () => { const text = $("noteVal").value.trim(); $("noteDlg").close(); if (text) updateObj(s, { text }); };
  }
}
function alignSel(how) {
  const list = sels.map(findObj).filter(Boolean); if (list.length < 2) return;
  const b = list.map(bounds);
  const ref = { right: Math.max(...b.map(x => x[2])), left: Math.min(...b.map(x => x[0])), top: Math.min(...b.map(x => x[1])),
                bottom: Math.max(...b.map(x => x[3])), hcenter: b.reduce((a, x) => a + (x[0] + x[2]) / 2, 0) / b.length,
                vcenter: b.reduce((a, x) => a + (x[1] + x[3]) / 2, 0) / b.length };
  patchObjs(sels, o => {
    const c = JSON.parse(JSON.stringify(o)), [x0, y0, x1, y1] = bounds(o);
    const dx = how === "right" ? ref.right - x1 : how === "left" ? ref.left - x0 : how === "hcenter" ? ref.hcenter - (x0 + x1) / 2 : 0;
    const dy = how === "top" ? ref.top - y0 : how === "bottom" ? ref.bottom - y1 : how === "vcenter" ? ref.vcenter - (y0 + y1) / 2 : 0;
    moveBy(c, dx, dy); return c;
  });
}

/* ---------- لوحة المفاتيح للعناصر (يعيد true إذا عالج الضغطة) */
function editorKeys(e) {
  const mod = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
  if (mod && k === "z" && !e.shiftKey) { e.preventDefault(); undo(); return true; }
  if (mod && (k === "y" || (k === "z" && e.shiftKey))) { e.preventDefault(); redo(); return true; }
  const o = findObj(sel);
  if (o) {
    if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); deleteSel(); return true; }
    if (e.key === "Enter" || e.key === "F2") { e.preventDefault(); editObj(sel); return true; }
    if (e.key === "Escape") { setSels([]); return true; }
    const step = e.shiftKey ? 10 : 1, el = pageEl(sel.uid);
    const d = { arrowleft: [-1, 0], arrowright: [1, 0], arrowup: [0, -1], arrowdown: [0, 1] }[k];
    if (d && el) {
      e.preventDefault();
      patchObjs(sels, x => { const c = JSON.parse(JSON.stringify(x)); moveBy(c, d[0] * step / el.clientWidth, d[1] * step / el.clientHeight); return c; });
      placeFmt(); return true;
    }
    if (mod && k === "c") { clip = { objs: sels.map(findObj).filter(Boolean).map(x => JSON.parse(JSON.stringify(x))) }; toast("نُسخ"); return true; }
    if (mod && k === "d") { e.preventDefault(); duplicateSel(); return true; }
    if (o.kind === "text" && mod && ["b", "]", "[", "e", "r", "l", "j"].includes(k)) {
      e.preventDefault();
      if (k === "b") fmtApply({ bold: !o.bold });
      else if (k === "]" || k === "[") fmtApply({ size: Math.max(6, o.size + (k === "]" ? 1 : -1)) });
      else fmtApply({ align: { e: "center", r: "right", l: "left", j: "justify" }[k] });
      return true;
    }
    if (o.kind === "text" && !mod && e.key.length === 1) { startEdit(sel, {}); return true; }
  }
  if (mod && k === "v" && clip && S.current) {
    e.preventDefault();
    const before = snap(), made = [];
    clip.objs = clip.objs.map(x => { const c = JSON.parse(JSON.stringify(x)); c.id = newId(); delete c.pair; moveBy(c, 0.015, 0.015); return c; });
    for (const c of clip.objs) { const n = JSON.parse(JSON.stringify(c)); (objs[S.current] = (objs[S.current] || []).slice()).push(n); made.push({ uid: S.current, id: n.id }); }
    pushHist(before); setSels(made); return true;
  }
  return false;
}

/* ================================================================ التوقيع والصور */
let sigCtx, sigColor = "#0b2a6b", sigDrawn = false, sigTab = "saved", uploaded = null;
async function openSignDialog(forTool) {
  S.tool = forTool || "signature"; renderToolbar();
  await loadSignatures();
  switchSigTab($("sigList").children.length ? "saved" : "draw");
  const f = S.fonts.includes("Andalus") ? "Andalus" : S.fonts[0];
  $("typedFont").innerHTML = S.fonts.map(x => `<option ${x === f ? "selected" : ""}>${esc(x)}</option>`).join("");
  $("signDlg").showModal();
}
async function loadSignatures() {
  const r = await run(() => post("/api/ws/signatures")); if (!r) return;
  $("sigList").innerHTML = r.items.map(s => `<div class="sig" data-id="${s.id}"><img src="${s.data}" alt="توقيع"><button class="quiet danger" data-del="${s.id}" title="حذف">${icon("close")}</button></div>`).join("");
  $("sigEmpty").hidden = r.items.length > 0;
}
function switchSigTab(t) {
  sigTab = t;
  for (const b of $("signTabs").children) b.classList.toggle("on", b.dataset.tab === t);
  for (const p of document.querySelectorAll("[data-pane]")) p.hidden = p.dataset.pane !== t;
  $("sigKeepRow").hidden = t === "saved"; $("signGo").hidden = t === "saved";
  if (t === "draw") setupPad();
}
$("signTabs").addEventListener("click", e => { const b = e.target.closest("button"); if (b) switchSigTab(b.dataset.tab); });
$("sigList").addEventListener("click", async e => {
  const del = e.target.closest("[data-del]");
  if (del) { e.stopPropagation(); await run(() => post("/api/ws/signature_delete", { id: del.dataset.del })); return loadSignatures(); }
  const s = e.target.closest(".sig"); if (!s) return;
  const im = s.querySelector("img"); usePlacing(im.src, im.naturalWidth, im.naturalHeight); $("signDlg").close();
});
function setupPad() {
  const c = $("sigPad"); sigCtx = c.getContext("2d");
  if (c.dataset.ready) return;
  c.dataset.ready = 1; let down = false, last = null;
  const pos = e => { const r = c.getBoundingClientRect(); return [(e.clientX - r.left) * c.width / r.width, (e.clientY - r.top) * c.height / r.height]; };
  c.addEventListener("pointerdown", e => { down = true; last = pos(e); c.setPointerCapture(e.pointerId); });
  c.addEventListener("pointermove", e => {
    if (!down) return; const p = pos(e);
    sigCtx.strokeStyle = sigColor; sigCtx.lineWidth = 5; sigCtx.lineCap = "round"; sigCtx.lineJoin = "round";
    sigCtx.beginPath(); sigCtx.moveTo(...last); sigCtx.lineTo(...p); sigCtx.stroke(); last = p; sigDrawn = true;
  });
  c.addEventListener("pointerup", () => down = false);
}
$("sigClear").onclick = () => { sigCtx.clearRect(0, 0, $("sigPad").width, $("sigPad").height); sigDrawn = false; };
document.querySelectorAll("[data-sigc]").forEach(b => b.onclick = () => {
  sigColor = b.dataset.sigc; document.querySelectorAll("[data-sigc]").forEach(x => x.classList.toggle("on", x === b));
});
function trimCanvas(c) {
  const ctx = c.getContext("2d"), { width, height } = c, d = ctx.getImageData(0, 0, width, height).data;
  let x0 = width, y0 = height, x1 = 0, y1 = 0;
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) if (d[(y * width + x) * 4 + 3] > 10) {
    if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
  }
  if (x1 <= x0) return null;
  const pad = 8, out = document.createElement("canvas");
  out.width = x1 - x0 + pad * 2; out.height = y1 - y0 + pad * 2;
  out.getContext("2d").drawImage(c, x0 - pad, y0 - pad, out.width, out.height, 0, 0, out.width, out.height);
  return out;
}
function typedCanvas() {
  const text = $("typedSig").value.trim(); if (!text) return null;
  const c = document.createElement("canvas"); c.width = 1400; c.height = 300;
  const ctx = c.getContext("2d"); ctx.fillStyle = sigColor; ctx.textBaseline = "middle"; ctx.direction = "rtl"; ctx.textAlign = "center";
  ctx.font = `110px "${$("typedFont").value}"`; ctx.fillText(text, 700, 150);
  return trimCanvas(c);
}
$("sigUpload").onclick = async () => {
  const r = await run(() => post("/api/ws/pick_image")); if (!r || r.cancelled) return;
  uploaded = await whiteToAlpha(r.image); $("sigUploaded").src = uploaded.data; $("sigUploaded").hidden = false;
};
function whiteToAlpha(src) {
  return new Promise(res => {
    const im = new Image();
    im.onload = () => {
      const c = document.createElement("canvas"); c.width = im.naturalWidth; c.height = im.naturalHeight;
      const ctx = c.getContext("2d"); ctx.drawImage(im, 0, 0);
      const d = ctx.getImageData(0, 0, c.width, c.height);
      for (let i = 0; i < d.data.length; i += 4) {
        const m = Math.min(d.data[i], d.data[i + 1], d.data[i + 2]);
        if (m > 235) d.data[i + 3] = 0; else if (m > 200) d.data[i + 3] = Math.min(d.data[i + 3], (235 - m) * 7);
      }
      ctx.putImageData(d, 0, 0);
      const t = trimCanvas(c) || c;
      res({ data: t.toDataURL("image/png"), w: t.width, h: t.height });
    };
    im.src = src;
  });
}
$("signGo").onclick = async () => {
  let c = null, data = null, w = 0, h = 0;
  if (sigTab === "draw") { if (!sigDrawn) return toast("ارسم التوقيع أولاً", true); c = trimCanvas($("sigPad")); }
  else if (sigTab === "type") { c = typedCanvas(); if (!c) return toast("اكتب الاسم أولاً", true); }
  else if (sigTab === "upload") { if (!uploaded) return toast("اختر صورة أولاً", true); ({ data, w, h } = uploaded); }
  if (c) { data = c.toDataURL("image/png"); w = c.width; h = c.height; }
  if ($("sigKeep").checked) await run(() => post("/api/ws/signature_save", { image: data }));
  $("signDlg").close(); usePlacing(data, w, h);
};
function usePlacing(data, w, h) {
  S.placing = { data, w: w || 300, h: h || 100 };
  if (S.mode !== "sign" && S.mode !== "edit") S.mode = "sign";
  renderModes(); renderToolbar(); applyCursor();
  toast("اضغط على الصفحة مكان التوقيع، أو اسحب لتحديد حجمه");
}
async function pickImage(forTool) {
  const r = await run(() => post("/api/ws/pick_image")); if (!r || r.cancelled) return;
  const im = forTool === "stampimg" ? await whiteToAlpha(r.image) : { data: r.image, w: r.w, h: r.h };
  S.tool = forTool; S.placing = im; renderToolbar(); applyCursor();
  toast("اضغط على الصفحة مكان الصورة، أو اسحب لتحديد حجمها");
}
