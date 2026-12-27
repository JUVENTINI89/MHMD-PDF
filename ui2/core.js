/* MHMD — الأساس: الاتصال بالبرنامج، الحالة، التبويبات، الرئيسية، لوحة الأوامر، لوحة المفاتيح. */
"use strict";

const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = name => `<svg><use href="#i-${name}"/></svg>`;
const kb = n => n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
function plural(n, one, two, few, many) { return n === 1 ? one : n === 2 ? two : n + " " + (n >= 3 && n <= 10 ? few : many); }
const pagesWord = n => plural(n, "صفحة واحدة", "صفحتان", "صفحات", "صفحة");

/* الحالة العامة */
const S = {
  ws: { pages: [], docs: [] }, app: { jobs: [], tesseract: true }, settings: {},
  docId: null, mode: "read", tool: null, zoom: 1, fit: "width",
  selected: new Set(), anchor: null, current: null,
  hits: {}, hitList: [], hitIdx: -1, query: "",
  drawer: "thumbs", drawerOpen: false, sheet: null, fonts: [], placing: null,
  style: { color: "#ffd000", pen: "#c0262d", width: 2.5, font: "Sakkal Majalla", size: 16, bold: false, textColor: "#000000" },
  view: "home",            // home | doc
};

/* ================================================================ الاتصال */
async function api(path, options = {}) {
  options.headers = Object.assign({ "X-MHMD-Token": window.TOKEN, "X-MHMD-Doc": S.docId || "" }, options.headers || {});
  const r = await fetch(path, options);
  let data = {};
  try { data = await r.json(); } catch (e) { /* ليس JSON */ }
  if (!r.ok) throw new Error(data.error || "تعذر تنفيذ الطلب");
  return data;
}
async function post(path, body) {
  // العناصر المعدلة تصل للبرنامج قبل أي حفظ/تحويل/عملية على الملف
  if (typeof flushIfPending === "function") await flushIfPending();
  return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
}
let toastTimer;
function toast(text, bad) {
  const t = $("toast"); t.textContent = text; t.className = bad ? "bad" : ""; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.hidden = true, bad ? 6500 : 3600);
}
async function run(fn) { try { return await fn(); } catch (e) { toast(e.message, true); } }
function ask(title, text, yes = "متابعة") {
  return new Promise(resolve => {
    $("askTitle").textContent = title; $("askText").textContent = text; $("askYes").textContent = yes;
    const d = $("askDlg"); d.returnValue = "";
    $("askYes").onclick = () => d.close("yes");
    d.onclose = () => resolve(d.returnValue === "yes");
    d.showModal();
  });
}
document.addEventListener("click", e => { const c = e.target.closest("[data-close]"); if (c) c.closest("dialog").close(); });
const imgUrl = (p, w) => `/api/ws/img?uid=${p.uid}&w=${w}&r=${p.rot}&v=${p.v || 0}&doc=${S.docId || ""}&t=${window.TOKEN}`;
const selUids = () => S.ws.pages.filter(p => S.selected.has(p.uid)).map(p => p.uid);
const hasDoc = () => S.ws.pages.length > 0;

/* ================================================================ الإعدادات والمظهر */
function applySettings() {
  const s = S.settings;
  document.body.dataset.theme = s.theme || "paper";
  document.body.classList.toggle("dimpages", !!s.dim);
  $("pages").classList.toggle("spread", !!s.spread);
  if ($("spreadBtn")) $("spreadBtn").classList.toggle("on", !!s.spread);
  if (s.font) S.style.font = s.font;
  if (s.size) S.style.size = s.size;
}
async function saveSetting(patch) {
  Object.assign(S.settings, patch); applySettings();
  try { S.settings = await post("/api/settings", patch); applySettings(); } catch (e) { /* يبقى محلياً */ }
}
const THEMES = ["paper", "warm", "night"];
function cycleTheme() {
  const next = THEMES[(THEMES.indexOf(S.settings.theme || "paper") + 1) % THEMES.length];
  saveSetting({ theme: next });
  toast({ paper: "مظهر فاتح", warm: "مظهر دافئ للقراءة", night: "مظهر ليلي" }[next]);
}

/* ================================================================ المستند والتبويبات */
const tabState = {};
function saveTab() {
  if (!S.docId) return;
  tabState[S.docId] = Object.assign(editorState(), {
    selected: S.selected, current: S.current, zoom: S.zoom, fit: S.fit, hits: S.hits, hitList: S.hitList, query: S.query,
    scroll: $("desk").scrollTop, mode: S.mode, tool: S.tool, drawerOpen: S.drawerOpen, drawer: S.drawer,
  });
}
function loadTab(id) {
  const t = tabState[id] || {};
  loadEditorState(t);
  S.selected = t.selected || new Set(); S.current = t.current || null; S.zoom = t.zoom || 1; S.fit = t.fit || S.settings.fit || "width";
  S.hits = t.hits || {}; S.hitList = t.hitList || []; S.query = t.query || ""; S.hitIdx = -1;
  S.mode = t.mode || "read"; S.tool = t.tool || null;
  $("q").value = S.query;
  resetPagesView();
  return t;
}
function setWs(state, fromHistory) {
  if (!state || !state.pages) return;
  if (state.doc && state.doc !== S.docId) { saveTab(); S.docId = state.doc; loadTab(S.docId); }
  syncEditorWithState(state, fromHistory);
  S.ws = state;
  const ids = new Set(S.ws.pages.map(p => p.uid));
  S.selected = new Set([...S.selected].filter(u => ids.has(u)));
  if (!ids.has(S.current)) S.current = S.ws.pages.length ? S.ws.pages[0].uid : null;
  if (hasDoc()) S.view = "doc";
  else if (S.view === "doc") S.view = "home";
  render();
}
function render() {
  const doc = S.view === "doc" && hasDoc();
  document.body.classList.toggle("has-doc", doc);
  $("home").hidden = doc;
  $("dock").hidden = $("pill").hidden = !doc;
  $("homeBtn").classList.toggle("on", !doc);
  document.title = doc ? (S.ws.name || "بدون اسم") + " — MHMD" : "MHMD";
  renderTabs();
  if (!doc) { $("pages").hidden = $("grid").hidden = true; $("drawer").hidden = true; renderHome(); return; }
  $("drawer").hidden = !S.drawerOpen || S.mode === "pages";
  document.body.classList.toggle("pages-mode", S.mode === "pages");
  renderModes(); renderToolbar(); applyCursor();
  renderPill(); renderViewer();
  if (S.drawerOpen) renderDrawer();
  if (typeof drawFormLayer === "function") drawFormLayer();
  if (typeof ensureTextLayers === "function") ensureTextLayers();
}
function renderTabs() {
  const docs = (S.ws.docs || []).filter(d => d.pages || d.id === S.docId).filter(d => d.pages);
  $("tabs").innerHTML = docs.map(d => {
    const on = d.id === S.docId && S.view === "doc";
    const dirty = d.dirty || (d.id === S.docId ? objsDirty() : tabDirty(d.id));
    return `<div class="tab ${on ? "on" : ""}" role="tab" aria-selected="${on}" data-doc="${d.id}" title="${esc(d.name)}">
      ${dirty ? `<span class="dot" title="فيه تعديلات غير محفوظة"></span>` : ""}<b>${esc(d.name || "بدون اسم")}</b>
      <button class="x" data-closedoc="${d.id}" title="إغلاق (Ctrl+W)">${icon("close")}</button></div>`;
  }).join("");
}
$("tabs").addEventListener("click", async e => {
  const x = e.target.closest("[data-closedoc]");
  if (x) { e.stopPropagation(); return closeDoc(x.dataset.closedoc); }
  const t = e.target.closest("[data-doc]"); if (t) switchDoc(t.dataset.doc);
});
$("tabs").addEventListener("auxclick", e => { const t = e.target.closest("[data-doc]"); if (t && e.button === 1) closeDoc(t.dataset.doc); });
async function switchDoc(id) {
  if (id === S.docId) { if (S.view !== "doc") { S.view = "doc"; render(); } return; }
  finishEditIfAny(); saveTab();
  S.docId = id;
  const t = loadTab(id);
  const r = await run(() => post("/api/ws/switch", { doc: id }));
  if (r) {
    S.view = "doc"; setWs(r, true); restoreObjects(r.objects);
    requestAnimationFrame(() => { $("desk").scrollTop = t.scroll || 0; drawAllObjs(); });
    if (t.drawerOpen !== undefined) { S.drawerOpen = t.drawerOpen; S.drawer = t.drawer || "thumbs"; render(); }
  }
}
async function closeDoc(id) {
  if (id !== S.docId) await switchDoc(id);
  const changed = S.ws.dirty || objsDirty();
  if (changed && !await ask("إغلاق الملف", "فيه تعديلات غير محفوظة على «" + (S.ws.name || "الملف") + "». إغلاقه بدون حفظ؟", "إغلاق بدون حفظ")) return;
  delete tabState[id];
  const r = await run(() => post("/api/ws/close"));
  if (r) {
    S.docId = r.doc; loadTab(S.docId);
    if (!r.pages.length) S.view = "home";
    setWs(r, true); restoreObjects(r.objects || {});
  }
}

/* ================================================================ فتح الملفات */
async function handleOpen(r) {
  if (!r || r.cancelled) return;
  if (r.need_password) {
    $("pwText").textContent = (r.wrong ? "كلمة المرور غير صحيحة. " : "") + "أدخل كلمة مرور «" + r.name + "».";
    $("pwVal").value = ""; $("pwDlg").showModal(); $("pwVal").focus();
    $("pwGo").onclick = async () => { const password = $("pwVal").value; $("pwDlg").close(); handleOpen(await run(() => post("/api/ws/unlock", { token: r.need_password, password }))); };
    return;
  }
  S.view = "doc";
  setWs(r);
  if (r.objects) restoreObjects(r.objects);
  if (!r.existing) $("desk").scrollTop = 0;
  if (r.errors && r.errors.length) toast(r.errors[0], true);
  loadOutline(); chromeOn();
}
async function openFiles() { handleOpen(await run(() => post("/api/ws/open"))); }
async function openPaths(paths) { handleOpen(await run(() => post("/api/ws/open_paths", { paths }))); }
async function appendFiles() {
  const r = await run(() => post("/api/ws/append"));
  if (r && !r.cancelled && !r.need_password) toast("أُضيفت الصفحات في آخر الملف");
  handleOpen(r);
}
async function upload(files) {
  const ok = files.filter(f => /\.(pdf|jpe?g|png|bmp|tiff?|webp|gif)$/i.test(f.name));
  if (!ok.length) return toast("اسحب ملفات PDF أو صوراً", true);
  for (const f of ok) {
    toast("جارٍ فتح " + f.name);
    const r = await run(() => api(`/api/ws/upload?name=${encodeURIComponent(f.name)}&mode=open`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: f }));
    if (r) await handleOpen(r);
  }
}
/* ملفات من ويندوز (النقر على ملف PDF أو «فتح باستخدام») */
let inboxBusy = false, inboxAgain = false;
async function inbox() {
  if (inboxBusy) { inboxAgain = true; return; }        // ملف وصل وإحنا نفتح اللي قبله
  inboxBusy = true;
  try {
    const r = await run(() => post("/api/ws/inbox"));
    if (r && !r.empty) {
      await handleOpen(r);
      if (r.goto != null) setTimeout(() => { const p = S.ws && S.ws.pages[r.goto]; if (p) goTo(p.uid); }, 350);   // من الأرشيف: الصفحة نفسها
    }
  } finally { inboxBusy = false; }
  if (inboxAgain) { inboxAgain = false; return inbox(); }
}

/* السحب والإفلات من الجهاز */
let draggingPages = null;
["dragenter", "dragover"].forEach(t => window.addEventListener(t, e => {
  if (draggingPages || !e.dataTransfer || ![...e.dataTransfer.types].includes("Files")) return;
  e.preventDefault();
  // داخل نافذة، أو في وضع الصفحات (الإفلات بين الصفحات يضيفها للملف): لا نعرض «افتح الملف»
  if (!document.querySelector("dialog[open]") && !(S.mode === "pages" && hasDoc())) $("dropzone").hidden = false;
}));
["dragleave", "drop"].forEach(t => window.addEventListener(t, e => {
  if (draggingPages) return;
  if (t === "drop" || e.relatedTarget === null) { $("dropzone").hidden = true; }
  if (t === "drop") e.preventDefault();
}));
window.addEventListener("drop", e => { if (!draggingPages && !document.querySelector("dialog[open]") && !(S.mode === "pages" && hasDoc()) && e.dataTransfer && e.dataTransfer.files.length) upload([...e.dataTransfer.files]); });

/* ================================================================ الرئيسية: رف الملفات */
let recent = [], shelfFilter = "";
async function loadRecent() {
  try { recent = (await api("/api/recent")).items || []; } catch (e) { recent = []; }
  if (S.view === "home") renderHome();
}
function ago(t) {
  const d = (Date.now() / 1000 - t) / 86400;
  if (d < 1) return "اليوم";
  if (d < 2) return "أمس";
  if (d < 7) return "قبل " + plural(Math.floor(d), "يوم", "يومين", "أيام", "يوماً");
  return new Date(t * 1000).toLocaleDateString("ar", { day: "numeric", month: "long" });
}
const QUICK = [
  { id: "open", ic: "open", t: "فتح ملف", s: "PDF أو صور" },
  { id: "merge", ic: "merge", t: "دمج ملفات", s: "عدة ملفات في ملف واحد" },
  { id: "convert", ic: "word", t: "تحويل إلى Word", s: "بنفس التنسيق، والجداول إلى Excel" },
  { id: "fromimages", ic: "image", t: "صور إلى PDF", s: "صوّر الأوراق واجمعها" },
  { id: "idcard", ic: "id", t: "طباعة هوية", s: "الوجه والظهر على ورقة وحدة" },
  { id: "batch", ic: "folders", t: "تحويل مجلد كامل", s: "كل ملفات PDF دفعة وحدة" },
  { id: "photo", ic: "photo", t: "صور الجوال إلى مستند", s: "قص وتعديل الميلان وإزالة الظلال" },
];
const WELCOME = [
  ["open", "افتح أو اسحب ملفاً", "PDF أو صور من الجوال. كل ملف في تبويب، وكل شي يبقى على جهازك."],
  ["word", "حوّله إلى Word و Excel", "بنفس الخط والتنسيق، والجداول بأرقام حقيقية. حتى ملفات السكانر."],
  ["check", "راجع المظلل بالأصفر", "البرنامج يظلل فقط اللي هو مو متأكد منه. ابدأ فيه قبل اعتماد أي كتاب."],
];
function renderHome() {
  const list = recent.filter(r => !shelfFilter || r.name.toLowerCase().includes(shelfFilter.toLowerCase()));
  const open = (S.ws.docs || []).filter(d => d.pages).length;
  const welcome = S.settings && !S.settings.welcomed;
  $("home").innerHTML = `
    ${welcome ? `<div class="welcome" role="note"><div class="wl-head"><span class="mark" dir="ltr">MHMD<i></i></span><b>أهلاً فيك — ثلاث خطوات وتبدأ</b>
      <span class="spring"></span><button class="quiet" id="welcomeOk">فهمت</button></div>
      <ol>${WELCOME.map(([ic, t, d]) => `<li>${icon(ic)}<span><b>${t}</b><small>${d}</small></span></li>`).join("")}</ol>
      <p class="hint">Ctrl+K يفتح كل الأوامر بالبحث: اكتب «ضغط» أو «توقيع» أو «وارد».</p></div>` : ""}
    <div class="hello">
      <div><h1>ملفاتك</h1><p>افتح ملفاً للقراءة والبحث والتعديل والتوقيع، أو حوّله إلى Word بنفس تنسيقه. كل شي يبقى على جهازك.</p></div>
      <div class="acts">${open ? `<button id="backDoc">${icon("read")}الرجوع للملف المفتوح</button>` : ""}<button class="primary" id="heroOpen">${icon("open")}فتح ملف</button></div>
    </div>
    <div class="shelf-head"><h2>آخر الملفات</h2>${recent.length > 6 ? `<input id="shelfQ" type="search" placeholder="ابحث في الأسماء" value="${esc(shelfFilter)}">` : ""}</div>
    ${recent.length ? `<div class="shelf">${list.map((r, i) => `
      <div class="book" role="button" tabindex="0" data-i="${recent.indexOf(r)}" title="${esc(r.path)}">
        <div class="cover" style="background-image:url('/api/recent/thumb?path=${encodeURIComponent(r.path)}&t=${window.TOKEN}')"></div>
        <span class="t">${esc(r.name.replace(/\.pdf$/i, ""))}</span><span class="m">${ago(r.opened)} · ${kb(r.size)}</span>
        <button class="ico rm" data-rm="${recent.indexOf(r)}" title="إزالة من القائمة (الملف لا يُحذف)">${icon("close")}</button>
      </div>`).join("")}</div>` + (!list.length ? `<p class="hint">لا يوجد ملف بهذا الاسم.</p>` : "")
    : `<div class="empty-shelf"><b>لا توجد ملفات بعد</b>افتح ملفاً أو اسحبه إلى هنا، وسيظهر هنا في المرة القادمة.</div>`}
    <div class="quick">${QUICK.map(q => `<button data-q="${q.id}">${icon(q.ic)}<span><b>${q.t}</b><small>${q.s}</small></span></button>`).join("")}</div>`;
  const sq = $("shelfQ"); if (sq) sq.oninput = () => { shelfFilter = sq.value; const pos = sq.selectionStart; renderHome(); const n = $("shelfQ"); n.focus(); n.setSelectionRange(pos, pos); };
}
$("home").addEventListener("click", async e => {
  if (e.target.closest("#heroOpen")) return openFiles();
  if (e.target.closest("#welcomeOk")) { await saveSetting({ welcomed: true }); return renderHome(); }
  if (e.target.closest("#backDoc")) { S.view = "doc"; return render(); }
  const rm = e.target.closest("[data-rm]");
  if (rm) { e.stopPropagation(); const r = recent[+rm.dataset.rm]; await run(() => post("/api/recent/remove", { path: r.path })); return loadRecent(); }
  const b = e.target.closest(".book"); if (b) return openPaths([recent[+b.dataset.i].path]);
  const q = e.target.closest("[data-q]"); if (!q) return;
  const id = q.dataset.q;
  if (id === "open") openFiles();
  if (id === "merge") { await openFiles(); if (hasDoc()) { setMode("pages"); toast("أضف ملفات أخرى بزر «دمج ملفات» ثم رتّب الصفحات واحفظ"); } }
  if (id === "convert") { await openFiles(); if (hasDoc()) openSheet("convert"); }
  if (id === "idcard") return openIdCard();
  if (id === "batch") return run(async () => { const r = await post("/api/pick_folder", {}); if (!r.cancelled) { await refresh(); openSheet("jobs"); toast(`بدأ تحويل ${r.count} ملف — الناتج بجانب كل ملف`); } });
  if (id === "photo") { await openFiles(); if (hasDoc()) openSheet("photo"); }
  if (id === "fromimages") { await openFiles(); if (hasDoc()) { setMode("pages"); toast("رتّب الصور ثم اضغط «حفظ»"); } }
});
$("home").addEventListener("keydown", e => { if (e.key === "Enter" && e.target.classList.contains("book")) e.target.click(); });
$("homeBtn").onclick = () => { finishEditIfAny(); if (S.view === "home" && hasDoc()) { S.view = "doc"; } else { saveTab(); S.view = "home"; loadRecent(); } render(); };
$("tabAdd").onclick = openFiles;

/* ================================================================ لوحة الأوامر (Ctrl+K) */
function commands() {
  const doc = hasDoc();
  const list = [
    ["ملف", "open", "فتح ملف", "Ctrl+O", openFiles, "open"],
    ["ملف", "home", "الرئيسية — آخر الملفات", "", () => $("homeBtn").click(), "folder"],
    doc && ["ملف", "save", "حفظ باسم", "Ctrl+S", () => save(), "save"],
    doc && ["ملف", "savesel", "حفظ الصفحات المحددة فقط", "", () => saveSelected(), "pages"],
    doc && ["ملف", "searchable", "حفظ قابل للبحث (نص السكانر)", "", () => saveSearchable(), "scan"],
    doc && ["ملف", "flatten", "حفظ مع تثبيت التعليقات", "", () => save({ flatten: true }), "layers"],
    doc && ["ملف", "compress", "ضغط الملف", "", () => openSheet("compress"), "compress"],
    doc && ["ملف", "password", "حماية بكلمة مرور", "", () => openSheet("password"), "lock"],
    doc && ["ملف", "print", "طباعة (اختيار حجم الورق A4، A3…)", "Ctrl+P", () => openPrint(), "print"],
    doc && ["ملف", "resize", "حفظ بحجم ورق آخر (A3، A4…)", "", () => openPrint(), "fit"],
    ["أدوات", "idcard", "طباعة هوية (الوجه والظهر بورقة وحدة)", "", () => openIdCard(), "id"],
    doc && ["ملف", "close", "إغلاق الملف", "Ctrl+W", () => closeDoc(S.docId), "close"],
    doc && ["تحويل", "convert", "تحويل إلى Word و Excel", "", () => openSheet("convert"), "word"],
    doc && ["تحويل", "images", "تصدير الصفحات صوراً", "", () => openSheet("images"), "image"],
    ["تحويل", "jobs", "التحويلات السابقة", "", () => openSheet("jobs"), "list"],
    doc && ["عرض", "find", "بحث في الملف", "Ctrl+F", () => openDrawer("search"), "search"],
    doc && ["عرض", "thumbs", "الصفحات المصغرة", "", () => openDrawer("thumbs"), "sidebar"],
    doc && ["عرض", "outline", "فهرس الملف", "", () => openDrawer("outline"), "list"],
    doc && ["عرض", "annots", "قائمة التعليقات والملاحظات", "", () => openDrawer("annots"), "comment"],
    doc && ["عرض", "spread", "عرض صفحتين متقابلتين (كتاب)", "", toggleSpread, "read"],
    doc && ["عرض", "fitw", "ملء العرض", "Ctrl+0", () => setFit("width"), "fitw"],
    doc && ["عرض", "fitp", "الصفحة كاملة", "", () => setFit("page"), "fit"],
    ["عرض", "theme", "تغيير المظهر (فاتح، دافئ، ليلي)", "", cycleTheme, "moon"],
    ["عرض", "full", "ملء الشاشة", "F11", toggleFull, "full"],
    doc && ["أدوات", "compare", "مقارنة ملفين PDF", "", () => openCompare(), "diff"],
    doc && ["أدوات", "register", "ختم وارد / صادر برقم تسلسلي", "", () => openSheet("register"), "inbox"],
    doc && ["أدوات", "sensitive", "إخفاء البيانات الحساسة (الرقم المدني، الهواتف، الآيبان)", "", () => openSheet("sensitive"), "shield"],
    doc && ["الصفحات", "photo", "تنظيف صور الجوال (قص، ميلان، ظلال)", "", () => openSheet("photo"), "photo"],
    ["تحويل", "batch", "تحويل مجلد كامل إلى Word و Excel", "", () => run(async () => { const r = await post("/api/pick_folder", {}); if (!r.cancelled) { await refresh(); openSheet("jobs"); } }), "folders"],
    ["تحويل", "review", "مراجعة ملف تحويل (.doc.json)", "", () => openReviewDialog(), "replace"],
    ["البرنامج", "glossary", "القاموس الخاص (الأسماء والمصطلحات)", "", () => openSheet("glossary"), "list"],
    doc && ["تعليق", "highlight", "تظليل", "", () => startTool("annotate", "highlight"), "highlight"],
    doc && ["تعليق", "underline", "تسطير", "", () => startTool("annotate", "underline"), "underline"],
    doc && ["تعليق", "strike", "شطب", "", () => startTool("annotate", "strike"), "strike"],
    doc && ["تعليق", "note", "ملاحظة", "", () => startTool("annotate", "note"), "note"],
    doc && ["تعليق", "ink", "رسم بالقلم", "", () => startTool("annotate", "ink"), "pen"],
    doc && ["تعليق", "rect", "مستطيل / دائرة / سهم", "", () => startTool("annotate", "rect"), "rect"],
    doc && ["تحرير", "text", "إضافة نص", "", () => startTool("edit", "text"), "text"],
    doc && ["تحرير", "replace", "تعديل نص موجود", "", () => startTool("edit", "replace"), "replace"],
    doc && ["تحرير", "whiteout", "تبييض (مسح)", "", () => startTool("edit", "whiteout"), "whiteout"],
    doc && ["تحرير", "image", "إضافة صورة", "", () => startTool("edit", "image"), "image"],
    doc && ["تحرير", "redact", "إخفاء نهائي لمنطقة", "", () => startTool("edit", "redact"), "redact"],
    doc && ["تحرير", "redactWord", "إخفاء كلمة أو رقم في كل الملف", "", () => openSheet("redactWord"), "redact"],
    doc && ["توقيع", "sign", "توقيع", "", () => startTool("sign", "signature"), "sign"],
    doc && ["توقيع", "stamp", "ختم (صورة)", "", () => startTool("sign", "stampimg"), "stamp"],
    doc && ["الصفحات", "pages", "تنظيم الصفحات", "", () => setMode("pages"), "pages"],
    doc && ["الصفحات", "rotate", "تدوير الصفحة الحالية", "", () => pageEdit("rotate", { angle: 90 }, [S.current]), "rotr"],
    doc && ["الصفحات", "delete", "حذف الصفحة الحالية", "", () => pageEdit("delete", {}, [S.current]), "trash"],
    doc && ["الصفحات", "blank", "إدراج صفحة فارغة", "", () => insertBlank(), "blank"],
    doc && ["الصفحات", "merge", "دمج ملفات أخرى", "", appendFiles, "merge"],
    doc && ["الصفحات", "split", "فصل إلى ملفات", "", () => openSheet("split"), "split"],
    doc && ["أدوات", "watermark", "علامة مائية", "", () => openSheet("watermark"), "water"],
    doc && ["أدوات", "numbers", "ترقيم الصفحات", "", () => openSheet("numbers"), "hash"],
    doc && ["أدوات", "header", "رأس وتذييل", "", () => openSheet("header"), "header"],
    doc && ["أدوات", "forms", "تعبئة النماذج", "", () => openSheet("forms"), "form"],
    doc && ["أدوات", "props", "خصائص الملف", "", () => openSheet("props"), "info"],
    ["البرنامج", "settings", "الإعدادات", "", () => openSheet("settings"), "gear"],
  ];
  return list.filter(Boolean).map(([group, id, label, keys, fn, ic]) => ({ group, id, label, keys, fn, ic }));
}
const foldAr = s => String(s).toLowerCase().replace(/[أإآ]/g, "ا").replace(/ة/g, "ه").replace(/ى/g, "ي").replace(/[ً-ٟ]/g, "");
const SYN = { "دمج": "merge", "word": "convert", "وورد": "convert", "اكسل": "convert", "excel": "convert", "توقيع": "sign", "ختم": "stamp", "صفحه": "pages", "تدوير": "rotate", "بحث": "find", "ليلي": "theme", "مقارنه": "compare", "فرق": "compare", "قاموس": "glossary", "مراجعه": "review", "تعليقات": "annots", "صفحتين": "spread", "كتاب": "spread", "وارد": "register", "صادر": "register", "سجل": "register", "مدني": "sensitive", "حساس": "sensitive", "هاتف": "sensitive", "ايبان": "sensitive", "جوال": "photo", "صوره": "photo", "ظل": "photo", "مجلد": "batch", "دفعه": "batch", "ماركداون": "markdown", "md": "markdown", "تلخيص": "markdown", "ارشيف": "archive", "أرشيف": "archive", "فهرس": "archive", "اسعار": "prices", "أسعار": "prices", "تدقيق": "prices", "حسابات": "prices", "بيانات": "letters", "كتب": "letters", "شركات": "letters" };
let palItems = [], palIdx = 0;
function openPalette() {
  if (document.querySelector("dialog[open]")) return;
  $("palQ").value = ""; renderPalette(); $("palette").showModal(); $("palQ").focus();
}
function renderPalette() {
  const q = foldAr($("palQ").value.trim());
  const all = commands();
  palItems = !q ? all : all.filter(c => foldAr(c.label + " " + c.group).includes(q) || Object.entries(SYN).some(([k, v]) => foldAr(k).includes(q) && c.id === v));
  palIdx = 0;
  let last = null, html = "";
  palItems.forEach((c, i) => {
    if (!q && c.group !== last) { html += `<div class="pal-group">${c.group}</div>`; last = c.group; }
    html += `<div class="pal ${i === palIdx ? "on" : ""}" role="option" data-i="${i}">${icon(c.ic)}<span>${esc(c.label)}</span>${c.keys ? `<kbd>${c.keys}</kbd>` : ""}</div>`;
  });
  $("palList").innerHTML = html || `<p class="hint" style="padding:12px">لا يوجد أمر بهذا الاسم.</p>`;
}
function palMove(d) {
  if (!palItems.length) return;
  palIdx = (palIdx + d + palItems.length) % palItems.length;
  $("palList").querySelectorAll(".pal").forEach(el => el.classList.toggle("on", +el.dataset.i === palIdx));
  const on = $("palList").querySelector(".pal.on"); if (on) on.scrollIntoView({ block: "nearest" });
}
function palRun(i) { const c = palItems[i]; if (!c) return; $("palette").close(); setTimeout(() => c.fn(), 0); }
$("palQ").addEventListener("input", renderPalette);
$("palQ").addEventListener("keydown", e => {
  if (e.key === "ArrowDown") { e.preventDefault(); palMove(1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); palMove(-1); }
  else if (e.key === "Enter") { e.preventDefault(); palRun(palIdx); }
});
$("palList").addEventListener("click", e => { const el = e.target.closest(".pal"); if (el) palRun(+el.dataset.i); });
$("palette").addEventListener("click", e => { if (e.target === $("palette")) $("palette").close(); });
$("cmdBtn").onclick = openPalette;

/* ================================================================ ملء الشاشة وإخفاء الأدوات أثناء القراءة */
function toggleFull() {
  if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen().catch(() => {});
}
let idleTimer = null;
function chromeOn() {
  document.body.classList.remove("chrome-off");
  clearTimeout(idleTimer);
  if (S.view === "doc" && S.mode === "read" && S.settings.autohide !== false && !S.sheet)
    idleTimer = setTimeout(() => {
      if (S.mode === "read" && !S.sheet && !document.querySelector("dialog[open]") && !$("pill").matches(":hover") && !$("dock").matches(":hover"))
        document.body.classList.add("chrome-off");
    }, 2600);
}
document.addEventListener("mousemove", e => {
  if (!document.body.classList.contains("chrome-off")) { if (Math.abs(e.movementX) + Math.abs(e.movementY) > 2) chromeOn(); return; }
  const h = window.innerHeight;
  if (e.clientY < 140 || e.clientY > h - 120) chromeOn();
}, { passive: true });

/* ================================================================ التحويلات (متابعة) */
async function refresh() {
  try { S.app = await api("/api/state"); } catch (e) { toast("البرنامج متوقف — أعد تشغيل MHMD", true); return; }
  const busy = S.app.jobs.filter(j => j.status === "running" || j.status === "queued").length;
  $("jobsBtn").hidden = !S.app.jobs.length;
  $("jobsCount").textContent = busy || "";
  const wt = S.app.ws_task;
  $("wsTaskBar").hidden = !wt;
  if (wt) {
    $("wsTaskTxt").textContent = `${wt.label}: ${wt.done} من ${wt.total}`;
    $("wsTaskFill").style.width = Math.round(100 * wt.done / Math.max(1, wt.total)) + "%";
  }
  if (S.app.inbox) inbox();
  if (S.sheet === "jobs" || S.sheet === "convert") renderJobs();
}
function loop() {
  const busy = S.app.ws_task || S.app.jobs.some(j => j.status === "running" || j.status === "queued");
  refresh().finally(() => setTimeout(loop, busy ? 650 : 2500));
}
$("jobsBtn").onclick = () => S.sheet === "jobs" ? closeSheet() : openSheet("jobs");
$("settingsBtn").onclick = () => S.sheet === "settings" ? closeSheet() : openSheet("settings");

/* ================================================================ لوحة المفاتيح */
const typing = el => !!el && (el.isContentEditable || el.tagName === "TEXTAREA" || el.tagName === "SELECT" ||
  (el.tagName === "INPUT" && /^(text|search|number|password|email|url|tel)$/i.test(el.type)));
document.addEventListener("keydown", e => {
  chromeOn();
  const mod = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
  if (mod && k === "k") { e.preventDefault(); return openPalette(); }
  if (mod && k === "o") { e.preventDefault(); return openFiles(); }
  if (mod && k === "s" && hasDoc()) { e.preventDefault(); return save(); }
  if (mod && k === "p") { e.preventDefault(); if (!document.querySelector("dialog[open]") && hasDoc()) openPrint(); return; }
  if (mod && k === "f" && hasDoc()) { e.preventDefault(); return openDrawer("search"); }
  if (mod && k === "w" && hasDoc() && S.view === "doc") { e.preventDefault(); return closeDoc(S.docId); }
  if (mod && e.key === "Tab") {
    e.preventDefault();
    const docs = (S.ws.docs || []).filter(d => d.pages); if (docs.length < 2) return;
    const i = docs.findIndex(d => d.id === S.docId);
    return switchDoc(docs[(i + (e.shiftKey ? -1 : 1) + docs.length) % docs.length].id);
  }
  if (e.key === "F11") { e.preventDefault(); return toggleFull(); }
  if (document.querySelector("dialog[open]")) return;
  if (typing(document.activeElement)) return;
  if (S.view !== "doc" || !hasDoc()) return;
  if (editorKeys(e)) return;
  if (mod && (k === "=" || k === "+")) { e.preventDefault(); return zoomBy(1.15); }
  if (mod && k === "-") { e.preventDefault(); return zoomBy(1 / 1.15); }
  if (mod && k === "0") { e.preventDefault(); return setFit("width"); }
  if (mod && k === "a" && S.mode === "read" && typeof selectPageText === "function") {
    e.preventDefault();
    if (!selectPageText(pageEl(S.current) || $("pages").querySelector(".page"))) toast("نص هذه الصفحة لسه يتجهز… لحظات", true);
    return;
  }
  if (mod && k === "a") { e.preventDefault(); S.selected = new Set(S.ws.pages.map(p => p.uid)); return render(); }
  if (e.key === "Escape") {
    if (S.sheet) return closeSheet();
    if (S.placing) { S.placing = null; renderToolbar(); return applyCursor(); }
    if (S.tool && S.mode !== "pages") { S.tool = null; renderToolbar(); return applyCursor(); }
    if (S.selected.size > 1) { S.selected.clear(); return render(); }
    if (S.mode !== "read") return setMode("read");
    return;
  }
  if (e.key === "Delete" && S.mode === "pages" && S.selected.size) return pageEdit("delete");
  if (["PageDown", "PageUp", "Home", "End"].includes(e.key) || (S.mode === "read" && ["ArrowLeft", "ArrowRight", " "].includes(e.key))) {
    e.preventDefault();
    const i = S.ws.pages.findIndex(p => p.uid === S.current);
    // في العربي: السهم الأيسر = الصفحة التالية
    let n = { PageDown: i + 1, ArrowLeft: i + 1, " ": e.shiftKey ? i - 1 : i + 1, PageUp: i - 1, ArrowRight: i - 1, Home: 0, End: S.ws.pages.length - 1 }[e.key];
    n = Math.max(0, Math.min(S.ws.pages.length - 1, n));
    goTo(S.ws.pages[n].uid);
  }
});
document.addEventListener("change", e => { if (/SELECT/.test(e.target.tagName) || /^(color|checkbox|range|radio)$/.test(e.target.type)) setTimeout(() => e.target.blur(), 0); });
window.addEventListener("beforeunload", e => { if (!S.app.desktop && unsavedCount()) { e.preventDefault(); e.returnValue = ""; } });
function unsavedCount() { return (S.ws.docs || []).filter(d => d.dirty).length + (objsDirty() ? 1 : 0); }

/* واجهة للنافذة (desktop.py) */
window.MHMD = { inbox, unsaved: unsavedCount };
