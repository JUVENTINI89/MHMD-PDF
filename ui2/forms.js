/* MHMD — تعبئة النماذج مباشرة على الصفحة: تضغط على الخانة وتكتب (والقائمة الجانبية اختيارية). */
"use strict";

const FORM = { sig: "", fields: [], loading: null };
const formSig = () => S.docId + "|" + S.ws.pages.map(p => p.uid + ":" + p.v).join(",");

async function loadFormFields() {
  const sig = formSig();
  if (FORM.sig === sig) return FORM.fields;
  if (FORM.loading && FORM.loading.sig === sig) return FORM.loading.p;
  const p = post("/api/ws/forms").then(r => { FORM.sig = sig; FORM.fields = r.fields || []; FORM.loading = null; return FORM.fields; })
    .catch(() => { FORM.loading = null; return []; });
  FORM.loading = { sig, p };
  return p;
}

/* طبقة الخانات فوق كل صفحة (وضع القراءة فقط، حتى لا تعطل أدوات التحرير والتعليق) */
function drawFormLayer() {
  const on = hasDoc() && S.view === "doc" && S.mode === "read" && S.ws.forms;
  if (!on) { document.querySelectorAll(".flayer").forEach(x => x.remove()); return; }
  if (FORM.sig !== formSig()) { loadFormFields().then(() => drawFormLayer()); return; }
  for (const el of $("pages").querySelectorAll(".page")) {
    const uid = el.dataset.uid, fields = FORM.fields.filter(f => f.uid === uid);
    let layer = el.querySelector(".flayer");
    const key = FORM.sig;
    if (layer && layer.dataset.sig === key) continue;
    if (layer && layer.contains(document.activeElement)) continue;      // لا نرسم فوق خانة يكتب فيها
    if (layer) layer.remove();
    if (!fields.length) continue;
    layer = document.createElement("div");
    layer.className = "flayer"; layer.dataset.sig = key;
    layer.innerHTML = fields.map(f => {
      const i = FORM.fields.indexOf(f);
      if (f.type === "Digits") return f.parts.map((p, k) => `<input class="fbox digit" data-fi="${i}" data-k="${k}" maxlength="1" inputmode="numeric"
          style="${pos(p.rect)}" value="${esc(p.value || "")}" aria-label="${esc(f.name)} ${k + 1}" autocomplete="off">`).join("");
      if (f.type === "CheckBox") return `<button class="fbox fcheck" data-fi="${i}" style="${pos(f.rect)}" title="${esc(f.name)}: اضغط للاختيار" aria-label="${esc(f.name)}"></button>`;
      if (f.choices) return `<select class="fbox" data-fi="${i}" style="${pos(f.rect)}" aria-label="${esc(f.name)}">${f.choices.map(c => `<option ${c == f.value ? "selected" : ""}>${esc(c)}</option>`).join("")}</select>`;
      return `<input class="fbox ftext" data-fi="${i}" style="${pos(f.rect)}" value="${esc(f.value || "")}" dir="auto" aria-label="${esc(f.name)}" title="${esc(f.name)}" autocomplete="off">`;
    }).join("");
    el.appendChild(layer);
    sizeFormText(el);
  }
}
const pos = r => `left:${r[0] * 100}%;top:${r[1] * 100}%;width:${(r[2] - r[0]) * 100}%;height:${(r[3] - r[1]) * 100}%`;
function sizeFormText(el) {
  for (const b of el.querySelectorAll(".flayer input,.flayer select")) b.style.fontSize = Math.max(9, Math.min(22, b.offsetHeight * 0.58)) + "px";
}

/* قيم الخانات من على الصفحة → الملف */
function pageValues(i) {
  const f = FORM.fields[i]; if (!f) return [];
  if (f.type === "Digits")
    return f.parts.map((p, k) => { const b = document.querySelector(`.flayer [data-fi="${i}"][data-k="${k}"]`); return { uid: f.uid, xref: p.xref, value: b ? b.value : p.value || "" }; });
  const b = document.querySelector(`.flayer [data-fi="${i}"]`);
  return [{ uid: f.uid, xref: f.xref, value: b ? b.value : f.value || "" }];
}
async function commitField(i, values) {
  const f = FORM.fields[i]; if (!f) return;
  values = values || pageValues(i);
  const now = f.type === "Digits" ? values.map(v => v.value).join("") : values[0].value;
  const was = f.type === "Digits" ? f.parts.map(p => p.value || "").join("") : f.value || "";
  if (now === was) return;
  if (f.type === "Digits") values.forEach((v, k) => { f.parts[k].value = v.value; }); else f.value = now;
  f.value = now;
  const r = await run(() => post("/api/ws/fill_forms", { values })); if (!r) return;
  setWs(r);
  FORM.sig = formSig();                                   // قيمنا محدثة محلياً: لا داعي لإعادة القراءة
  document.querySelectorAll(".flayer").forEach(l => { if (!l.contains(document.activeElement)) l.dataset.sig = FORM.sig; });
  syncFormList(f, now);
}
/* القائمة الجانبية (إن كانت مفتوحة) تتبع ما كُتب على الصفحة */
function syncFormList(f, value) {
  if (S.sheet !== "forms" || typeof formFields === "undefined") return;
  const i = formFields.findIndex(x => x.uid === f.uid && x.xref === f.xref); if (i < 0) return;
  const row = document.querySelector(`#formList [data-ff="${i}"]`); if (!row) return;
  formFields[i].value = value;
  if (f.type === "CheckBox") row.querySelectorAll(".ffcheck button").forEach(b => b.classList.toggle("on", b.dataset.fv === value));
  else { const el = row.querySelector("input,select"); if (el) el.value = value; }
  formSent.set(i, JSON.stringify(formValues(i)));
}
function markListRow(f) {
  if (S.sheet !== "forms" || typeof formFields === "undefined") return;
  const i = formFields.findIndex(x => x.uid === f.uid && x.xref === f.xref);
  document.querySelectorAll("#formList .ffld.cur").forEach(x => x.classList.remove("cur"));
  const row = i >= 0 && document.querySelector(`#formList [data-ff="${i}"]`);
  if (row) { row.classList.add("cur"); row.scrollIntoView({ block: "nearest" }); }
}

$("pages").addEventListener("focusin", e => {
  const b = e.target.closest(".flayer .fbox"); if (!b) return;
  const f = FORM.fields[+b.dataset.fi]; if (f) markListRow(f);
  // تحديد النص فقط إن بقيت الخانة نفسها مركّزة (select() في Chrome يرجّع التركيز للخانة)
  if (b.select) setTimeout(() => { if (document.activeElement === b) b.select(); }, 0);
});
$("pages").addEventListener("focusout", e => {
  const b = e.target.closest(".flayer .fbox"); if (!b || b.classList.contains("fcheck")) return;
  const i = +b.dataset.fi;
  // خانات الرقم: نكتب بعد ما يطلع من آخر خانة في المجموعة
  if (b.classList.contains("digit") && e.relatedTarget && e.relatedTarget.dataset && e.relatedTarget.dataset.fi === b.dataset.fi) return;
  commitField(i);
});
$("pages").addEventListener("change", e => { const b = e.target.closest(".flayer select"); if (b) commitField(+b.dataset.fi); });
$("pages").addEventListener("input", e => {
  const b = e.target.closest(".flayer .digit"); if (!b || !b.value) return;
  const next = b.parentElement.querySelector(`[data-fi="${b.dataset.fi}"][data-k="${+b.dataset.k + 1}"]`);
  if (next) next.focus();
});
$("pages").addEventListener("keydown", e => {
  const b = e.target.closest(".flayer .fbox"); if (!b) return;
  e.stopPropagation();                                    // اختصارات البرنامج لا تعمل أثناء الكتابة في الخانة
  if (b.classList.contains("digit") && e.key === "Backspace" && !b.value) {
    const prev = b.parentElement.querySelector(`[data-fi="${b.dataset.fi}"][data-k="${+b.dataset.k - 1}"]`);
    if (prev) { e.preventDefault(); prev.value = ""; prev.focus(); }
  }
  if (e.key === "Enter") { e.preventDefault(); const all = [...document.querySelectorAll(".flayer .fbox")]; const n = all[all.indexOf(b) + 1]; (n || b).focus(); if (!n) b.blur(); }
  if (e.key === "Escape") b.blur();
});

/* خانة الاختيار: قائمة صغيرة — بدون، علامة صح، تظليل */
$("pages").addEventListener("click", e => {
  const b = e.target.closest(".flayer .fcheck"); if (!b) return;
  e.stopPropagation();
  const f = FORM.fields[+b.dataset.fi]; if (!f) return;
  markListRow(f);
  const m = $("ffMenu"), r = b.getBoundingClientRect();
  m.dataset.fi = b.dataset.fi;
  m.querySelector(".ffname").textContent = f.name || "خيار";
  m.querySelectorAll("button[data-fv]").forEach(x => x.classList.toggle("on", x.dataset.fv === (f.value || "")));
  m.hidden = false;
  const mw = m.offsetWidth, mh = m.offsetHeight;
  m.style.left = Math.max(8, Math.min(innerWidth - mw - 8, r.left + r.width / 2 - mw / 2)) + "px";
  m.style.top = (r.bottom + mh + 12 < innerHeight ? r.bottom + 8 : r.top - mh - 8) + "px";
  m.querySelector("button.on, button[data-fv]").focus();
});
$("ffMenu").addEventListener("click", e => {
  const x = e.target.closest("button[data-fv]"); if (!x) return;
  const m = $("ffMenu"), i = +m.dataset.fi, f = FORM.fields[i]; m.hidden = true;
  if (f) commitField(i, [{ uid: f.uid, xref: f.xref, value: x.dataset.fv }]);
});
document.addEventListener("pointerdown", e => { if (!$("ffMenu").hidden && !e.target.closest("#ffMenu,.fcheck")) $("ffMenu").hidden = true; });
document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("ffMenu").hidden) $("ffMenu").hidden = true; });
window.addEventListener("resize", () => document.querySelectorAll(".page").forEach(sizeFormText));
