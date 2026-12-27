/* MHMD — مراجعة التحويل داخل الواجهة + مقارنة ملفين PDF. */
"use strict";

/* ================================================================ مراجعة التحويل */
const RV = { rid: null, items: [], edits: {}, filter: "flagged", q: "", idx: -1, cur: null };

async function openReviewJob(jobId) {
  const r = await run(() => post("/api/review/load", { id: jobId }));
  if (r && !r.cancelled) showReview(r);
}
async function openReviewDialog(path) {
  const r = await run(() => post("/api/review/load", path ? { path } : {}));
  if (r && !r.cancelled) showReview(r);
}
function showReview(r) {
  RV.rid = r.rid; RV.items = r.items || []; RV.edits = {}; RV.idx = -1; RV.cur = null;
  RV.filter = r.flagged ? "flagged" : "all";
  $("rvTitle").textContent = "مراجعة التحويل — " + (r.name || "");
  $("rvQ").value = ""; RV.q = "";
  updateRvTabs(); renderRvStats(); renderRvList();
  const first = filteredRv()[0];
  if (first) selectRv(first.idx);
  else { $("rvCrop").innerHTML = `<span class="hint">لا توجد عناصر في هذا التصفية.</span>`; $("rvText").value = ""; $("rvMeta").innerHTML = ""; }
  $("reviewDlg").showModal();
}
function renderRvStats() {
  const fl = RV.items.filter(x => (x.review && !(x.idx in RV.edits)) || x.mismatch).length;
  const ed = Object.keys(RV.edits).length;
  $("rvStats").textContent = `${RV.items.length} مقطعاً · ${fl} للمراجعة` + (ed ? ` · ${ed} معدّلاً` : "");
}
function updateRvTabs() {
  for (const b of $("rvFilter").children) b.classList.toggle("on", b.dataset.f === RV.filter);
}
function filteredRv() {
  const q = foldAr(RV.q);
  return RV.items.filter(x => {
    if (RV.filter === "flagged" && !x.review && !x.mismatch && !(x.idx in RV.edits)) return false;
    const t = x.idx in RV.edits ? RV.edits[x.idx] : x.text;
    if (q && !foldAr(t + " " + x.label).includes(q)) return false;
    return true;
  });
}
function renderRvList() {
  const list = filteredRv();
  $("rvList").innerHTML = list.length ? list.map(x => {
    const t = x.idx in RV.edits ? RV.edits[x.idx] : x.text;
    const cls = x.mismatch ? "bad" : (x.review && !(x.idx in RV.edits)) ? "warn" : "";
    return `<div class="rv-item ${cls} ${x.idx === RV.idx ? "on" : ""}" data-idx="${x.idx}">
      <small>ص ${x.page} · ${esc(x.label)}${x.mismatch ? " · مجموع مختلف" : x.review ? " · للمراجعة" : ""}</small>
      <div>${esc(t.slice(0, 75) || "(فارغ)")}</div></div>`;
  }).join("") : `<p class="hint" style="padding:12px">لا توجد عناصر مطابقة.</p>`;
}
function commitRv() {
  if (RV.cur == null) return;
  const val = $("rvText").value;
  if (val !== RV.cur.text) RV.edits[RV.cur.idx] = val;
  else delete RV.edits[RV.cur.idx];
  renderRvStats();
}
async function selectRv(idx) {
  commitRv();
  const item = RV.items.find(x => x.idx === idx); if (!item) return;
  RV.idx = idx; RV.cur = item;
  $("rvText").value = idx in RV.edits ? RV.edits[idx] : item.text;
  $("rvMeta").innerHTML = `<span>صفحة ${item.page} · ${esc(item.label)}</span>` +
    (item.mismatch ? `<span class="fact warn">المجموع المسجل ${item.mismatch[0]} ≠ المحسوب ${item.mismatch[1]}</span>` : "");
  renderRvList();
  const activeEl = $("rvList").querySelector(".rv-item.on"); if (activeEl) activeEl.scrollIntoView({ block: "nearest" });
  $("rvCrop").innerHTML = `<span class="hint">جارٍ تحميل صورة الأصل…</span>`;
  const r = await run(() => post("/api/review/crop", { rid: RV.rid, idx }));
  if (RV.idx !== idx) return;
  $("rvCrop").innerHTML = r && r.image ? `<img src="${r.image}" alt="صورة الأصل">` : `<span class="hint">تعذر عرض صورة الأصل.</span>`;
}
$("rvFilter").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  RV.filter = b.dataset.f; updateRvTabs(); renderRvList();
});
$("rvQ").addEventListener("input", () => { RV.q = $("rvQ").value.trim(); renderRvList(); });
$("rvList").addEventListener("click", e => { const it = e.target.closest(".rv-item"); if (it) selectRv(+it.dataset.idx); });
$("rvPrev").onclick = () => { const list = filteredRv(); const i = list.findIndex(x => x.idx === RV.idx); if (i > 0) selectRv(list[i - 1].idx); };
$("rvNext").onclick = () => { const list = filteredRv(); const i = list.findIndex(x => x.idx === RV.idx); if (i + 1 < list.length) selectRv(list[i + 1].idx); };
$("rvGloss").onclick = () => run(async () => {
  const el = $("rvText"), sel = el.value.slice(el.selectionStart, el.selectionEnd).trim();
  const term = sel || el.value.trim().split(/\s+/)[0] || "";
  if (!term) return toast("ظلل الكلمة في مربع النص أولاً", true);
  const r = await post("/api/glossary", { add: term });
  toast(`أُضيفت «${term}» للقاموس الخاص (${r.count} كلمة)`);
});
$("rvSave").onclick = () => run(async () => {
  commitRv();
  const b = $("rvSave"); b.disabled = true; b.textContent = "جارٍ التصدير…";
  try {
    const r = await post("/api/review/save", { rid: RV.rid, edits: RV.edits });
    if (r && r.ok) {
      RV.items = r.items; RV.edits = {};
      if (RV.cur) RV.cur = RV.items.find(x => x.idx === RV.idx) || null;
      renderRvStats(); renderRvList();
      toast(`تم حفظ التعديلات وإعادة تصدير Word و Excel (${r.review_items} للمراجعة)`);
    }
  } finally { b.disabled = false; b.innerHTML = `${icon("check")}حفظ وإعادة تصدير Word و Excel`; }
});

/* ================================================================ مقارنة ملفين PDF */
const CMP = { data: null, page: 1, view: "diff", cache: {} };

async function openCompare(otherDoc) {
  if (!hasDoc()) return toast("افتح الملف الأول أولاً", true);
  finishEditIfAny();
  toast("جارٍ مقارنة الملفين…");
  const r = await run(() => post("/api/ws/compare", otherDoc ? { other_doc: otherDoc } : {}));
  if (!r || r.cancelled) return;
  CMP.data = r; CMP.cache = {}; CMP.view = "diff";
  $("cmpTitle").textContent = `مقارنة: ${r.name_a} ⇄ ${r.name_b}`;
  $("cmpStats").textContent = `${r.pages_a} صفحة مقابل ${r.pages_b} · ${r.changed} صفحة مختلفة`;
  renderCmpList();
  const first = (r.pages || []).find(p => p.status !== "same") || (r.pages || [])[0];
  if (first) selectCmpPage(first.page);
  $("cmpDlg").showModal();
}
function renderCmpList() {
  const onlyDiff = $("cmpOnlyDiff").checked;
  const pages = (CMP.data.pages || []).filter(p => !onlyDiff || p.status !== "same");
  $("cmpList").innerHTML = pages.length ? pages.map(p => {
    const st = { same: "متطابقة", changed: `مختلفة (${p.visual_pct}%)`, added: "صفحة مضافة", removed: "صفحة محذوفة" }[p.status];
    const cls = p.status === "same" ? "" : p.status === "removed" ? "bad" : "warn";
    return `<div class="rv-item ${cls} ${p.page === CMP.page ? "on" : ""}" data-p="${p.page}">
      <small>صفحة ${p.page}</small><div>${esc(st)}</div></div>`;
  }).join("") : `<p class="hint" style="padding:12px">الملفان متطابقان تماماً!</p>`;
}
async function selectCmpPage(pno) {
  CMP.page = pno; renderCmpList();
  for (const b of $("cmpViewTabs").children) b.classList.toggle("on", b.dataset.v === CMP.view);
  const p = (CMP.data.pages || []).find(x => x.page === pno); if (!p) return;
  const body = $("cmpBody");
  if (CMP.view === "text") {
    body.innerHTML = p.text_ops.length ? p.text_ops.map(op =>
      `<div class="cmp-op ${op.kind}"><b>${op.kind === "del" ? "− محذوف من الأول:" : "+ مضاف في الثاني:"}</b><br>${op.lines.map(esc).join("<br>")}</div>`
    ).join("") : `<p class="hint">لا توجد فروقات نصية في هذه الصفحة (قد يكون الفرق بصرياً/شكلياً: ${p.visual_pct}%).</p>`;
    return;
  }
  if (!CMP.cache[pno]) {
    body.innerHTML = `<p class="hint">جارٍ رسم المقارنة…</p>`;
    CMP.cache[pno] = await run(() => post("/api/ws/compare_preview", { cmp_id: CMP.data.cmp_id, page: pno }));
  }
  const img = CMP.cache[pno]; if (!img || CMP.page !== pno) return;
  if (CMP.view === "diff") body.innerHTML = `<div class="cmp-one"><img src="${img.img_diff}" alt="الفروقات بالأحمر"></div>`;
  else body.innerHTML = `<div class="cmp-imgs"><div><small class="hint">الأول: ${esc(CMP.data.name_a)}</small><img src="${img.img_a}"></div><div><small class="hint">الثاني: ${esc(CMP.data.name_b)}</small><img src="${img.img_b}"></div></div>`;
}
$("cmpOnlyDiff").onchange = renderCmpList;
$("cmpList").addEventListener("click", e => { const it = e.target.closest(".rv-item"); if (it) selectCmpPage(+it.dataset.p); });
$("cmpViewTabs").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; CMP.view = b.dataset.v; selectCmpPage(CMP.page); });
