/* MHMD — الطباعة بحجم ورق مختار (A4، A3…)، قص الفراغ الأبيض، ونمط الهويات. */
"use strict";

const PAPERS = { A3: [297, 420], A4: [210, 297], A5: [148, 210], B4: [250, 353], B5: [176, 250], Letter: [215.9, 279.4], Legal: [215.9, 355.6] };
const PT_MM = 25.4 / 72;

/* ================================================================ نافذة الطباعة */
const P = { pages: [], i: 0, orient: "auto", fit: "fit", area: "full", boxes: {}, auto: {}, global: null };

function openPrint() {
  if (!hasDoc()) return toast("افتح ملفاً أولاً", true);
  finishEditIfAny();
  const sel = S.selected.size > 1;
  $("pdScope").querySelector("[value=sel]").disabled = !sel;
  $("pdScope").querySelector("[value=sel]").textContent = sel ? `المحددة (${S.selected.size})` : "المحددة";
  $("pdScope").value = sel ? "sel" : "all";
  $("pdRangeF").hidden = true;
  P.boxes = {}; P.global = null; P.area = "full"; P.auto = {};
  setSeg("pdArea", "full"); setSeg("pdOrient", P.orient); setSeg("pdFit", P.fit);
  const saved = S.settings.paper; if (saved && PAPERS[saved]) $("pdPaperSel").value = saved;
  printScope();
  const cur = P.pages.findIndex(p => p.uid === S.current);
  P.i = cur >= 0 ? cur : 0;
  cropMode(false);
  $("printDlg").showModal();
  drawPreview();
  renderPrinterBox("pd");
}
$("printBtn").onclick = openPrint;

function setSeg(id, v) { $(id).querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.v === v)); }
function parseRange(text, count) {
  const out = new Set();
  for (const part of text.split(/[,،\s]+/).filter(Boolean)) {
    const m = part.match(/^(\d+)(?:-(\d+))?$/); if (!m) continue;
    let a = +m[1], b = m[2] ? +m[2] : a; if (a > b) [a, b] = [b, a];
    for (let n = Math.max(1, a); n <= Math.min(count, b); n++) out.add(n - 1);
  }
  return [...out].sort((x, y) => x - y);
}
function printScope() {
  const all = S.ws.pages, v = $("pdScope").value;
  if (v === "cur") P.pages = all.filter(p => p.uid === S.current);
  else if (v === "sel") P.pages = all.filter(p => S.selected.has(p.uid));
  else if (v === "range") P.pages = parseRange($("pdRange").value, all.length).map(i => all[i]);
  else P.pages = all.slice();
  if (!P.pages.length && v !== "range") P.pages = all.slice();
  P.i = Math.min(P.i, Math.max(0, P.pages.length - 1));
}
const curPage = () => P.pages[P.i];

/* جزء الصفحة المطلوب لصفحة: [x0,y0,x1,y1] نسباً، أو null للصفحة كاملة */
function boxFor(p) {
  if (!p) return null;
  if (P.area === "auto") return P.auto[p.uid] || null;
  if (P.area === "pick") return ($("pdAll").checked ? P.global : P.boxes[p.uid]) || null;
  return null;
}
async function ensureAuto(p) {
  if (P.area !== "auto" || !p || p.uid in P.auto) return;
  P.auto[p.uid] = null;
  try { const r = await post("/api/ws/print_box", { uid: p.uid }); P.auto[p.uid] = r.box; } catch (e) { /* الصفحة كاملة */ }
  drawPreview();
}

function paperFor(p) {
  const [W, H] = PAPERS[$("pdPaperSel").value] || PAPERS.A4, b = boxFor(p) || [0, 0, 1, 1];
  const w = p.w * (b[2] - b[0]), h = p.h * (b[3] - b[1]);
  const land = P.orient === "auto" ? w > h : P.orient === "landscape";
  return { W: land ? H : W, H: land ? W : H, w, h, b };
}

function drawPreview() {
  const p = curPage();
  $("pdPos").textContent = P.pages.length ? `${P.i + 1} من ${P.pages.length}` : "لا توجد صفحات";
  $("pdPrev").disabled = P.i <= 0; $("pdNext").disabled = P.i >= P.pages.length - 1;
  $("pdGo").disabled = $("pdSave").disabled = !P.pages.length;
  if (!p) { $("pdPaper").style.visibility = "hidden"; return; }
  $("pdPaper").style.visibility = "";
  ensureAuto(p);
  const { W, H, w, h, b } = paperFor(p), m = +$("pdMargin").value;
  const stage = $("pdStage"), k = Math.min((stage.clientWidth - 24) / W, (stage.clientHeight - 24) / H);
  const paper = $("pdPaper"); paper.style.width = W * k + "px"; paper.style.height = H * k + "px";
  const aw = (W - 2 * m) * k, ah = (H - 2 * m) * k;
  let s = P.fit === "actual" ? PT_MM * k : P.fit === "fill" ? Math.max(aw / w, ah / h) : Math.min(aw / w, ah / h);
  const cw = w * s, ch = h * s, clip = $("pdClip");
  Object.assign(clip.style, { width: cw + "px", height: ch + "px", left: m * k + (aw - cw) / 2 + "px", top: m * k + (ah - ch) / 2 + "px" });
  const img = $("pdImg");
  const src = imgUrl(p, 1000); if (img.getAttribute("src") !== src) img.src = src;
  Object.assign(img.style, { width: p.w * s + "px", height: p.h * s + "px", left: -b[0] * p.w * s + "px", top: -b[1] * p.h * s + "px" });
  $("pdSize").textContent = `${$("pdPaperSel").value} ${W > H ? "عرضي" : "طولي"}`;
  if (!$("pdCrop").hidden) drawCrop();
}

$("pdPrev").onclick = () => { if (P.i > 0) { P.i--; drawPreview(); } };
$("pdNext").onclick = () => { if (P.i < P.pages.length - 1) { P.i++; drawPreview(); } };
$("pdOrient").onclick = e => { const b = e.target.closest("button"); if (!b) return; P.orient = b.dataset.v; setSeg("pdOrient", P.orient); drawPreview(); };
$("pdFit").onclick = e => { const b = e.target.closest("button"); if (!b) return; P.fit = b.dataset.v; setSeg("pdFit", P.fit); drawPreview(); };
$("pdPaperSel").onchange = () => { saveSetting({ paper: $("pdPaperSel").value }); drawPreview(); };
$("pdMargin").onchange = drawPreview;
$("pdScope").onchange = () => { $("pdRangeF").hidden = $("pdScope").value !== "range"; if (!$("pdRangeF").hidden) $("pdRange").focus(); printScope(); drawPreview(); };
$("pdRange").oninput = () => { printScope(); drawPreview(); };
$("pdArea").onclick = e => {
  const b = e.target.closest("button"); if (!b) return;
  P.area = b.dataset.v; setSeg("pdArea", P.area);
  $("pdAllRow").hidden = P.area !== "pick" || P.pages.length < 2;
  cropMode(P.area === "pick");
  drawPreview();
};
$("pdAll").onchange = () => { const p = curPage(); if ($("pdAll").checked && p && P.boxes[p.uid]) P.global = P.boxes[p.uid]; drawPreview(); };

/* تحديد جزء بالماوس */
function cropMode(on) {
  $("pdCrop").hidden = !on; $("pdPaper").hidden = on; $("pdAreaNote").hidden = !on;
  if (on) drawCrop();
}
function drawCrop() {
  const p = curPage(); if (!p) return;
  const img = $("pdCropImg"), src = imgUrl(p, 1000);
  if (img.getAttribute("src") !== src) img.src = src;
  const stage = $("pdStage"), k = Math.min((stage.clientWidth - 24) / p.w, (stage.clientHeight - 24) / p.h);
  const box = $("pdCropBox"); box.style.width = p.w * k + "px"; box.style.height = p.h * k + "px";
  const b = ($("pdAll").checked ? P.global : P.boxes[p.uid]), sel = $("pdSel");
  sel.hidden = !b;
  if (b) Object.assign(sel.style, { left: b[0] * 100 + "%", top: b[1] * 100 + "%", width: (b[2] - b[0]) * 100 + "%", height: (b[3] - b[1]) * 100 + "%" });
}
let cropDrag = null;
$("pdCropBox").addEventListener("pointerdown", e => {
  const r = $("pdCropBox").getBoundingClientRect();
  cropDrag = { r, x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height };
  $("pdCropBox").setPointerCapture(e.pointerId); e.preventDefault();
});
$("pdCropBox").addEventListener("pointermove", e => {
  if (!cropDrag) return;
  const { r } = cropDrag, cl = v => Math.min(1, Math.max(0, v));
  const x = cl((e.clientX - r.left) / r.width), y = cl((e.clientY - r.top) / r.height);
  const b = [Math.min(x, cropDrag.x), Math.min(y, cropDrag.y), Math.max(x, cropDrag.x), Math.max(y, cropDrag.y)];
  const p = curPage(); if ($("pdAll").checked) P.global = b; else P.boxes[p.uid] = b;
  drawCrop();
});
$("pdCropBox").addEventListener("pointerup", () => {
  if (!cropDrag) return; cropDrag = null;
  const p = curPage(), b = $("pdAll").checked ? P.global : P.boxes[p.uid];
  if (b && (b[2] - b[0] < 0.03 || b[3] - b[1] < 0.03)) { if ($("pdAll").checked) P.global = null; else delete P.boxes[p.uid]; drawCrop(); return; }
  if (b) { cropMode(false); drawPreview(); $("pdAreaNote").hidden = false; $("pdAreaNote").textContent = "هذا الجزء سيملأ الورقة. لتغييره اضغط «تحديد بالماوس» مرة ثانية."; }
});

function printBody(save) {
  const boxes = {};
  for (const p of P.pages) {
    if (P.area === "auto") boxes[p.uid] = "auto";
    else if (P.area === "pick") { const b = boxFor(p); if (b) boxes[p.uid] = b; }
  }
  return { uids: P.pages.map(p => p.uid), paper: $("pdPaperSel").value, orient: P.orient, fit: P.fit, margin: +$("pdMargin").value, boxes, save };
}
$("pdGo").onclick = () => run(async () => {
  if (!P.pages.length) return;
  $("pdGo").disabled = true;
  try {
    toast(`جارٍ تجهيز ${pagesWord(P.pages.length)} للطباعة…`);
    const r = await post("/api/ws/print", printBody(false));
    const opts = printerOpts("pd");
    $("printDlg").close();
    await sendJob(r, opts, S.ws.name || "MHMD");
  } finally { $("pdGo").disabled = false; }
});
$("pdSys").onclick = () => run(async () => {
  if (!P.pages.length) return;
  toast(`جارٍ تجهيز ${pagesWord(P.pages.length)} للطباعة…`);
  const r = await post("/api/ws/print", printBody(false));
  $("printDlg").close(); await printJob(r);
});
$("pdSave").onclick = () => run(async () => {
  const r = await post("/api/ws/print", printBody(true));
  if (r.cancelled) return;
  $("printDlg").close();
  toast(`حُفظ ${pagesWord(r.count)} بحجم ${$("pdPaperSel").value}: ${r.saved}`);
});
window.addEventListener("resize", () => { if ($("printDlg").open) drawPreview(); });

/* ================================================================ الطابعة: اختيارها وإعداداتها داخل البرنامج */
const PRN = { list: null, native: false };
async function loadPrinters() {
  if (PRN.list) return PRN;
  try { const r = await post("/api/ws/printers"); PRN.list = r.printers || []; PRN.native = !!r.native; }
  catch (e) { PRN.list = []; PRN.native = false; }
  return PRN;
}
async function renderPrinterBox(prefix) {
  const box = document.querySelector(`.printer-box[data-for="${prefix}"]`); if (!box) return;
  await loadPrinters();
  document.querySelectorAll(".pd-sys").forEach(x => x.hidden = !PRN.native);
  if (!PRN.native) { box.innerHTML = ""; return; }
  const st = S.settings || {}, chosen = PRN.list.find(p => p.name === st.printer) || PRN.list[0];
  box.innerHTML = `<label class="field"><span>الطابعة</span><select class="prn-name">${PRN.list.map(p =>
      `<option value="${esc(p.name)}" ${p === chosen ? "selected" : ""}>${esc(p.name)}${p.default ? " (الافتراضية)" : ""}</option>`).join("")}</select></label>
    <div class="row">
      <label class="field"><span>عدد النسخ</span><input type="number" class="prn-copies" min="1" max="99" value="1"></label>
      <label class="field"><span>الوجهين</span><select class="prn-duplex">
        <option value="">وجه واحد</option><option value="long">الوجهين (قلب جانبي)</option><option value="short">الوجهين (قلب من فوق)</option></select></label>
    </div>
    <div class="field"><span>الألوان</span><div class="seg prn-color"><button data-v="1">ملون</button><button data-v="0">أبيض وأسود</button></div></div>`;
  const dup = box.querySelector(".prn-duplex"); dup.value = st.printDuplex || "";
  const setColor = v => box.querySelectorAll(".prn-color button").forEach(b => b.classList.toggle("on", b.dataset.v === v));
  setColor(st.printColor === "0" ? "0" : "1");
  const sync = () => {
    const p = PRN.list.find(x => x.name === box.querySelector(".prn-name").value) || {};
    dup.disabled = !p.duplex; if (!p.duplex) dup.value = "";
    dup.title = p.duplex ? "" : "هذه الطابعة ما تدعم الطباعة على الوجهين";
    box.querySelectorAll(".prn-color button").forEach(b => { b.disabled = !p.color && b.dataset.v === "1"; });
    if (!p.color) setColor("0");
  };
  box.querySelector(".prn-name").onchange = sync;
  box.querySelector(".prn-color").onclick = e => { const b = e.target.closest("button"); if (b && !b.disabled) setColor(b.dataset.v); };
  sync();
}
function printerOpts(prefix) {
  const box = document.querySelector(`.printer-box[data-for="${prefix}"]`);
  if (!PRN.native || !box || !box.querySelector(".prn-name")) return null;
  const color = (box.querySelector(".prn-color .on") || {}).dataset;
  return { printer: box.querySelector(".prn-name").value, copies: Math.max(1, Math.min(99, +box.querySelector(".prn-copies").value || 1)),
           duplex: box.querySelector(".prn-duplex").value, color: !color || color.v !== "0" };
}
/* يرسل المهمة للطابعة المختارة مباشرة، أو لنافذة الطباعة إن ما فيه طباعة مباشرة */
async function sendJob(r, opts, title) {
  if (!opts) return printJob(r);
  saveSetting({ printer: opts.printer, printDuplex: opts.duplex, printColor: opts.color ? "1" : "0" });
  toast(`جارٍ الإرسال إلى ${opts.printer}…`);
  const done = await post("/api/ws/print_native", { job: r.job, title, ...opts });
  toast(`أُرسلت ${pagesWord(done.printed)} إلى ${done.printer}`);
}

/* الطباعة نفسها: صفحات بدقة الطابعة في إطار مخفي، وكل ورقة بحجمها (CSS @page) */
async function printJob(r) {
  const sizes = [...new Set(r.pages.map(([w, h]) => `${w}x${h}`))];
  const css = sizes.map((s, i) => { const [w, h] = s.split("x"); return `@page s${i}{size:${w}mm ${h}mm;margin:0}.s${i}{page:s${i};width:${w}mm;height:${h}mm}`; }).join("");
  const body = r.pages.map(([w, h], i) => `<div class="sh s${sizes.indexOf(`${w}x${h}`)}"><img src="/api/print/page?job=${r.job}&i=${i}&t=${window.TOKEN}"></div>`).join("");
  const html = `<!doctype html><html><head><meta charset="utf-8"><style>@page{margin:0}html,body{margin:0;padding:0}${css}
    .sh{overflow:hidden;break-after:page;page-break-after:always}.sh:last-child{break-after:auto;page-break-after:auto}.sh img{display:block;width:100%;height:100%}</style></head><body>${body}</body></html>`;
  document.querySelectorAll("iframe.printframe").forEach(f => f.remove());
  const f = document.createElement("iframe");
  f.className = "printframe"; f.setAttribute("aria-hidden", "true");
  f.style.cssText = "position:fixed;left:-9999px;top:0;width:800px;height:600px;border:0;visibility:hidden";
  await new Promise(res => { f.onload = res; f.srcdoc = html; document.body.appendChild(f); });
  const imgs = [...f.contentDocument.images];
  await Promise.all(imgs.map(i => i.complete ? 0 : new Promise(res => { i.onload = i.onerror = res; })));
  if (imgs.some(i => !i.naturalWidth)) throw new Error("تعذر تجهيز بعض الصفحات للطباعة");
  f.contentWindow.focus();
  f.contentWindow.print();
  setTimeout(() => f.remove(), 5 * 60 * 1000);
}

/* ================================================================ الهويات والمستندات على ورقة وحدة */
/* items: [{type:"card", front, back}, {type:"doc", doc}] — كل خانة: صورة مقصوصة (key, corners, rotate) أو PDF (key, page) */
const ID = { items: [{ type: "card", front: null, back: null }], scale: "1", layout: "side", pos: "top" };
const SLOT_NAME = { front: "الوجه", back: "الظهر", doc: "المستند" };

function openIdCard() {
  finishEditIfAny();
  renderIdList(); idPreview();
  $("idDlg").showModal();
  renderPrinterBox("id");
}
const slotOf = (i, side) => ID.items[i] && ID.items[i][side];
function itemTitle(i) {
  const it = ID.items[i], n = ID.items.slice(0, i + 1).filter(x => x.type === it.type).length;
  return it.type === "card" ? `البطاقة ${n}` : `مستند ${n}`;
}
function renderIdList() {
  $("idList").innerHTML = ID.items.map((it, i) => `<section class="id-item" data-i="${i}">
      <div class="id-item-head"><b>${itemTitle(i)}</b><span class="spring"></span>
        ${i > 0 ? `<button class="ico" data-act="up" title="تحريك لفوق">${icon("prev")}</button>` : ""}
        ${ID.items.length > 1 ? `<button class="ico" data-act="drop" title="حذف ${itemTitle(i)}">${icon("close")}</button>` : ""}</div>
      <div class="id-slots ${it.type}">${(it.type === "card" ? ["front", "back"] : ["doc"]).map(side =>
        `<div class="id-slot" data-i="${i}" data-side="${side}"></div>`).join("")}</div></section>`).join("");
  ID.items.forEach((it, i) => (it.type === "card" ? ["front", "back"] : ["doc"]).forEach(side => renderSlot(i, side)));
}
function slotBox(i, side) { return document.querySelector(`#idList .id-slot[data-i="${i}"][data-side="${side}"]`); }
function renderSlot(i, side) {
  const box = slotBox(i, side), c = slotOf(i, side); if (!box) return;
  const name = SLOT_NAME[side];
  if (!c) {
    box.innerHTML = side === "doc"
      ? `<div class="id-empty row">${icon("layers")}<p>صورة أو PDF (يبقى نصه حاداً) — اسحبه هنا</p>
          <button data-act="file">${icon("image")}صورة أو PDF…</button>
          ${hasDoc() ? `<button data-act="page">${icon("pages")}الصفحة الحالية من الملف المفتوح</button>` : ""}</div>`
      : `<div class="id-empty"><b>${name}</b>${icon("id")}<p>اسحب صورة ${name} هنا</p>
          <button data-act="file">${icon("image")}اختيار صورة…</button>
          ${hasDoc() ? `<button data-act="page" title="صفحة سكانر فيها البطاقة">${icon("scan")}من الصفحة الحالية</button>` : ""}</div>`;
    return;
  }
  if (c.kind === "pdf") {
    box.innerHTML = `<div class="id-head"><span class="spring"></span><button class="ico" data-act="clear" title="إزالة">${icon("trash")}</button></div>
      <div class="id-pdf"><img src="${c.preview}" alt=""><div><b>${esc(c.name || "PDF")}</b>
        ${c.pages > 1 ? `<label class="field"><span>الصفحة (من ${c.pages})</span><input type="number" min="1" max="${c.pages}" value="${c.page + 1}" data-act="pdfpage"></label>` : ""}
        <p class="hint">بنسبته الحقيقية في المكان الباقي من الورقة، وإن ما كفى ياخذ ورقة ثانية بحجمه الكامل.</p></div></div>`;
    return;
  }
  box.innerHTML = `<div class="id-head">${side === "doc" ? "" : `<b>${name}</b>`}<span class="spring"></span>
      <button class="ico" data-act="rot" title="تدوير">${icon("rotr")}</button>
      ${c.cards ? `<button class="ico" data-act="auto" title="اكتشاف الحواف تلقائياً">${icon("scan")}</button>` : ""}
      <button class="ico" data-act="full" title="الصورة كاملة بدون قص">${icon("fit")}</button>
      <button class="ico" data-act="clear" title="إزالة">${icon("trash")}</button></div>
    <div class="id-stage"><div class="id-img"><img src="${c.preview}" alt="" draggable="false">
      <svg viewBox="0 0 1000 1000" preserveAspectRatio="none"><polygon></polygon></svg>
      ${[0, 1, 2, 3].map(k => `<i class="h" data-c="${k}" title="زاوية"></i>`).join("")}
      ${[0, 1, 2, 3].map(k => `<i class="h m" data-e="${k}" title="اسحب الضلع كاملاً"></i>`).join("")}</div></div>
    <p class="hint">اسحب الزوايا، أو منتصف أي ضلع لتحريك الضلع كله${c.rotate ? ` · مدوّرة ${c.rotate}°` : ""}</p>`;
  drawCorners(i, side);
}
function drawCorners(i, side) {
  const box = slotBox(i, side), c = slotOf(i, side); if (!box || !c || !c.corners) return;
  box.querySelector("polygon").setAttribute("points", c.corners.map(([x, y]) => `${x * 1000},${y * 1000}`).join(" "));
  box.querySelectorAll(".h[data-c]").forEach(h => { const [x, y] = c.corners[+h.dataset.c]; h.style.left = x * 100 + "%"; h.style.top = y * 100 + "%"; });
  box.querySelectorAll(".h[data-e]").forEach(h => {
    const e = +h.dataset.e, a = c.corners[e], b = c.corners[(e + 1) % 4];
    h.style.left = (a[0] + b[0]) * 50 + "%"; h.style.top = (a[1] + b[1]) * 50 + "%";
    h.classList.toggle("v", e % 2 === 1);
  });
}
async function loadSlot(i, side, req) {
  const it = ID.items[i]; if (!it) return;
  if (side === "doc") {
    const r = await post("/api/ws/id_extra", req); if (r.cancelled) return;
    it.doc = r.kind === "pdf" ? { key: r.key, kind: "pdf", pages: r.pages, page: 0, name: r.name, preview: r.preview }
      : { key: r.key, kind: "image", preview: r.preview, cards: r.cards.length > 1 ? r.cards.slice(1) : null, corners: r.cards[0], rotate: 0 };
    renderSlot(i, side); return idPreview();
  }
  const r = await post("/api/ws/id_load", req);
  if (r.cancelled) return;
  const same = side === "back" && it.front && it.front.key && req.uid && it.front.uid === req.uid && r.cards.length > 1;
  it[side] = { key: r.key, preview: r.preview, cards: r.cards, corners: r.cards[same ? 1 : 0], rotate: 0, uid: req.uid };
  // صفحة سكانر فيها البطاقتين: الظهر يتعبأ تلقائياً من نفس الصفحة
  if (side === "front" && !it.back && r.cards.length > 1) {
    it.back = { key: r.key, preview: r.preview, cards: r.cards, corners: r.cards[1], rotate: 0, uid: req.uid };
    renderSlot(i, "back"); toast("لقيت الوجه والظهر بنفس الصورة");
  }
  renderSlot(i, side); idPreview();
}
$("idAddCard").onclick = () => {
  const firstDoc = ID.items.findIndex(x => x.type === "doc");          // البطاقات قبل المستندات
  ID.items.splice(firstDoc < 0 ? ID.items.length : firstDoc, 0, { type: "card", front: null, back: null });
  renderIdList(); idPreview();
  const i = firstDoc < 0 ? ID.items.length - 1 : firstDoc;
  const el = document.querySelector(`#idList .id-item[data-i="${i}"]`); if (el) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
};
$("idAddDoc").onclick = () => {
  ID.items.push({ type: "doc", doc: null }); renderIdList(); idPreview();
  const el = $("idList").lastElementChild; if (el) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
};
$("idList").addEventListener("click", e => run(async () => {
  const b = e.target.closest("button[data-act]"); if (!b) return;
  const item = b.closest(".id-item"), i = +item.dataset.i, a = b.dataset.act;
  if (a === "drop") { ID.items.splice(i, 1); if (!ID.items.length) ID.items.push({ type: "card", front: null, back: null }); renderIdList(); return idPreview(); }
  if (a === "up") { [ID.items[i - 1], ID.items[i]] = [ID.items[i], ID.items[i - 1]]; renderIdList(); return idPreview(); }
  const slot = b.closest(".id-slot"); if (!slot) return;
  const side = slot.dataset.side, c = slotOf(i, side);
  if (a === "file") return loadSlot(i, side, { source: "file" });
  if (a === "page") return loadSlot(i, side, { source: "page", uid: S.current });
  if (a === "clear") { ID.items[i][side] = null; renderSlot(i, side); return idPreview(); }
  if (!c) return;
  if (a === "rot") c.rotate = (c.rotate + 90) % 360;
  if (a === "auto" && c.cards) {
    const other = ID.items[i][side === "back" ? "front" : "back"];
    c.corners = c.cards[c.cards.length > 1 && side === "back" && other && other.key === c.key ? 1 : 0];
  }
  if (a === "full") c.corners = [[0, 0], [1, 0], [1, 1], [0, 1]];
  renderSlot(i, side); idPreview();
}));
$("idList").addEventListener("change", e => run(async () => {
  const inp = e.target.closest("[data-act=pdfpage]"); if (!inp) return;
  const i = +inp.closest(".id-item").dataset.i, c = ID.items[i].doc; if (!c) return;
  c.page = Math.max(0, Math.min(c.pages - 1, (+inp.value || 1) - 1));
  const r = await post("/api/ws/id_extra_page", { key: c.key, page: c.page });
  c.preview = r.preview; const img = slotBox(i, "doc").querySelector(".id-pdf img"); if (img) img.src = r.preview;
  idPreview();
}));
/* سحب صورة من ويندوز على أي خانة */
["dragenter", "dragover"].forEach(t => $("idList").addEventListener(t, e => {
  const slot = e.target.closest(".id-slot"); if (!slot) return;
  e.preventDefault(); e.stopPropagation(); slot.classList.add("over");
}));
$("idList").addEventListener("dragleave", e => { const slot = e.target.closest(".id-slot"); if (slot && !slot.contains(e.relatedTarget)) slot.classList.remove("over"); });
$("idList").addEventListener("drop", e => {
  const slot = e.target.closest(".id-slot"); if (!slot) return;
  e.preventDefault(); e.stopPropagation(); slot.classList.remove("over");
  const f = e.dataTransfer && e.dataTransfer.files[0]; if (!f) return;
  const rd = new FileReader(), i = +slot.dataset.i, side = slot.dataset.side;
  rd.onload = () => run(() => loadSlot(i, side, { source: "data", data: rd.result, name: f.name }));
  rd.readAsDataURL(f);
});
/* مقابض الزوايا والأضلاع */
let idDrag = null;
$("idList").addEventListener("pointerdown", e => {
  const h = e.target.closest(".id-slot .h"); if (!h) return;
  const slot = h.closest(".id-slot"), i = +slot.dataset.i, side = slot.dataset.side, c = slotOf(i, side); if (!c) return;
  const r = slot.querySelector(".id-img").getBoundingClientRect();
  idDrag = h.dataset.e !== undefined
    ? { i, side, e: +h.dataset.e, r, x: e.clientX, y: e.clientY, orig: c.corners.map(p => p.slice()) }
    : { i, side, k: +h.dataset.c, r };
  h.setPointerCapture(e.pointerId); e.preventDefault();
});
$("idList").addEventListener("pointermove", e => {
  if (!idDrag) return;
  const cl = v => Math.min(1, Math.max(0, v)), c = slotOf(idDrag.i, idDrag.side); if (!c) return;
  if (idDrag.e !== undefined) {                       // الضلع كله: الزاويتان على طرفيه تتحركان معاً
    const dx = (e.clientX - idDrag.x) / idDrag.r.width, dy = (e.clientY - idDrag.y) / idDrag.r.height;
    for (const k of [idDrag.e, (idDrag.e + 1) % 4]) c.corners[k] = [cl(idDrag.orig[k][0] + dx), cl(idDrag.orig[k][1] + dy)];
  } else c.corners[idDrag.k] = [cl((e.clientX - idDrag.r.left) / idDrag.r.width), cl((e.clientY - idDrag.r.top) / idDrag.r.height)];
  drawCorners(idDrag.i, idDrag.side);
});
$("idList").addEventListener("pointerup", () => { if (idDrag) { idDrag = null; idPreview(); } });

["idScale", "idLayout", "idPos"].forEach(id => $(id).onclick = e => {
  const b = e.target.closest("button"); if (!b) return;
  setSeg(id, b.dataset.v); ID[{ idScale: "scale", idLayout: "layout", idPos: "pos" }[id]] = b.dataset.v; idPreview();
});
["idPaper", "idBorder", "idEnhance"].forEach(id => $(id).onchange = idPreview);

function idBody(out) {
  const crop = c => c && (c.kind === "pdf" ? { key: c.key, page: c.page } : { key: c.key, corners: c.corners, rotate: c.rotate });
  const items = ID.items.map(it => it.type === "card" ? { type: "card", front: crop(it.front), back: crop(it.back) } : { type: "doc", ...(crop(it.doc) || {}) })
    .filter(it => it.type === "card" ? it.front || it.back : it.key);
  return { items, scale: +ID.scale, layout: ID.layout, position: ID.pos,
           paper: $("idPaper").value, border: $("idBorder").checked, enhance: $("idEnhance").checked, out, dpi: 60 };
}
let idTimer = 0, idSeq = 0;
function idPreview() {
  const has = idBody("x").items.length > 0;
  $("idPrint").disabled = $("idSave").disabled = $("idOpen").disabled = !has;
  $("idPrev").hidden = !has; $("idPrevEmpty").hidden = has;
  document.querySelectorAll(".id-sheet img.more").forEach(x => x.remove());
  clearTimeout(idTimer); if (!has) return;
  idTimer = setTimeout(async () => {
    const seq = ++idSeq;
    try {
      const r = await post("/api/ws/id_build", idBody("preview")); if (seq !== idSeq) return;
      $("idPrev").src = r.image;
      document.querySelectorAll(".id-sheet img.more").forEach(x => x.remove());
      (r.images || []).slice(1).forEach(src => { const im = new Image(); im.className = "more"; im.src = src; im.alt = "الورقة التالية"; $("idPrev").parentElement.appendChild(im); });
      $("idPrev").parentElement.dataset.n = (r.images || [1]).length > 1 ? `${r.images.length} ورقة` : "";
    } catch (e) { toast(e.message, true); }
  }, 200);
}
$("idPrint").onclick = () => run(async () => {
  const r = await post("/api/ws/id_build", idBody("print"));
  const opts = printerOpts("id");
  $("idDlg").close(); await sendJob(r, opts, "هوية");
});
$("idSave").onclick = () => run(async () => {
  const r = await post("/api/ws/id_build", idBody("save"));
  if (!r.cancelled) toast("حُفظت: " + r.saved);
});
$("idOpen").onclick = () => run(async () => {
  const r = await post("/api/ws/id_build", idBody("open"));
  $("idDlg").close(); setWs(r); toast("فُتحت الورقة — تقدر تطبعها أو تحفظها");
});
