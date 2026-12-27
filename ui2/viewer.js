/* MHMD — العرض: الأوضاع، الصفحات (رسم سريع حسب الحاجة)، التكبير، الدرج، شبكة الصفحات، الحفظ. */
"use strict";

/* ================================================================ الأوضاع والأدوات */
const MODES = [
  { id: "read", label: "قراءة", ic: "read" },
  { id: "annotate", label: "تعليق", ic: "comment" },
  { id: "edit", label: "تحرير", ic: "edit" },
  { id: "sign", label: "توقيع", ic: "sign" },
  { id: "pages", label: "الصفحات", ic: "pages" },
];
const TOOLS = {
  annotate: [
    { id: "highlight", label: "تظليل", ic: "highlight", kind: "drag", hint: "اسحب فوق النص" },
    { id: "underline", label: "تسطير", ic: "underline", kind: "drag", hint: "اسحب فوق النص" },
    { id: "strike", label: "شطب", ic: "strike", kind: "drag", hint: "اسحب فوق النص" },
    { id: "note", label: "ملاحظة", ic: "note", kind: "click", hint: "اضغط مكان الملاحظة" },
    { id: "ink", label: "قلم", ic: "pen", kind: "ink", hint: "ارسم بالماوس" },
    { id: "rect", label: "مستطيل", ic: "rect", kind: "drag" },
    { id: "ellipse", label: "دائرة", ic: "ellipse", kind: "drag" },
    { id: "arrow", label: "سهم", ic: "arrow", kind: "line" },
    { id: "line", label: "خط", ic: "line", kind: "line" },
    { id: "erase", label: "ممحاة", ic: "eraser", kind: "click", hint: "اضغط على تعليق لحذفه" },
  ],
  edit: [
    { id: "text", label: "نص", ic: "text", kind: "drag", hint: "اضغط في أي مكان واكتب" },
    { id: "replace", label: "تعديل نص", ic: "replace", kind: "drag", hint: "اضغط على سطر لتعديله بنفس خطه" },
    { id: "whiteout", label: "تبييض", ic: "whiteout", kind: "drag", hint: "اسحب فوق ما تريد مسحه" },
    { id: "image", label: "صورة", ic: "image", kind: "place", hint: "اختر صورة ثم اسحب مكانها" },
    { id: "redact", label: "إخفاء نهائي", ic: "redact", kind: "drag", hint: "اسحب فوق ما يُحذف نهائياً" },
  ],
  sign: [
    { id: "signature", label: "توقيع", ic: "sign", kind: "place", hint: "اختر التوقيع ثم اضغط مكانه" },
    { id: "stampimg", label: "ختم", ic: "stamp", kind: "place", hint: "اختر صورة الختم ثم اضغط مكانها" },
  ],
};
const COLORS = ["#ffd000", "#7ee081", "#7cc7ff", "#ff9bb3", "#c0262d", "#1f4fd1", "#111111"];
const toolOf = () => (TOOLS[S.mode] || []).find(t => t.id === S.tool);

function setMode(m) {
  finishEditIfAny();
  if (S.mode === m && m !== "read") m = "read";
  S.mode = m; S.placing = null;
  S.tool = m === "edit" ? "text" : m === "annotate" ? "highlight" : m === "sign" ? "signature" : null;
  chromeOn();
  setSels([]);
  render();
  if (m === "sign") openSignDialog("signature");
}
function startTool(mode, tool) {
  if (S.mode !== mode) { S.mode = mode; setSels([]); }
  setTool(tool); render();
}
function setTool(id) {
  finishEditIfAny();
  S.tool = id; S.placing = null;
  if (id === "image" || id === "stampimg") pickImage(id);
  if (id === "signature") openSignDialog("signature");
  renderToolbar(); applyCursor();
}
function renderModes() {
  $("modes").innerHTML = MODES.map(m => `<button data-mode="${m.id}" class="${m.id === S.mode ? "on" : ""}" title="${m.label}">${icon(m.ic)}<span>${m.label}</span></button>`).join("")
    + `<i class="bar"></i><button data-act="tools" title="أدوات الملف: علامة مائية، ترقيم، ضغط…">${icon("tools")}<span>أدوات</span></button>`
    + `<button data-act="convert" class="${S.sheet === "convert" ? "on" : ""}" title="تحويل إلى Word و Excel">${icon("word")}<span>تحويل</span></button>`;
}
$("modes").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.mode) return setMode(b.dataset.mode);
  if (b.dataset.act === "tools") return S.sheet === "tools" ? closeSheet() : openSheet("tools");
  if (b.dataset.act === "convert") return S.sheet === "convert" ? closeSheet() : openSheet("convert");
});

function renderToolbar() {
  const bar = $("toolbar");
  let h = "";
  const so = findObj(sel);
  // الأدوات تبقى ظاهرة حتى مع تحديد عنصر (يُضاف بعدها ما يخص العنصر)
  const toolsRow = TOOLS[S.mode] ? TOOLS[S.mode].map(t => `<button data-tool="${t.id}" class="${t.id === S.tool ? "on" : ""}" title="${t.label}">${icon(t.ic)}${t.label}</button>`).join("") + `<i class="bar"></i>` : "";
  if (so && sels.length > 1) {
    h = toolsRow + `<span class="lbl">${sels.length} عناصر</span>
      <button data-align2="right" title="الحواف اليمنى">${icon("al-r")}</button><button data-align2="hcenter" title="توسيط أفقي">${icon("al-c")}</button>
      <button data-align2="left" title="الحواف اليسرى">${icon("al-l")}</button><i class="bar"></i>
      <button data-align2="top">أعلى</button><button data-align2="vcenter">منتصف</button><button data-align2="bottom">أسفل</button><i class="bar"></i>
      <button data-act="objDup">${icon("copy")}تكرار</button><button data-act="objDel" class="danger">${icon("trash")}حذف</button>`;
  } else if (so) {
    const names = { text: "نص", whiteout: "تبييض", image: "صورة", signature: "توقيع", stampimg: "ختم", rect: "مستطيل", ellipse: "دائرة",
      line: "خط", arrow: "سهم", ink: "رسم", note: "ملاحظة", highlight: "تظليل", underline: "تسطير", strike: "شطب" };
    h = toolsRow + `<span class="lbl">${names[so.kind] || "عنصر"}</span>`;
    if (["text", "note"].includes(so.kind)) h += `<button data-act="objEdit">${icon("edit")}تعديل</button>`;
    h += `<button data-act="objDup">${icon("copy")}تكرار</button><button data-act="objDel" class="danger">${icon("trash")}حذف</button>`;
    if (so.color && !["note", "text"].includes(so.kind)) h += `<i class="bar"></i>` + COLORS.map(c => `<button class="sw ${so.color === c ? "on" : ""}" data-objcolor="${c}" style="--c:${c}" aria-label="لون"></button>`).join("");
    if (!toolsRow) h += `<span class="hint">اسحبه لتحريكه، والمقابض لتغيير حجمه</span>`;
  } else if (S.mode === "pages") {
    const n = S.selected.size;
    h = `<button data-act="rotr" ${n ? "" : "disabled"}>${icon("rotr")}تدوير</button>
      <button data-act="rotl" ${n ? "" : "disabled"}>${icon("rotl")}عكس</button>
      <button data-act="del" class="danger" ${n ? "" : "disabled"}>${icon("trash")}حذف</button>
      <button data-act="savesel" ${n ? "" : "disabled"}>${icon("save")}استخراج</button><i class="bar"></i>
      <button data-act="blank">${icon("blank")}صفحة فارغة</button>
      <button data-act="insertf" title="يُضاف بعد الصفحة المحددة، أو في الآخر">${icon("plus")}إضافة ملفات أو صور</button>
      <button data-act="split">${icon("split")}فصل</button><i class="bar"></i>
      <button data-act="all">تحديد الكل</button>
      <span class="hint">${n ? "المحدد: " + n : "اسحب الصفحات لترتيبها، وأفلت ملفات أو صوراً بين أي صفحتين"}</span>
      <i class="bar"></i><button data-act="combine" class="combine" title="${openDocs() > 1 ? `كل الملفات المفتوحة (${openDocs()}) في ملف واحد` : "اختر ملفات تنضاف لهذا الملف"}">${icon("merge")}دمج${openDocs() > 1 ? ` (${openDocs()})` : ""}</button>`;
  } else if (TOOLS[S.mode]) {
    h = TOOLS[S.mode].map(t => `<button data-tool="${t.id}" class="${t.id === S.tool ? "on" : ""}">${icon(t.ic)}${t.label}</button>`).join("");
    if (S.mode === "annotate" && S.tool !== "erase") {
      const key = ["highlight", "underline", "strike"].includes(S.tool) ? "color" : "pen";
      h += `<i class="bar"></i>` + COLORS.map(c => `<button class="sw ${S.style[key] === c ? "on" : ""}" data-color="${c}" data-key="${key}" style="--c:${c}" aria-label="لون"></button>`).join("");
      if (["ink", "rect", "ellipse", "arrow", "line"].includes(S.tool))
        h += `<select id="penWidth" aria-label="السماكة">${[1, 1.5, 2.5, 4, 6].map(w => `<option ${w == S.style.width ? "selected" : ""} value="${w}">${w} نقطة</option>`).join("")}</select>`;
    }
    if (S.mode === "edit") h += `<i class="bar"></i><button data-act="redactWord">${icon("search")}إخفاء كلمة في كل الملف</button>`;
    if (S.mode === "sign") h += `<i class="bar"></i><button data-act="signDlg">اختيار أو رسم توقيع</button>`;
    const t = toolOf();
    let hint = t ? t.hint || "" : "";
    if (t && t.kind === "place") hint = S.placing ? "اسحب مستطيلاً مكانه، أو اضغط لوضعه بحجمه" : (S.tool === "signature" ? "اختر توقيعاً أولاً" : "اختر صورة أولاً");
    if (hint) h += `<span class="hint">${esc(hint)}</span>`;
  }
  bar.innerHTML = h;
  bar.hidden = !h;
}
$("toolbar").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b || b.disabled) return;
  if (b.dataset.tool) return setTool(b.dataset.tool);
  if (b.dataset.color) { S.style[b.dataset.key] = b.dataset.color; return renderToolbar(); }
  if (b.dataset.objcolor) { patchObjs(sels, { color: b.dataset.objcolor }); return renderToolbar(); }
  if (b.dataset.align2) return alignSel(b.dataset.align2);
  const a = b.dataset.act;
  if (a === "objEdit") return editObj(sel);
  if (a === "objDup") return duplicateSel();
  if (a === "objDel") return deleteSel();
  if (a === "rotr") pageEdit("rotate", { angle: 90 });
  if (a === "rotl") pageEdit("rotate", { angle: 270 });
  if (a === "del") pageEdit("delete");
  if (a === "blank") insertBlank();
  if (a === "combine") return combineFiles();
  if (a === "insertf") { const sel = selUids(); const last = sel.length ? sel[sel.length - 1] : null;
    const order = S.ws.pages.map(p => p.uid), i = last ? order.indexOf(last) + 1 : order.length;
    insertFiles(i < order.length ? order[i] : null); }
  if (a === "append") appendFiles();
  if (a === "split") openSheet("split");
  if (a === "savesel") saveSelected();
  if (a === "all") { S.selected = new Set(S.ws.pages.map(p => p.uid)); render(); }
  if (a === "redactWord") openSheet("redactWord");
  if (a === "signDlg") openSignDialog(S.tool);
});
$("toolbar").addEventListener("change", e => { if (e.target.id === "penWidth") S.style.width = +e.target.value; });
function applyCursor() {
  const t = toolOf(), d = $("desk");
  d.classList.toggle("drawing", !!t && !["click", "place"].includes(t.kind) && S.tool !== "text");
  d.classList.toggle("texting", S.tool === "text");
  d.classList.toggle("erasing", S.tool === "erase");
  d.classList.toggle("placing", !!t && t.kind === "place" && !!S.placing);
  setTimeout(placeFmt, 0);
}

/* ================================================================ الصفحات (العرض المستمر) */
let pageSig = "";
function resetPagesView() { pageSig = ""; $("grid").dataset.sig = ""; drawerSig = ""; }
function renderViewer() {
  const grid = S.mode === "pages";
  $("pages").hidden = grid; $("grid").hidden = !grid;
  if (grid) return renderGrid();
  const sig = S.ws.pages.map(p => p.uid + ":" + p.rot).join(",");
  if (sig !== pageSig) { pageSig = sig; layoutPages(true); }
  else {
    for (const el of $("pages").children) {
      const p = pageOf(el.dataset.uid);
      if (p && +el.dataset.v !== p.v) { el.dataset.v = p.v; if (el.querySelector("img")) loadPage(el, true); }
    }
  }
  drawHits();
}
/* حجم الصفحة: بالنقاط × معامل واحد لكل الملف (صفحة A3 تظهر أكبر من A4 كما هي فعلاً) */
function scaleK() {
  const ws = S.ws.pages; if (!ws.length) return 1;
  const desk = $("desk"), spread = !!S.settings.spread;
  const availW = Math.max(240, (spread ? (desk.clientWidth - 76) / 2 : desk.clientWidth - 56));
  const availH = Math.max(240, desk.clientHeight - 60);
  const widths = ws.map(p => p.w).sort((a, b) => a - b), base = widths[Math.floor(widths.length / 2)] || 595;
  const cur = pageOf(S.current) || ws[0];
  let k;
  if (S.fit === "page") k = Math.min(availW / cur.w, availH / cur.h);
  else k = Math.min(availW, spread ? 760 : 1000) / base;
  return Math.max(0.15, k * S.zoom);
}
function toggleSpread() {
  saveSetting({ spread: !S.settings.spread }).then(() => { layoutPages(false); if (S.current) goTo(S.current); });
}
$("spreadBtn").onclick = toggleSpread;
function layoutPages(rebuild) {
  if (!hasDoc() || S.mode === "pages") return;
  const k = scaleK(), box = $("pages");
  if (rebuild) {
    box.innerHTML = S.ws.pages.map(p => `<div class="page" data-uid="${p.uid}" data-v="${p.v}"><div class="objs"></div><div class="layer"><svg></svg></div><span class="num">${p.n}</span></div>`).join("");
    near.disconnect(); far.disconnect();
    for (const el of box.children) { near.observe(el); far.observe(el); }
  }
  const maxW = $("desk").clientWidth - 24;
  for (const el of box.children) {
    const p = pageOf(el.dataset.uid); if (!p) continue;
    let w = p.w * k, h = p.h * k;
    if (S.fit === "width" && S.zoom <= 1 && w > maxW) { h *= maxW / w; w = maxW; }
    el.style.width = w + "px"; el.style.height = h + "px";
    const im = el.querySelector("img:not(.lo)");
    if (im && Math.abs(+im.dataset.w - w) > w * .2) loadPage(el, true);
  }
  $("zoomVal").textContent = Math.round(k * 100 * 72 / 96 / (S.fit === "page" ? 1 : 1)) + "%";
  drawHits(); drawAllObjs();
  if (typeof drawFormLayer === "function") { drawFormLayer(); document.querySelectorAll(".page").forEach(sizeFormText); }
  if (typeof ensureTextLayers === "function") ensureTextLayers();
}
function loadPage(el, sharpOnly) {
  const p = pageOf(el.dataset.uid); if (!p) return;
  const width = el.clientWidth, dpr = Math.min(2, window.devicePixelRatio || 1);
  const px = Math.min(3000, Math.round(width * dpr));
  const have = el.querySelector("img");
  if (!have && !sharpOnly) {                         // معاينة سريعة أولاً (أثناء التمرير السريع)
    const lo = new Image(); lo.className = "lo"; lo.alt = ""; lo.draggable = false; lo.decoding = "async";
    lo.src = imgUrl(p, Math.min(360, px)); el.prepend(lo);
  }
  const next = new Image();
  next.decoding = "async"; next.draggable = false; next.alt = "صفحة " + p.n;
  next.onload = () => {
    next.dataset.w = width;
    const old = el.querySelectorAll("img");
    el.prepend(next); old.forEach(o => o.remove());
    el.classList.remove("busy");
  };
  next.src = imgUrl(p, px);
}
/* الصفحات القريبة فقط تُرسم، والبعيدة جداً تُفرَّغ (ملف من 600 صفحة يبقى خفيفاً) */
const near = new IntersectionObserver(entries => {
  for (const e of entries) if (e.isIntersecting && !e.target.querySelector("img")) loadPage(e.target);
}, { root: $("desk"), rootMargin: "1400px 0px" });
const far = new IntersectionObserver(entries => {
  for (const e of entries) if (!e.isIntersecting) e.target.querySelectorAll("img").forEach(i => i.remove());
}, { root: $("desk"), rootMargin: "6000px 0px" });
function pageEl(uid) { return $("pages").querySelector(`.page[data-uid="${uid}"]`); }
function pageOf(uid) { return S.ws.pages.find(x => x.uid === uid); }

function goTo(uid, rect) {
  if (S.mode === "pages") { S.mode = "read"; render(); }
  const el = pageEl(uid); if (!el) return;
  S.current = uid;
  const offset = rect ? el.clientHeight * rect[1] - $("desk").clientHeight / 3 : -24;
  $("desk").scrollTo({ top: el.offsetTop + offset });
  updateCurrent(true);
}
let scrollRaf = 0;
$("desk").addEventListener("scroll", () => {
  if (scrollRaf) return;
  scrollRaf = requestAnimationFrame(() => { scrollRaf = 0; updateCurrent(); placeFmt(); });
}, { passive: true });
function updateCurrent(force) {
  if (S.mode === "pages" || !hasDoc()) return;
  const desk = $("desk"), mid = desk.scrollTop + desk.clientHeight * .35;
  let best = null;
  for (const el of $("pages").children) { if (el.offsetTop <= mid) best = el; else break; }
  if (best && (force || best.dataset.uid !== S.current)) {
    S.current = best.dataset.uid;
    renderPill();
    if (S.drawerOpen && S.drawer === "thumbs") markThumbs(true);
  }
}
function renderPill() {
  const p = pageOf(S.current);
  if (p && document.activeElement !== $("pageNo")) $("pageNo").value = p.n;
  $("pageCount").textContent = S.ws.pages.length;
  const dirty = S.ws.dirty || objsDirty();
  $("dirty").hidden = !dirty;
  $("saveBtn").title = dirty ? "حفظ التعديلات (Ctrl+S)" : "حفظ نسخة (Ctrl+S)";
  updateUndo();
  $("drawerBtn").classList.toggle("on", S.drawerOpen);
}
$("pageNo").addEventListener("keydown", e => { if (e.key === "Enter") { const p = S.ws.pages[(+e.target.value || 1) - 1]; if (p) goTo(p.uid); e.target.blur(); } });
$("pageNo").addEventListener("focus", e => e.target.select());
$("prevPg").onclick = () => step(-1);
$("nextPg").onclick = () => step(1);
function step(d) {
  const i = S.ws.pages.findIndex(p => p.uid === S.current);
  const n = Math.max(0, Math.min(S.ws.pages.length - 1, i + d));
  goTo(S.ws.pages[n].uid);
}

/* التكبير: Ctrl + العجلة حول المؤشر، أو الأزرار */
function zoomBy(f, at) {
  const desk = $("desk"), before = scaleK();
  const ax = at ? at.x : desk.clientWidth / 2, ay = at ? at.y : desk.clientHeight / 2;
  const docY = desk.scrollTop + ay, docX = desk.scrollLeft + ax;
  S.zoom = Math.max(0.25, Math.min(6, S.zoom * f));
  layoutPages(false);
  const r = scaleK() / before;
  desk.scrollTop = docY * r - ay; desk.scrollLeft = docX * r - ax;
}
function setFit(f) {
  S.fit = f; S.zoom = 1; layoutPages(false);
  if (S.current) goTo(S.current);
}
$("zoomIn").onclick = () => zoomBy(1.2);
$("zoomOut").onclick = () => zoomBy(1 / 1.2);
$("zoomVal").onclick = () => setFit(S.fit === "width" && S.zoom === 1 ? "page" : "width");
$("desk").addEventListener("wheel", e => {
  if (!(e.ctrlKey || e.metaKey) || !hasDoc() || S.view !== "doc") return;
  e.preventDefault();
  const r = $("desk").getBoundingClientRect();
  zoomBy(Math.exp(-e.deltaY * 0.0022), { x: e.clientX - r.left, y: e.clientY - r.top });
}, { passive: false });
let resizeTimer;
window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => { layoutPages(false); placeFmt(); }, 60); });

/* ================================================================ الدرج: الصفحات المصغرة، الفهرس، البحث */
let drawerSig = "", outline = [];
function openDrawer(kind) {
  if (S.mode === "pages") setMode("read");
  S.drawerOpen = true; S.drawer = kind || S.drawer; render();
  setTimeout(() => layoutPages(false), 0);
  if (kind === "search") setTimeout(() => { $("q").focus(); $("q").select(); }, 30);
}
function toggleDrawer() { S.drawerOpen = !S.drawerOpen; render(); setTimeout(() => layoutPages(false), 0); }
$("drawerBtn").onclick = toggleDrawer;
$("drawerTabs").addEventListener("click", e => { const b = e.target.closest("button"); if (b) { S.drawer = b.dataset.d; drawerSig = ""; renderDrawer(); if (S.drawer === "search") $("q").focus(); } });
function renderDrawer() {
  for (const b of $("drawerTabs").children) b.classList.toggle("on", b.dataset.d === S.drawer);
  $("drawerSearch").hidden = S.drawer !== "search";
  const body = $("drawerBody");
  if (S.drawer === "thumbs") {
    const sig = "t" + S.docId + S.ws.pages.map(p => p.uid + ":" + p.rot + ":" + p.v).join(",");
    if (drawerSig !== sig) {
      drawerSig = sig;
      body.innerHTML = `<div class="thumbs">${S.ws.pages.map(p => `<div class="thumb" draggable="true" data-uid="${p.uid}" title="${esc(p.src)} — صفحة ${p.src_page}">
        <img loading="lazy" decoding="async" src="${imgUrl(p, 300)}" style="aspect-ratio:${p.w}/${p.h}" alt="صفحة ${p.n}"><div class="n">${p.n}</div></div>`).join("")}</div>`;
    }
    markThumbs(true);
  } else if (S.drawer === "outline") {
    drawerSig = "";
    body.innerHTML = outline.length
      ? `<div class="outline">${outline.map((o, i) => `<a class="l${Math.min(3, o.level)}" data-o="${i}">${esc(o.title)}</a>`).join("")}</div>`
      : `<p class="hint" style="padding:8px">هذا الملف بلا فهرس داخلي. استخدم الصفحات المصغرة أو البحث.</p>`;
  } else if (S.drawer === "annots") {
    drawerSig = "";
    renderAnnots();
  } else {
    drawerSig = "";
    renderResults();
  }
}
const OBJ_NAMES = { text: "نص", whiteout: "تبييض", image: "صورة", signature: "توقيع", stampimg: "ختم", rect: "مستطيل", ellipse: "دائرة", line: "خط", arrow: "سهم", ink: "رسم", note: "ملاحظة", highlight: "تظليل", underline: "تسطير", strike: "شطب" };
async function renderAnnots() {
  const body = $("drawerBody");
  body.innerHTML = `<p class="hint" style="padding:8px">جارٍ قراءة التعليقات…</p>`;
  const r = await run(() => post("/api/ws/annotations"));
  if (S.drawer !== "annots" || !S.drawerOpen) return;
  const list = [];
  for (const p of S.ws.pages) {
    for (const o of (objs[p.uid] || [])) {
      list.push({ uid: p.uid, n: p.n, label: OBJ_NAMES[o.kind] || o.kind, text: o.text || "", rect: o.rect || (o.point ? [o.point[0], o.point[1], o.point[0], o.point[1]] : null), saved: false });
    }
  }
  for (const a of (r && r.items) || []) list.push(a);
  list.sort((a, b) => a.n - b.n);
  if (!list.length) { body.innerHTML = `<p class="hint" style="padding:8px">لا توجد تعليقات أو تعديلات في هذا الملف بعد.</p>`; return; }
  window._annotList = list;
  body.innerHTML = list.map((a, i) => `<div class="annot-item" data-ai="${i}">
    <div class="pg"><span>صفحة ${a.n}</span><span class="annot-badge ${a.saved ? "" : "unsaved"}">${esc(a.label)}${a.saved ? "" : " · غير محفوظ"}</span></div>
    ${a.text ? `<div>${esc(a.text.slice(0, 90))}</div>` : ""}</div>`).join("");
}
function markThumbs(scroll) {
  const box = $("drawerBody").querySelector(".thumbs"); if (!box) return;
  for (const el of box.children) {
    el.classList.toggle("sel", S.selected.has(el.dataset.uid) && S.selected.size > 1);
    el.classList.toggle("cur", el.dataset.uid === S.current);
    el.classList.toggle("hitp", !!S.hits[el.dataset.uid]);
  }
  if (scroll) { const c = box.querySelector(".thumb.cur"); if (c) c.scrollIntoView({ block: "nearest" }); }
}
async function loadOutline() {
  const r = await run(() => post("/api/ws/outline"));
  outline = (r && r.items) || [];
  if (S.drawerOpen && S.drawer === "outline") renderDrawer();
}
$("drawerBody").addEventListener("click", e => {
  const th = e.target.closest(".thumb");
  if (th) { pickPage(th.dataset.uid, e); return goTo(th.dataset.uid); }
  const o = e.target.closest("[data-o]");
  if (o) return goTo(outline[+o.dataset.o].uid);
  const r = e.target.closest(".res");
  if (r) { S.hitIdx = +r.dataset.i; return showHit(); }
  const ai = e.target.closest("[data-ai]");
  if (ai) { const a = (window._annotList || [])[+ai.dataset.ai]; if (a) return goTo(a.uid, a.rect); }
  if (e.target.id === "indexBtn") { e.target.disabled = true; e.target.textContent = "جارٍ القراءة…"; run(async () => { await post("/api/ws/index", { uid: S.current }); watchIndex(); }); }
});
function pickPage(uid, e) {
  const order = S.ws.pages.map(p => p.uid);
  if (e.shiftKey && S.anchor) {
    const [a, b] = [order.indexOf(S.anchor), order.indexOf(uid)].sort((x, y) => x - y);
    S.selected = new Set(order.slice(a, b + 1));
  } else if (e.ctrlKey || e.metaKey) { S.selected.has(uid) ? S.selected.delete(uid) : S.selected.add(uid); S.anchor = uid; }
  else { S.selected = new Set([uid]); S.anchor = uid; }
}

/* البحث */
let searchTimer, searchData = null;
$("q").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(search, 260); });
$("q").addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); clearTimeout(searchTimer); if (S.query === $("q").value.trim() && S.hitList.length) { S.hitIdx = (S.hitIdx + (e.shiftKey ? -1 : 1) + S.hitList.length) % S.hitList.length; showHit(); } else search(); }
  if (e.key === "Escape") { $("q").value = ""; search(); $("desk").focus(); }
});
async function search() {
  const q = $("q").value.trim(); S.query = q;
  if (q.length < 2) { S.hits = {}; S.hitList = []; searchData = null; renderResults(); drawHits(); markThumbs(); return; }
  const r = await run(() => post("/api/ws/search", { q, whole: $("qWhole").checked, fuzzy: $("qFuzzy").checked })); if (!r || q !== S.query) return;
  S.hits = {}; S.hitList = r.results; S.hitIdx = -1; searchData = r;
  for (const x of r.results) (S.hits[x.uid] = S.hits[x.uid] || []).push(x.rect);
  renderResults(); drawHits(); markThumbs();
  if (r.results.length) { S.hitIdx = 0; showHit(); }
  // صفحات سكانر ما انقرت: نقرأها تلقائياً في الخلفية، والنتائج تتحدث لما تخلص
  if (r.unread && !S.ws.indexing && !autoIndexed.has(S.docId)) {
    autoIndexed.add(S.docId);
    run(async () => { await post("/api/ws/index", { uid: S.current }); S.ws.indexing = { done: 0, total: r.unread }; renderResults(); watchIndex(); });
  }
}
const autoIndexed = new Set();
["qWhole", "qFuzzy"].forEach(id => $(id).addEventListener("change", () => { if ($("q").value.trim().length > 1) search(); }));
const KIND_NOTE = {
  compact: "بتجاهل المسافات (السكانر أحياناً يفصل الكلمة أو يلصقها)",
  stem: "الكلمة بدون «ال» (مثل: للشروط، بالمدرسة)",
  words: "كل الكلمات في نفس السطر بأي ترتيب",
  approx: "نتائج تقريبية (حرف مختلف أو ناقص) — ما لقيت تطابقاً حرفياً",
};
function renderResults() {
  if (S.drawer !== "search" || !S.drawerOpen) return;
  const r = searchData, body = $("drawerBody");
  if (!S.query || S.query.length < 2 || !r) { body.innerHTML = `<p class="hint" style="padding:6px 4px">اكتب كلمة أو رقماً. البحث يتجاهل الهمزات والتشكيل، ويقرأ صفحات السكانر أيضاً.</p>`; return; }
  let h = "";
  if (S.ws.indexing) h += `<div class="note">جارٍ قراءة صفحات السكانر (${S.ws.indexing.done} من ${S.ws.indexing.total})… النتائج تتحدث تلقائياً.</div>`;
  else if (r.unread) h += `<div class="note">${pagesWord(r.unread)} سكانر لم تُقرأ بعد، فقد يفوتك فيها شي. <button id="indexBtn">اقرأها الآن</button></div>`;
  if (r.results.length && KIND_NOTE[r.kind]) h += `<div class="note soft">${KIND_NOTE[r.kind]}</div>`;
  h += r.results.length ? `<p class="hint" style="margin:2px 4px 6px">${r.count} نتيجة${r.more ? " (عُرضت أول 600)" : ""} — Enter للتالية، Shift+Enter للسابقة</p>` + r.results.map((x, i) => `<div class="res ${i === S.hitIdx ? "now" : ""}" data-i="${i}"><div class="pg">صفحة ${x.n}</div>
      <div>${esc(x.before)}<mark>${esc(x.match)}</mark>${esc(x.after)}</div></div>`).join("") : `<p class="hint" style="padding:6px 4px">لا توجد نتائج لـ«${esc(S.query)}».</p>`;
  body.innerHTML = h;
}
function showHit() {
  const x = S.hitList[S.hitIdx]; if (!x) return;
  goTo(x.uid, x.rect); drawHits();
  const body = $("drawerBody");
  body.querySelectorAll(".res").forEach(el => el.classList.toggle("now", +el.dataset.i === S.hitIdx));
  const now = body.querySelector(".res.now"); if (now) now.scrollIntoView({ block: "nearest" });
}
function drawHits() {
  const now = S.hitList[S.hitIdx];
  for (const el of $("pages").children) {
    el.querySelectorAll(".hit").forEach(m => m.remove());
    for (const r of S.hits[el.dataset.uid] || []) {
      if (!r) continue;
      const m = document.createElement("div"); m.className = "hit" + (now && now.uid === el.dataset.uid && now.rect === r ? " now" : "");
      m.style.left = r[0] * 100 + "%"; m.style.top = r[1] * 100 + "%";
      m.style.width = (r[2] - r[0]) * 100 + "%"; m.style.height = (r[3] - r[1]) * 100 + "%";
      el.appendChild(m);
    }
  }
}
async function watchIndex() {
  const s = await run(() => api("/api/ws")); if (!s) return;
  S.ws.indexing = s.indexing;
  if (s.indexing) { renderResults(); setTimeout(watchIndex, 1500); }
  else { toast("اكتملت قراءة صفحات السكانر"); search(); }
}

/* ================================================================ وضع الصفحات: شبكة للترتيب */
function renderGrid() {
  const sig = S.docId + S.ws.pages.map(p => p.uid + ":" + p.rot + ":" + p.v).join(",");
  if ($("grid").dataset.sig !== sig) {
    $("grid").dataset.sig = sig;
    $("grid").innerHTML = S.ws.pages.map(p => `<div class="card" draggable="true" data-uid="${p.uid}">
      <div class="acts"><button data-c="add" title="إضافة ملف أو صورة بعد هذه الصفحة">${icon("plus")}</button><button data-c="rotr" title="تدوير">${icon("rotr")}</button><button data-c="del" class="danger" title="حذف">${icon("trash")}</button></div>
      <img loading="lazy" decoding="async" src="${imgUrl(p, 360)}" style="aspect-ratio:${p.w}/${p.h}" alt="صفحة ${p.n}" draggable="false">
      <div class="n">${p.n}</div>${S.ws.sources > 1 ? `<div class="src">${esc(p.src)}</div>` : ""}</div>`).join("")
      + `<button class="addcard" data-c="addend" title="إضافة ملفات PDF أو صور في آخر الملف">${icon("plus")}<b>إضافة ملفات أو صور</b>
         <span>أو اسحبها من ويندوز وأفلتها بين أي صفحتين</span></button><div id="dropCaret" hidden></div>`;
  }
  for (const el of $("grid").querySelectorAll(".card")) el.classList.toggle("sel", S.selected.has(el.dataset.uid));
}
$("grid").addEventListener("click", e => {
  const add = e.target.closest("[data-c=addend]");
  if (add) return insertFiles(null);
  const el = e.target.closest(".card"); if (!el) return;
  const c = e.target.closest("button[data-c]");
  if (c) {
    if (c.dataset.c === "add") { const next = el.nextElementSibling; return insertFiles(next && next.dataset.uid ? next.dataset.uid : null); }
    return c.dataset.c === "del" ? pageEdit("delete", {}, [el.dataset.uid]) : pageEdit("rotate", { angle: 90 }, [el.dataset.uid]);
  }
  pickPage(el.dataset.uid, e); renderGrid(); renderToolbar();
});
$("grid").addEventListener("dblclick", e => { const el = e.target.closest(".card"); if (el) { S.mode = "read"; render(); setTimeout(() => goTo(el.dataset.uid), 30); } });

/* موضع الإفلات: قبل أي صفحة (أو في الآخر). الشبكة من اليمين لليسار، والمصغرات عمودية */
function dropSpot(root, item, e) {
  const cards = [...root.querySelectorAll(item + "[data-uid]")];
  if (!cards.length) return { before: null };
  const vertical = root.id !== "grid";
  const rects = cards.map(c => c.getBoundingClientRect());
  let best = 0, bestD = Infinity;
  rects.forEach((r, i) => {
    const dy = e.clientY < r.top ? r.top - e.clientY : e.clientY > r.bottom ? e.clientY - r.bottom : 0;
    const dx = Math.abs(e.clientX - (r.left + r.right) / 2);
    const d = vertical ? Math.abs(e.clientY - (r.top + r.bottom) / 2) : dy * 4 + dx;
    if (d < bestD) { bestD = d; best = i; }
  });
  const r = rects[best];
  const first = vertical ? e.clientY < (r.top + r.bottom) / 2 : e.clientX > (r.left + r.right) / 2;
  const idx = first ? best : best + 1;
  return { before: idx < cards.length ? cards[idx].dataset.uid : null, ref: cards[best], rect: r, first, vertical };
}
function showCaret(root, spot) {
  const caret = root.querySelector("#dropCaret") || $("dropCaret"); if (!caret) return;
  if (!spot || !spot.ref || root.id !== "grid") { caret.hidden = true; return; }
  const g = root.getBoundingClientRect(), r = spot.rect, gap = 11;
  const x = spot.first ? r.right + gap : r.left - gap;
  Object.assign(caret.style, { left: x - g.left - 2 + "px", top: r.top - g.top + 6 + "px", height: r.height - 30 + "px" });
  caret.hidden = false;
}
function scrollParent(el) { while (el && el !== document.body) { const o = getComputedStyle(el).overflowY; if (/(auto|scroll)/.test(o) && el.scrollHeight > el.clientHeight) return el; el = el.parentElement; } return document.scrollingElement; }
function autoScroll(root, e) {
  const sc = scrollParent(root), r = sc === document.scrollingElement ? { top: 0, bottom: innerHeight } : sc.getBoundingClientRect();
  const edge = 80;
  if (e.clientY < r.top + edge) sc.scrollTop -= Math.ceil((r.top + edge - e.clientY) / 4);
  else if (e.clientY > r.bottom - edge) sc.scrollTop += Math.ceil((e.clientY - (r.bottom - edge)) / 4);
}
const filesDrag = e => !draggingPages && e.dataTransfer && [...e.dataTransfer.types].includes("Files");

/* تحريك ناعم (FLIP): كل صفحة تنزلق من مكانها القديم لمكانها الجديد */
function flipGrid(change) {
  const before = new Map([...$("grid").querySelectorAll(".card")].map(c => [c.dataset.uid, c.getBoundingClientRect()]));
  return Promise.resolve(change()).then(r => {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return r;
    for (const c of $("grid").querySelectorAll(".card")) {
      const old = before.get(c.dataset.uid); if (!old) continue;
      const now = c.getBoundingClientRect(), dx = old.left - now.left, dy = old.top - now.top;
      if (dx || dy) c.animate([{ transform: `translate(${dx}px,${dy}px)` }, { transform: "none" }], { duration: 220, easing: "cubic-bezier(.2,.7,.2,1)" });
    }
    return r;
  });
}
function markFresh(uids) {
  if (!uids || !uids.length) return;
  S.selected = new Set(uids); S.current = uids[0];
  if (S.mode === "pages") renderGrid();
  renderToolbar();
  const cards = uids.map(u => document.querySelector(`#grid .card[data-uid="${u}"]`)).filter(Boolean);
  cards.forEach(c => { c.classList.remove("fresh"); void c.offsetWidth; c.classList.add("fresh"); });
  if (cards[0]) cards[0].scrollIntoView({ block: "nearest", behavior: "smooth" });
}

/* إدراج ملفات PDF أو صور: من نافذة الاختيار، أو مسحوبة من ويندوز إلى موضع معيّن */
async function insertFiles(before, files) {
  if (!hasDoc()) return;
  let added = [];
  if (!files) {
    const r = await run(() => post("/api/ws/insert", { before }));
    if (!r || r.cancelled) return;
    if (r.need_password) return handleOpen(r);
    setWs(r); added = r.added || [];
    if (r.errors && r.errors.length) toast(r.errors[0], true);
  } else {
    const ok = files.filter(f => /\.(pdf|jpe?g|png|bmp|tiff?|webp|gif)$/i.test(f.name));
    if (!ok.length) return toast("أفلت ملفات PDF أو صوراً", true);
    for (const f of ok) {
      toast(`جارٍ إضافة ${f.name}…`);
      const r = await run(() => api(`/api/ws/upload?name=${encodeURIComponent(f.name)}&mode=append${before ? "&before=" + before : ""}`,
        { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: f }));
      if (!r) break;
      if (r.need_password) { handleOpen(r); break; }
      setWs(r); added = added.concat(r.added || []);
    }
  }
  if (added.length) {
    if (S.mode === "pages") renderGrid();
    markFresh(added);
    toast(`أُضيفت ${pagesWord(added.length)} — تقدر تسحبها لأي مكان`);
  }
}

for (const [boxId, item] of [["grid", ".card"], ["drawerBody", ".thumb"]]) {
  const root = $(boxId);
  root.addEventListener("dragstart", e => {
    const el = e.target.closest(item); if (!el || !el.dataset.uid) return;
    if (!S.selected.has(el.dataset.uid)) { S.selected = new Set([el.dataset.uid]); if (boxId === "grid") renderGrid(); renderToolbar(); }
    draggingPages = S.selected.size > 1 ? selUids() : [el.dataset.uid];
    e.dataTransfer.effectAllowed = "copyMove"; e.dataTransfer.setData("text/plain", "pages");
    // تفلتها برا البرنامج (سطح المكتب أو مجلد) = ملف PDF
    e.dataTransfer.setData("DownloadURL", `application/pdf:${pageFileName(draggingPages)}:${location.origin}/api/ws/page.pdf?uids=${draggingPages.join(",")}&doc=${S.docId}&t=${encodeURIComponent(TOKEN)}`);
    requestAnimationFrame(() => draggingPages && draggingPages.forEach(u => { const c = root.querySelector(`${item}[data-uid="${u}"]`); if (c) c.classList.add("dragging"); }));
  });
  root.addEventListener("dragover", e => {
    const files = boxId === "grid" && filesDrag(e);
    if (!draggingPages && !files) return;
    e.preventDefault(); e.stopPropagation();
    e.dataTransfer.dropEffect = files ? "copy" : "move";
    autoScroll(root, e);
    const spot = dropSpot(root, item, e);
    root.querySelectorAll(".over").forEach(x => x.classList.remove("over"));
    if (boxId === "grid") showCaret(root, spot);
    else if (spot.ref) spot.ref.classList.add("over");
    root.classList.toggle("dropping", !!files);
  });
  root.addEventListener("dragleave", e => {
    if (root.contains(e.relatedTarget)) return;
    showCaret(root, null); root.classList.remove("dropping");
    root.querySelectorAll(".over").forEach(x => x.classList.remove("over"));
  });
  root.addEventListener("drop", async e => {
    const files = boxId === "grid" && filesDrag(e) && e.dataTransfer.files.length;
    if (!draggingPages && !files) return;
    e.preventDefault(); e.stopPropagation();
    const spot = dropSpot(root, item, e);
    showCaret(root, null); root.classList.remove("dropping");
    root.querySelectorAll(".over,.dragging").forEach(x => x.classList.remove("over", "dragging"));
    if (files) return insertFiles(spot.before, [...e.dataTransfer.files]);
    const uids = draggingPages; draggingPages = null;
    let before = spot.before;
    const order = S.ws.pages.map(p => p.uid);
    while (before && uids.includes(before)) { const i = order.indexOf(before) + 1; before = i < order.length ? order[i] : null; }
    const target = order.filter(u => !uids.includes(u));
    const at = before ? target.indexOf(before) : target.length;
    target.splice(at, 0, ...order.filter(u => uids.includes(u)));
    if (target.join() === order.join()) return;              // نفس المكان
    await flipGrid(() => run(async () => setWs(await post("/api/ws/edit", { op: "move", uids, before }))));
    markFresh(uids);
  });
  root.addEventListener("dragend", () => {
    draggingPages = null; showCaret(root, null); root.classList.remove("dropping");
    root.querySelectorAll(".over,.dragging").forEach(x => x.classList.remove("over", "dragging"));
  });
}
const pageEdit = (op, extra, uids) => run(async () => {
  const list = uids || selUids();
  if (!list.length || !list[0]) return toast("حدد صفحة أولاً", true);
  if (op === "delete" && list.length >= S.ws.pages.length) return toast("لا يمكن حذف كل الصفحات", true);
  setWs(await post("/api/ws/edit", Object.assign({ op, uids: list }, extra || {})));
  if (op === "delete") toast(`حُذفت ${pagesWord(list.length)} — Ctrl+Z للتراجع`);
});
async function insertBlank() {
  const r = await run(() => post("/api/ws/blank", { after: S.current })); if (r) { setWs(r); toast("أُضيفت صفحة فارغة"); }
}

/* ================================================================ الحفظ */
async function save(opts = {}) {
  finishEditIfAny();
  const r = await run(() => post("/api/ws/save", opts)); if (!r || r.cancelled) return;
  if (r.pages) setWs(r);
  toast(`حُفظ (${pagesWord(r.count)}): ${r.saved}`);
  return r;
}
/* صفحة تطلع برا البرنامج */
function pageFileName(uids) {
  const n = uids.map(u => S.ws.pages.findIndex(p => p.uid === u) + 1).sort((a, b) => a - b);
  return `${(S.ws.name || "MHMD").replace(/\.[^.]+$/, "").replace(/[\\/:*?"<>|]/g, " ")} - ${n.length > 1 ? `صفحات ${n[0]}-${n[n.length - 1]}` : `صفحة ${n[0]}`}.pdf`;
}
async function pageOut(uids) {
  toast("نطلّع الصفحة…");
  const r = await run(() => post("/api/ws/page_out", { uids }));
  if (r) toast(r.window ? "طلعت الصفحة بنافذة لحالها" : "الصفحة انحفظت: " + r.path);
}
async function tabOut(id) {
  const r = await run(() => post("/api/ws/tab_out", { doc: id }));
  if (!r) return;
  if (!r.window) return toast("النوافذ المستقلة تشتغل ببرنامج سطح المكتب", true);
  await closeDoc(id);
}
function saveSelected() {
  const list = S.mode === "pages" || S.selected.size > 1 ? selUids() : [];
  if (!list.length) return toast("حدد الصفحات أولاً (من المصغرات أو وضع الصفحات)", true);
  save({ uids: list });
}
function saveSearchable() { toast("قراءة صفحات السكانر وكتابة طبقة النص…"); setTimeout(refresh, 350); save({ searchable: true }).finally(refresh); }

/* زر الحفظ: ضغطة = حفظ باسم، والسهم/الزر الأيمن = خيارات */
const SAVE_MENU = [
  ["حفظ باسم…", "save", () => save()],
  ["حفظ بحجم ورق آخر (A3، A4…)", "fit", () => openPrint()],
  ["حفظ الصفحات المحددة فقط", "pages", saveSelected],
  ["حفظ مضغوط (حجم أصغر)", "compress", () => openSheet("compress")],
  ["حفظ بكلمة مرور", "lock", () => openSheet("password")],
  ["حفظ مع تثبيت التعليقات", "layers", () => save({ flatten: true })],
  ["حفظ قابل للبحث (نص السكانر)", "scan", saveSearchable],
  ["تصدير الصفحات صوراً", "image", () => openSheet("images")],
  ["فصل إلى ملفات", "split", () => openSheet("split")],
];
$("saveBtn").onclick = () => save();
$("saveBtn").addEventListener("contextmenu", e => { e.preventDefault(); openSaveMenu(); });
$("saveMore").onclick = openSaveMenu;
function openSaveMenu() {
  palItems = SAVE_MENU.map(([label, ic, fn]) => ({ label, ic, fn, group: "حفظ", keys: "" }));
  $("palQ").value = "";
  $("palList").innerHTML = palItems.map((c, i) => `<div class="pal ${i ? "" : "on"}" data-i="${i}">${icon(c.ic)}<span>${c.label}</span></div>`).join("");
  palIdx = 0; $("palette").showModal(); $("palQ").placeholder = "خيارات الحفظ"; $("palQ").focus();
  $("palette").addEventListener("close", () => { $("palQ").placeholder = "اكتب ما تريد: ضغط، ترقيم، توقيع، Word…"; }, { once: true });
}

/* دمج سريع من وضع الصفحات: كل التبويبات المفتوحة في ملف واحد، أو إضافة ملفات للملف الحالي */
const openDocs = () => (S.ws.docs || []).filter(d => d.pages).length;
async function combineFiles() {
  if (openDocs() < 2) return insertFiles(null);
  const r = await run(() => post("/api/ws/combine")); if (!r) return;
  setWs(r); S.mode = "pages"; S.selected = new Set(); render();
  toast(`دُمجت ${plural(r.combined, "ملف", "ملفين", "ملفات", "ملفاً")} (${pagesWord(r.pages.length)}) في ملف جديد — رتّبها واحفظ`
    + (r.kept ? ` · بقي ${plural(r.kept, "ملف معدّل", "ملفان معدّلان", "ملفات معدّلة", "ملفاً معدّلاً")} مفتوحاً` : ""));
}
