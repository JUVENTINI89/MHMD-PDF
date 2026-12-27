/* MHMD — الواجهة الجديدة: شريط أدوات ظاهر دائماً (مثل Word) بأربع مجموعات.
   كل زر يستدعي نفس وظائف الواجهة الحديثة، فأي ميزة جديدة تشتغل في الواجهتين. */
"use strict";

const RIBBON = [
  ["ملف", [
    ["open", "open", "فتح", () => openFiles(), false],
    ["save", "save", "حفظ", () => save(), true],
    ["print", "print", "طباعة", () => openPrint(), true],
    ["merge", "merge", "دمج", () => hasDoc() ? (S.mode === "pages" ? combineFiles() : (setMode("pages"), combineFiles())) : openFiles(), false],
  ]],
  ["الصفحات", [
    ["pages", "pages", "ترتيب", () => setMode("pages"), true, () => S.mode === "pages"],
    ["split", "split", "فصل", () => openSheet("split"), true, () => S.sheet === "split"],
    ["compress", "compress", "ضغط", () => openSheet("compress"), true, () => S.sheet === "compress"],
    ["numbers", "hash", "ترقيم", () => openSheet("numbers"), true, () => S.sheet === "numbers"],
    ["images", "image", "صور", () => openSheet("images"), true, () => S.sheet === "images"],
    ["photo", "photo", "تنظيف", () => openSheet("photo"), true, () => S.sheet === "photo"],
  ]],
  ["تحرير", [
    ["annotate", "highlight", "تعليق", () => setMode("annotate"), true, () => S.mode === "annotate"],
    ["edit", "edit", "نص", () => setMode("edit"), true, () => S.mode === "edit"],
    ["sign", "sign", "توقيع", () => setMode("sign"), true, () => S.mode === "sign"],
    ["forms", "form", "نموذج", () => openSheet("forms"), true, () => S.sheet === "forms"],
    ["register", "inbox", "وارد", () => openSheet("register"), true, () => S.sheet === "register"],
    ["sensitive", "shield", "إخفاء", () => openSheet("sensitive"), true, () => S.sheet === "sensitive"],
  ]],
  ["تحويل", [
    ["convert", "word", "Word و Excel", () => openSheet("convert"), true, () => S.sheet === "convert"],
    ["idcard", "id", "هوية", () => openIdCard(), false],
    ["compare", "diff", "مقارنة", () => openCompare(), true],
  ]],
];

function buildRibbon() {
  const rb = document.createElement("nav");
  rb.id = "ribbon"; rb.setAttribute("role", "toolbar"); rb.setAttribute("aria-label", "الأدوات");
  rb.innerHTML = RIBBON.map(([group, items]) => `<div class="rgroup" role="group" aria-label="${group}">
      <div class="ritems">${items.map(([id, ic, label]) =>
        `<button class="rbtn" data-r="${id}" title="${label}"><svg><use href="#i-${ic}"/></svg><span>${label}</span></button>`).join("")}</div>
      <small>${group}</small></div>`).join("")
    + `<span class="rspring"></span>
      <div class="rgroup end"><div class="ritems">
        <button class="rbtn" data-r="tools" title="كل أدوات الملف: علامة مائية، رأس وتذييل، حماية…"><svg><use href="#i-tools"/></svg><span>المزيد</span></button>
      </div><small>&nbsp;</small></div>`;
  $("top").after(rb);
  rb.addEventListener("click", e => {
    const b = e.target.closest(".rbtn"); if (!b || b.disabled) return;
    if (b.dataset.r === "tools") return S.sheet === "tools" ? closeSheet() : openSheet("tools");
    for (const [, items] of RIBBON) for (const [id, , , act] of items) if (id === b.dataset.r) {
      finishEditIfAny();
      return Promise.resolve(act()).catch(err => toast(err.message, true));
    }
  });
}
function updateRibbon() {
  const rb = $("ribbon"); if (!rb) return;
  const doc = hasDoc() && S.view === "doc";
  for (const [, items] of RIBBON) for (const [id, , , , needs, on] of items) {
    const b = rb.querySelector(`[data-r="${id}"]`); if (!b) continue;
    b.disabled = needs && !doc;
    b.classList.toggle("on", !!(doc && on && on()));
    b.setAttribute("aria-pressed", b.classList.contains("on") ? "true" : "false");
  }
  const sv = rb.querySelector('[data-r="save"]');
  if (sv) sv.classList.toggle("dirty", !!(S.ws && S.ws.dirty));
  rb.querySelector('[data-r="tools"]').classList.toggle("on", S.sheet === "tools");
  document.body.classList.toggle("with-toolbar", !$("toolbar").hidden && !$("dock").hidden);
}

buildRibbon();
/* كل إعادة رسم في البرنامج تحدّث حالة الأزرار (المفعّل، غير المتاح، الحفظ) */
const _render = render;
render = function () { _render.apply(this, arguments); updateRibbon(); };
const _openSheet = openSheet;
openSheet = function () { const r = _openSheet.apply(this, arguments); updateRibbon(); return r; };
const _closeSheet = closeSheet;
closeSheet = function () { const r = _closeSheet.apply(this, arguments); updateRibbon(); return r; };
document.body.classList.remove("chrome-off");
