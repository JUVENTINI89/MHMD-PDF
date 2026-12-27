/* MHMD — اللوحة الجانبية: أدوات الملف، التحويل، الإعدادات. */
"use strict";

const SHEETS = {
  tools: "أدوات الملف", convert: "تحويل إلى Word و Excel", jobs: "التحويلات", settings: "الإعدادات",
  watermark: "علامة مائية", numbers: "ترقيم الصفحات", header: "رأس وتذييل", compress: "ضغط الملف",
  password: "حماية بكلمة مرور", props: "خصائص الملف", images: "تصدير الصفحات صوراً", split: "فصل الملف",
  redactWord: "إخفاء كلمة في كل الملف", forms: "تعبئة النماذج", glossary: "القاموس الخاص",
  register: "ختم وارد / صادر", sensitive: "إخفاء البيانات الحساسة", photo: "تنظيف صور الجوال",
};
const NEEDS_DOC = new Set(["watermark", "numbers", "header", "compress", "password", "props", "images", "split", "redactWord", "forms", "convert", "tools", "register", "sensitive", "photo"]);
function openSheet(kind) {
  if (NEEDS_DOC.has(kind) && !hasDoc()) return toast("افتح ملفاً أولاً", true);
  finishEditIfAny();
  S.sheet = kind; $("sheet").hidden = false; $("sheetTitle").textContent = SHEETS[kind] || "";
  renderSheet(); chromeOn();
  if (S.view === "doc") { renderModes(); setTimeout(() => layoutPages(false), 0); }
}
function closeSheet() {
  if (S.sheet === "forms") { flushForm(); document.querySelectorAll(".formfocus").forEach(x => x.remove()); }
  if (S.sheet === "sensitive") clearSensitiveMarks();
  S.sheet = null; $("sheet").hidden = true;
  if (S.view === "doc") { renderModes(); setTimeout(() => layoutPages(false), 0); }
  chromeOn();
}
$("sheetClose").onclick = closeSheet;
const fontOptions = v => S.fonts.map(f => `<option ${f === v ? "selected" : ""}>${esc(f)}</option>`).join("");
const scopeField = () => `<label class="field"><span>الصفحات</span><select id="pScope"><option value="all">كل الصفحات</option><option value="sel" ${S.selected.size > 1 ? "selected" : ""}>المحددة (${S.selected.size})</option></select></label>`;
const scope = () => ($("pScope") && $("pScope").value === "sel") ? selUids() : null;
let formFields = [];

function renderSheet() {
  const b = $("sheetBody"), k = S.sheet;
  if (k === "tools") {
    const items = [["watermark", "water", "علامة مائية", "«سري» أو «نسخة للمراجعة» على الصفحات"], ["numbers", "hash", "ترقيم الصفحات", "صفحة 1 من 10"],
      ["header", "header", "رأس وتذييل", "نص أعلى أو أسفل كل صفحة"], ["compress", "compress", "ضغط الملف", "حجم أصغر للإرسال بالبريد"],
      ["password", "lock", "حماية بكلمة مرور", "تشفير AES-256"], ["redactWord", "redact", "إخفاء كلمة أو رقم", "حذف حقيقي من كل الملف"],
      ["register", "inbox", "ختم وارد / صادر", "رقم تسلسلي وتاريخ، مع سجل Excel"], ["sensitive", "shield", "إخفاء البيانات الحساسة", "الرقم المدني والهواتف والآيبان تلقائياً"],
      ["photo", "photo", "تنظيف صور الجوال", "قص الحواف وتعديل الميلان وإزالة الظلال"],
      ["forms", "form", "تعبئة النماذج", "حقول PDF القابلة للتعبئة"], ["images", "image", "تصدير صور", "كل صفحة صورة PNG أو JPG"],
      ["split", "split", "فصل الملف", "إلى عدة ملفات"], ["props", "info", "خصائص الملف", "العنوان والمؤلف"],
      ["@compare", "diff", "مقارنة ملفين PDF", "كشف الفروقات النصية والبصرية"], ["glossary", "list", "القاموس الخاص", "أسماء الشركات والمصطلحات (يعمل فوراً)"],
      ["@reviewfile", "replace", "مراجعة ملف تحويل", "فتح .doc.json ومقارنته بالأصل"],
      ["@print", "print", "طباعة وحجم الورق", "A4، A3، قص الهوامش البيضاء"], ["@idcard", "id", "طباعة هوية", "الوجه والظهر بورقة وحدة"]];
    b.innerHTML = `<div class="list-acts">${items.map(([id, ic, t, s]) => `<button data-p="${id}">${icon(ic)}<span><b>${t}</b><small>${s}</small></span></button>`).join("")}</div>`;
  } else if (k === "convert" || k === "jobs") {
    b.innerHTML = (k === "convert" ? `<div class="block">
        <p class="hint" style="margin-top:0">نص الملف بنفس الخط والحجم والمحاذاة، والجداول في Excel بأرقام حقيقية تقبل الجمع. صفحات السكانر تُقرأ تلقائياً.</p>
        ${scopeField()}
        <label class="opt"><input type="checkbox" id="convOcr"> اقرأ كل الصفحات كصور (إذا كان نص الملف مخزّناً بحروف غلط)</label>
        ${S.ws.pages.some(p => p.photo) ? `<label class="opt"><input type="checkbox" id="convPhoto" checked> نظّف صور الجوال أولاً (قص الحواف وتعديل الميلان والظلال) — قراءة أدق</label>` : ""}
        <button class="primary" id="convGo">${icon("word")}تحويل</button></div>` : "")
      + `<div class="block"><button id="batchGo">${icon("folders")}تحويل مجلد كامل…</button>
        <label class="opt"><input type="checkbox" id="batchSub"> مع المجلدات الفرعية</label>
        <p class="hint" style="margin:4px 0 0">كل ملفات PDF في المجلد تتحول بالترتيب، والناتج بجانب كل ملف.</p></div>`
      + `<div id="tessNote" class="note" ${S.app.tesseract === false ? "" : "hidden"}>قراءة السكانر تحتاج برنامج Tesseract وهو غير مثبت. <button id="install">تثبيت الآن</button></div>
        <div id="jobs"></div><p class="hint">الناتج يُحفظ في مجلد بجانب الملف الأصلي (أو في ${esc(S.app.documents || "Documents\\MHMD")}).</p>`;
    renderJobs(true);
  } else if (k === "watermark") {
    b.innerHTML = `<label class="field"><span>النص</span><input id="wmText" type="text" dir="auto" value="نسخة للمراجعة"></label>
      <div class="row"><label class="field"><span>الحجم</span><input id="wmSize" type="number" value="60" min="10" max="200"></label>
      <label class="field"><span>الشفافية %</span><input id="wmOp" type="number" value="18" min="5" max="100" step="5"></label>
      <label class="field"><span>اللون</span><input id="wmColor" type="color" value="#9a9a9a"></label></div>
      <label class="field"><span>الخط</span><select id="wmFont">${fontOptions(S.style.font)}</select></label>
      <label class="field"><span>المكان</span><select id="wmLayer"><option value="front">فوق المحتوى</option><option value="behind">خلف المحتوى</option></select></label>
      ${scopeField()}<button class="primary" id="wmGo">تطبيق</button>`;
  } else if (k === "numbers") {
    b.innerHTML = `<label class="field"><span>الشكل</span><select id="nFmt"><option value="{n}">1</option><option value="صفحة {n}">صفحة 1</option>
        <option value="صفحة {n} من {total}" selected>صفحة 1 من 10</option><option value="- {n} -">- 1 -</option><option value="Page {n} of {total}">Page 1 of 10</option></select></label>
      <label class="field"><span>المكان</span><select id="nPos"><option value="bottom-center">أسفل في الوسط</option><option value="bottom-right">أسفل يمين</option>
        <option value="bottom-left">أسفل يسار</option><option value="top-center">أعلى في الوسط</option><option value="top-right">أعلى يمين</option><option value="top-left">أعلى يسار</option></select></label>
      <div class="row"><label class="field"><span>يبدأ من</span><input id="nStart" type="number" value="1" min="0"></label>
      <label class="field"><span>الحجم</span><input id="nSize" type="number" value="11" min="6" max="30"></label></div>
      <label class="field"><span>الخط</span><select id="nFont">${fontOptions(S.style.font)}</select></label>
      ${scopeField()}<button class="primary" id="nGo">ترقيم</button>`;
  } else if (k === "header") {
    b.innerHTML = `<label class="field"><span>النوع</span><select id="hKind"><option value="header">رأس الصفحة</option><option value="footer">تذييل الصفحة</option></select></label>
      <label class="field"><span>النص (اكتب {n} لرقم الصفحة)</span><input id="hText" type="text" dir="auto"></label>
      <div class="row"><label class="field"><span>المحاذاة</span><select id="hAlign"><option value="center">وسط</option><option value="right">يمين</option><option value="left">يسار</option></select></label>
      <label class="field"><span>الحجم</span><input id="hSize" type="number" value="10" min="6" max="30"></label></div>
      <label class="field"><span>الخط</span><select id="hFont">${fontOptions(S.style.font)}</select></label>
      ${scopeField()}<button class="primary" id="hGo">تطبيق</button>`;
  } else if (k === "compress") {
    const lv = ["light", "medium", "strong", "max"].includes(S.settings.compress) ? S.settings.compress : "medium";
    const L = [["light", "خفيف"], ["medium", "متوسط"], ["strong", "قوي"], ["max", "قوي جداً"]];
    b.innerHTML = `<p class="hint">يصغّر الصور داخل الملف ويضغط محتواه. النص يبقى كما هو، والملف المفتوح لا يتغير.</p>
      <div class="field"><span>درجة الضغط</span><div class="seg" id="cLevel">${L.map(([v, t]) => `<button data-v="${v}"${v === lv ? ' class="on"' : ""}>${t}</button>`).join("")}</div></div>
      <p class="hint" id="cNote"></p>
      <button class="primary" id="cGo">${icon("compress")}حفظ نسخة مضغوطة…</button><div id="cRes"></div>`;
    compressNote();
  } else if (k === "password") {
    b.innerHTML = `<p class="hint">يُحفظ ملف جديد لا يُفتح إلا بكلمة المرور. الملف المفتوح الآن لا يتغير.</p>
      <label class="field"><span>كلمة المرور</span><input id="pw1" type="password" autocomplete="new-password"></label>
      <label class="field"><span>تأكيدها</span><input id="pw2" type="password" autocomplete="new-password"></label>
      <button class="primary" id="pwSave">${icon("lock")}حفظ محمي…</button>
      <p class="hint" style="margin-top:16px">لإزالة الحماية: افتح الملف المحمي بكلمة مروره، ثم «حفظ باسم» يحفظه بدونها.</p>`;
  } else if (k === "props") {
    b.innerHTML = `<p class="hint">جارٍ التحميل…</p>`;
    run(async () => {
      const i = await post("/api/ws/info");
      b.innerHTML = [["title", "العنوان"], ["author", "المؤلف"], ["subject", "الموضوع"], ["keywords", "كلمات مفتاحية"]].map(([k2, l]) => `<label class="field"><span>${l}</span><input id="m_${k2}" type="text" dir="auto" value="${esc(i[k2])}"></label>`).join("")
        + `<button class="primary" id="mGo">حفظ الخصائص</button><p class="hint" style="margin-top:14px">${pagesWord(i.pages)}، ${kb(i.size)}${i.producer ? "، أُنشئ بـ " + esc(i.producer) : ""}. تُكتب الخصائص في الملف عند الحفظ.</p>`;
    });
  } else if (k === "images") {
    b.innerHTML = `<div class="row"><label class="field"><span>الصيغة</span><select id="iFmt"><option value="png">PNG</option><option value="jpg">JPG</option></select></label>
      <label class="field"><span>الدقة</span><select id="iDpi"><option>150</option><option selected>200</option><option>300</option></select></label></div>${scopeField()}<button class="primary" id="iGo">تصدير…</button>`;
  } else if (k === "split") {
    b.innerHTML = `<label class="opt"><input type="radio" name="sm" value="each" checked> كل صفحة في ملف</label>
      <label class="opt"><input type="radio" name="sm" value="every"> كل <input id="sn" type="number" min="1" value="2" style="width:64px"> صفحات في ملف</label>
      <label class="opt"><input type="radio" name="sm" value="ranges"> حسب النطاقات</label><input id="sr" type="text" class="ltr" placeholder="1-3,4-10" style="width:100%">
      <p class="hint">تختار المجلد بعدها، والملفات تُحفظ في مجلد جديد داخله.</p><button class="primary" id="spGo">${icon("split")}فصل…</button>`;
  } else if (k === "redactWord") {
    b.innerHTML = `<p class="hint">يخفي كل مواضع الكلمة أو الرقم في الملف (حذف حقيقي عند الحفظ). مفيد للأسماء وأرقام الهواتف والمبالغ.</p>
      <label class="field"><span>الكلمة أو الرقم</span><input id="rwText" type="text" dir="auto"></label>${scopeField()}<button class="primary" id="rwGo">${icon("redact")}إخفاء</button>
      <p class="note" style="margin-top:14px">يعتمد على نص الملف: صفحات السكانر أو الحروف المخزّنة خطأ قد لا تُطابق. راجع النتيجة بعينك، أو استخدم «إخفاء نهائي» في وضع التحرير.</p>`;
  } else if (k === "register") {
    b.innerHTML = `<p class="hint">جارٍ التحميل…</p>`;
    run(async () => {
      const r = await post("/api/ws/register_info"); regInfo = r;
      const pos = r.position || "auto";
      b.innerHTML = `<p class="hint" style="margin-top:0">ختم برقم تسلسلي يزيد تلقائياً كل سنة، والتاريخ اليوم. كل ختم ينحفظ في سجل تفتحه بـExcel.</p>
        <div class="field"><span>النوع</span><div class="seg" id="regKind"><button data-v="in" class="on">وارد</button><button data-v="out">صادر</button></div></div>
        <label class="field"><span>اسم الجهة (يظهر في الختم)</span><input id="regOrg" type="text" dir="auto" value="${esc(r.org)}" placeholder="مثلاً: إدارة المشتريات"></label>
        <label class="field"><span>الموضوع (للسجل فقط، اختياري)</span><input id="regSubj" type="text" dir="auto"></label>
        <div class="row"><label class="field"><span>المكان</span><select id="regPos">${[["auto", "تلقائي (أفضى زاوية)"], ["top-left", "أعلى يسار"], ["top-right", "أعلى يمين"], ["bottom-left", "أسفل يسار"], ["bottom-right", "أسفل يمين"]].map(([v, t]) => `<option value="${v}" ${v === pos ? "selected" : ""}>${t}</option>`).join("")}</select></label>
        <label class="field"><span>الصفحة</span><select id="regPage"><option value="first">الأولى</option><option value="cur">الحالية</option></select></label></div>
        <div class="regnext" id="regNext"></div>
        <div class="row"><button class="primary" id="regGo">${icon("inbox")}ختم</button>
        <button id="regLog" ${r.log_exists ? "" : "disabled"}>${icon("excel")}فتح السجل</button></div>`;
      renderRegNext();
    });
  } else if (k === "sensitive") {
    b.innerHTML = `<p class="hint" style="margin-top:0">يدوّر في نص الملف على البيانات الشخصية، وتختار أنت شنو ينخفي. الإخفاء حذف حقيقي من الملف عند الحفظ.</p>
      <div class="field"><span>ابحث عن</span>${[["civil", "الرقم المدني"], ["phone", "أرقام الهواتف"], ["iban", "أرقام الحسابات (IBAN)"], ["email", "البريد الإلكتروني"], ["card", "البطاقات البنكية"]].map(([v, t]) =>
        `<label class="opt"><input type="checkbox" name="sk" value="${v}" checked> ${t}</label>`).join("")}</div>
      ${scopeField()}<button class="primary" id="snFind">${icon("search")}ابحث</button><div id="snOut" aria-live="polite"></div>`;
  } else if (k === "photo") {
    const photos = S.ws.pages.filter(p => p.photo).length;
    b.innerHTML = `<p class="hint" style="margin-top:0">للصفحات المصوّرة بالجوال: يلقى حواف الورقة ويعدّل ميلانها، ويشيل الظلال، فتطلع كأنها من سكانر. التحويل والطباعة يصيرون أوضح.</p>
      <div class="field"><span>الشكل</span><div class="seg" id="phMode"><button data-v="document" class="on">مستند (أبيض وأسود)</button><button data-v="color">بالألوان (أختام وشعارات)</button></div></div>
      <label class="opt"><input type="checkbox" id="phCrop" checked> قص حواف الورقة وتعديل الميلان</label>
      <label class="field"><span>الصفحات</span><select id="phScope">${photos && photos < S.ws.pages.length ? `<option value="photos">الصور فقط (${photos})</option>` : ""}<option value="cur">الصفحة الحالية</option>${S.selected.size > 1 ? `<option value="sel">المحددة (${S.selected.size})</option>` : ""}<option value="all" ${photos === S.ws.pages.length ? "selected" : ""}>كل الصفحات</option></select></label>
      <button class="primary" id="phGo">${icon("photo")}تنظيف</button>
      <p class="hint" style="margin-top:12px">الصفحات الأصلية تتبدل بالمنظفة، وتقدر ترجع بـ Ctrl+Z.</p>`;
  } else if (k === "forms") {
    b.innerHTML = `<p class="hint">جارٍ قراءة الحقول…</p>`;
    run(async () => {
      const r = await post("/api/ws/forms"); formFields = r.fields;
      if (!r.fields.length) { b.innerHTML = `<p class="hint">هذا الملف لا يحتوي حقول نماذج قابلة للتعبئة. لتعبئة نموذج عادي استخدم «تحرير ← نص».</p>`; return; }
      b.innerHTML = `<p class="hint" style="margin-top:0">كل حقل تنتقل له يتحدد مكانه على الصفحة. القيمة تنكتب في الملف أول ما تخلص من الحقل.</p>
        <div id="formList">${r.fields.map((f, i) => {
          const page = S.ws.pages.length > 1 ? ` <small class="hint">ص ${f.n}</small>` : "";
          if (f.type === "CheckBox") return `<div class="field ffld" data-ff="${i}"><span>${esc(f.name || "خيار")}${page}</span>
            <div class="seg ffcheck" role="radiogroup" aria-label="${esc(f.name || "خيار")}">
              <button data-fv="" class="${!f.value ? "on" : ""}">بدون</button>
              <button data-fv="check" class="${f.value === "check" ? "on" : ""}">${icon("check")}علامة صح</button>
              <button data-fv="shade" class="${f.value === "shade" ? "on" : ""}"><i class="shadebox"></i>تظليل</button></div></div>`;
          if (f.choices) return `<label class="field ffld" data-ff="${i}"><span>${esc(f.name || "حقل")}${page}</span><select>${f.choices.map(c => `<option ${c == f.value ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></label>`;
          if (f.type === "Digits") return `<label class="field ffld" data-ff="${i}"><span>${esc(f.name || "رقم")}${page} <small class="hint">${f.parts.length} خانات</small></span>
            <input type="text" class="ltr ffdigits" maxlength="${f.parts.length}" value="${esc(f.value || "")}" style="--n:${f.parts.length}" inputmode="numeric" autocomplete="off"></label>`;
          return `<label class="field ffld" data-ff="${i}"><span>${esc(f.name || "حقل")}${page}</span><input type="text" dir="auto" value="${esc(f.value || "")}" autocomplete="off"></label>`;
        }).join("")}</div>
        <button class="primary" id="fGo">${icon("check")}تم</button>`;
      formSent.clear(); formFields.forEach((_, i) => formSent.set(i, JSON.stringify(formValues(i))));
    });
  } else if (k === "glossary") {
    b.innerHTML = `<p class="hint">جارٍ تحميل القاموس…</p>`;
    run(async () => {
      const g = await api("/api/glossary");
      b.innerHTML = `<p class="hint" style="margin-top:0">اكتب كل اسم أو شركة أو مصطلح في سطر. البرنامج لا يغيّر هذه الكلمات ويصحّح ما يشبهها إليها فوراً (بدون إعادة تشغيل).</p>
        <textarea id="glText" rows="13" dir="auto" style="width:100%">${esc(g.text)}</textarea>
        <button class="primary" id="glSave">${icon("check")}حفظ وتفعيل القاموس (${g.count} كلمة)</button>
        <p class="hint ltr" style="margin-top:10px;font-size:11.5px">${esc(g.path)}</p>`;
    });
  } else if (k === "settings") {
    const s = S.settings, th = s.theme || "paper";
    b.innerHTML = `<div class="block"><h3>المظهر والعرض</h3>
        <div class="seg" id="themeSeg"><button data-th="paper" class="${th === "paper" ? "on" : ""}">فاتح</button><button data-th="warm" class="${th === "warm" ? "on" : ""}">دافئ</button><button data-th="night" class="${th === "night" ? "on" : ""}">ليلي</button></div>
        <label class="opt"><input type="checkbox" id="setDim" ${s.dim ? "checked" : ""}> في المظهر الليلي: اعرض الصفحات داكنة أيضاً</label>
        <label class="opt"><input type="checkbox" id="setSpread" ${s.spread ? "checked" : ""}> عرض صفحتين متقابلتين (وضع الكتاب)</label>
        <label class="opt"><input type="checkbox" id="setHide" ${s.autohide !== false ? "checked" : ""}> أخفِ الأدوات أثناء القراءة (تظهر بتحريك الماوس)</label>
        <label class="opt"><input type="checkbox" id="setAutoCopy" ${s.autoCopy !== false ? "checked" : ""}> انسخ النص فور تحديده (بدون Ctrl+C)</label></div>
      <div class="block"><h3>الكتابة والقاموس</h3>
        <div class="row"><label class="field"><span>الخط الافتراضي للنص</span><select id="setFont">${fontOptions(s.font || S.style.font)}</select></label>
        <label class="field" style="max-width:90px"><span>الحجم</span><input id="setSize" type="number" min="6" max="72" value="${s.size || 16}"></label></div>
        <button data-p="glossary">${icon("list")}إدارة القاموس الخاص (أسماء ومصطلحات)</button></div>
      <div class="block"><h3>ملفات PDF في ويندوز</h3>
        <p class="hint" style="margin-top:0">اجعل MHMD يفتح ملفات PDF عند الضغط عليها. ويندوز يطلب منك تأكيد الاختيار بضغطة واحدة.</p>
        <button id="defApp" ${S.app.desktop ? "" : "disabled title='متاح في نسخة البرنامج (MHMD.exe)'"}>${icon("pin")}اجعله البرنامج الافتراضي لملفات PDF</button></div>
      <div class="block"><h3>قراءة السكانر</h3>
        <p class="hint" style="margin-top:0">${S.app.tesseract ? "برنامج القراءة (Tesseract) مثبت ويعمل." : "برنامج القراءة (Tesseract) غير مثبت: صفحات السكانر لن تُقرأ."}</p>
        ${S.app.waraqa ? `<label class="opt"><input type="checkbox" id="setWaraqa" ${s.waraqaOn !== false ? "checked" : ""}> ورقة: قارئ ثاني للكلمات</label>
        <p class="hint" style="margin:4px 0 0">يصحح كلمات السكانر بالخطوط الصعبة. الأرقام ما ياخذها منه، وإذا اختلف معها السطر يتعلّم للمراجعة. كله على جهازك.</p>` : ""}
        ${S.app.tesseract ? "" : `<button id="install">تثبيت الآن</button>`}</div>
      <div class="block"><h3>الخصوصية</h3>
        <p class="hint" style="margin-top:0">كل شي على جهازك. البرنامج ما يرسل ملفاتك ولا نصوصها ولا أي بيانات لأي جهة.</p></div>
      <div class="block"><h3>مراقبة مجلد (تحويل تلقائي)</h3>
        <p class="hint" style="margin-top:0">أي ملف PDF جديد ينحفظ في المجلد يتحول تلقائياً إلى Word و Excel وأنت فاتح البرنامج. الناتج بجانب الملف.</p>
        ${s.watchDir ? `<p class="hint ltr" style="font-size:12px">${esc(s.watchDir)}</p>` : ""}
        <div class="row"><button id="watchPick">${icon("folder")}${s.watchDir ? "تغيير المجلد…" : "اختيار مجلد…"}</button>
        ${s.watchDir ? `<label class="opt" style="margin:0"><input type="checkbox" id="setWatch" ${s.watchOn ? "checked" : ""}> مفعّل</label>` : ""}</div></div>
      <div class="block"><h3>الواجهة</h3>
        <div class="seg" id="uiPick">
          <button data-ui="studio" class="${document.body.dataset.ui === "studio" ? "on" : ""}" title="شريط أدوات ظاهر مثل Word">المكتب</button>
          <button data-ui="modern" class="${document.body.dataset.ui !== "studio" ? "on" : ""}" title="هادئة، الأدوات في القوائم">الهادئة</button></div>
        <p class="hint" style="margin:6px 0 0">نفس البرنامج ونفس الملفات؛ يتغير الشكل وأماكن الأدوات فقط.</p></div>
      <div class="block"><h3>عن البرنامج</h3><p class="hint" style="margin:0">MHMD ${esc(window.VERSION)}. برنامج حر برخصة AGPL-3.0، والكود منشور في صفحته على GitHub. التراخيص في ملفات LICENSE و THIRD_PARTY_NOTICES مع البرنامج.</p></div>`;
  }
}

$("sheetBody").addEventListener("click", e => run(async () => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.p === "@print") { closeSheet(); return openPrint(); }
  if (b.dataset.p === "@idcard") { closeSheet(); return openIdCard(); }
  if (b.dataset.p === "@compare") { closeSheet(); return openCompare(); }
  if (b.dataset.p === "@reviewfile") { closeSheet(); return openReviewDialog(); }
  if (b.dataset.p) return openSheet(b.dataset.p);
  if (b.dataset.th) { await saveSetting({ theme: b.dataset.th }); return renderSheet(); }
  const id = b.id;
  if (id === "convGo") {
    b.disabled = true;
    try {
      if ($("convPhoto") && $("convPhoto").checked) {
        const sc = scope();
        const photos = S.ws.pages.filter(p => p.photo && (!sc || sc.includes(p.uid))).map(p => p.uid);
        if (photos.length) { toast("أنظّف صور الجوال قبل القراءة…"); setWs(await post("/api/ws/clean_photo", { uids: photos, mode: "document", crop: true })); }
      }
    } catch (err) { b.disabled = false; throw err; }
    await post("/api/ws/convert", { uids: scope(), ocr: $("convOcr").checked });
    b.disabled = false; await refresh(); renderJobs(true);
    toast("بدأ التحويل — تقدر تكمل شغلك وسيظهر الناتج هنا");
  }
  if (id === "install") { b.disabled = true; b.textContent = "جارٍ التثبيت…"; const r = await post("/api/install-tesseract"); b.disabled = false; b.textContent = r.ok ? "تم التثبيت" : "لم يكتمل — أعد المحاولة"; refresh(); }
  if (id === "defApp") { const r = await post("/api/default-app"); toast(r.ok ? "اختر MHMD في نافذة ويندوز التي فُتحت لملفات .pdf" : r.error, !r.ok); }
  if (id === "batchGo") {
    const r = await post("/api/pick_folder", { recursive: $("batchSub").checked, ocr: !!($("convOcr") && $("convOcr").checked) });
    if (r.cancelled) return;
    await refresh(); renderJobs(true);
    toast(`بدأ تحويل ${plural(r.count, "ملف واحد", "ملفين", "ملفات", "ملفاً")} — الناتج بجانب كل ملف`);
  }
  if (id === "watchPick") { const r = await post("/api/pick_watch"); if (!r.cancelled) { S.settings = r; renderSheet(); toast("المجلد تحت المراقبة: الملفات الجديدة تتحول تلقائياً"); } }
  if (id === "regGo") {
    const kind = $("regKind").querySelector(".on").dataset.v, org = $("regOrg").value.trim();
    const uid = $("regPage").value === "cur" ? S.current : undefined;
    b.disabled = true;
    let r;
    try { r = await post("/api/ws/register_stamp", { kind, org, subject: $("regSubj").value.trim(), position: $("regPos").value, uid, font: S.style.font }); }
    finally { b.disabled = false; }
    setWs(r); toast(`خُتم ${r.result.kind} رقم ${r.result.number} وانضاف للسجل`);
    regInfo = await post("/api/ws/register_info"); renderRegNext(); $("regLog").disabled = false; $("regSubj").value = "";
  }
  if (id === "regLog") await post("/api/ws/register_log");
  if (b.closest("#regKind")) { $("regKind").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); renderRegNext(); }
  if (b.closest("#phMode")) $("phMode").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
  if (b.closest("#cLevel")) {
    $("cLevel").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
    saveSetting({ compress: b.dataset.v });        // في إعدادات البرنامج (المتصفح ينسى لما يتغير المنفذ)
    compressNote();
  }
  if (id === "phGo") {
    const sc = $("phScope").value;
    const uids = sc === "photos" ? S.ws.pages.filter(p => p.photo).map(p => p.uid) : sc === "cur" ? [S.current] : sc === "sel" ? selUids() : null;
    b.disabled = true; b.textContent = "جارٍ التنظيف…";
    let r;
    try { r = await post("/api/ws/clean_photo", { uids, mode: $("phMode").querySelector(".on").dataset.v, crop: $("phCrop").checked }); }
    finally { b.disabled = false; }
    setWs(r); closeSheet();
    toast(`تنظّفت ${pagesWord(r.result.count)}${r.result.cropped ? ` (انقصّت حواف ${r.result.cropped})` : ""}`);
  }
  if (id === "snFind") return sensitiveFind();
  if (id === "snAll" || id === "snNone") { document.querySelectorAll("#snOut input[data-sid]").forEach(x => x.checked = id === "snAll"); return sensitiveMarks(); }
  if (id === "snGo") return sensitiveRedact();
  if (id === "wmGo") { const r = await post("/api/ws/stamp", { uids: scope(), op: { kind: "watermark", text: $("wmText").value, size: +$("wmSize").value, opacity: +$("wmOp").value / 100, color: $("wmColor").value, font: $("wmFont").value, layer: $("wmLayer").value } }); setWs(r); toast(`أُضيفت العلامة على ${pagesWord(r.result.count)}`); }
  if (id === "nGo") { const r = await post("/api/ws/stamp", { uids: scope(), op: { kind: "numbers", format: $("nFmt").value, position: $("nPos").value, start: +$("nStart").value, size: +$("nSize").value, font: $("nFont").value } }); setWs(r); toast(`رُقّمت ${pagesWord(r.result.count)}`); }
  if (id === "hGo") { if (!$("hText").value.trim()) return toast("اكتب النص", true); const r = await post("/api/ws/stamp", { uids: scope(), op: { kind: $("hKind").value, text: $("hText").value, align: $("hAlign").value, size: +$("hSize").value, font: $("hFont").value } }); setWs(r); toast("تم"); }
  if (id === "cGo") { const lvl = (document.querySelector("#cLevel button.on") || {}).dataset?.v || "medium"; const r = await post("/api/ws/save", { compress: lvl }); if (r.cancelled) return; setWs(r); $("cRes").innerHTML = `<p class="good">حُفظ: ${kb(r.before)} ← ${kb(r.after)}${r.after < r.before ? ` (أصغر ${Math.round(100 - 100 * r.after / r.before)}%)` : " — الملف مضغوط أصلاً"}</p><p class="hint ltr">${esc(r.saved)}</p>`; }
  if (id === "pwSave") { const a = $("pw1").value; if (a.length < 4) return toast("كلمة المرور قصيرة (4 أحرف على الأقل)", true); if (a !== $("pw2").value) return toast("كلمتا المرور غير متطابقتين", true); const r = await post("/api/ws/save", { password: a }); if (!r.cancelled) { setWs(r); toast("حُفظ ملف محمي: " + r.saved); } }
  if (id === "mGo") { setWs(await post("/api/ws/meta", { title: $("m_title").value, author: $("m_author").value, subject: $("m_subject").value, keywords: $("m_keywords").value })); toast("ستُكتب الخصائص عند الحفظ"); }
  if (id === "iGo") { const r = await post("/api/ws/images", { uids: scope(), fmt: $("iFmt").value, dpi: +$("iDpi").value }); if (!r.cancelled) toast(`صُدّرت ${pagesWord(r.count)} إلى: ${r.folder}`); }
  if (id === "spGo") { const mode = document.querySelector("input[name=sm]:checked").value; const r = await post("/api/ws/split", { mode, size: +$("sn").value || 1, ranges: $("sr").value }); if (!r.cancelled) toast(`فُصل إلى ${plural(r.count, "ملف واحد", "ملفين", "ملفات", "ملفاً")} في: ${r.folder}`); }
  if (id === "rwGo") { const q = $("rwText").value.trim(); if (q.length < 2) return toast("اكتب الكلمة", true); if (!await ask("إخفاء نهائي", `كل مواضع «${q}» تُحذف من الملف عند الحفظ.`, "إخفاء")) return; toast("يدوّر عليها… (صفحات السكانر تنقرا من الصورة)"); const r = await post("/api/ws/redact_text", { q, uids: scope() }); setWs(r); const sc = r.result.scan_pages ? ` — منها ${pagesWord(r.result.scan_pages)} سكانر انقرت من الصورة، راجعها` : ""; toast(r.result.count ? `أُخفي ${r.result.count} موضعاً في ${pagesWord(r.result.pages)}${sc}` : "ما لقيت الكلمة في الملف" + sc, !r.result.count); }
  if (id === "fGo") { await flushForm(); formFocus(null); closeSheet(); toast("عُبّئ النموذج — احفظ الملف أو اطبعه"); return; }
  if (id === "glSave") { const r = await post("/api/glossary", { text: $("glText").value }); b.innerHTML = `${icon("check")}حفظ وتفعيل القاموس (${r.count} كلمة)`; toast(`حُفظ القاموس الخاص (${r.count} كلمة مفعّلة فوراً)`); }
  if (b.dataset.review) return openReviewJob(b.dataset.review);
  if (b.dataset.open) await post("/api/open", { id: b.dataset.id, what: b.dataset.open });
  if (b.dataset.cancel) { await post("/api/cancel", { id: b.dataset.cancel }); refresh(); }
}));
$("sheetBody").addEventListener("change", e => {
  const t = e.target;
  if (t.id === "setDim") saveSetting({ dim: t.checked });
  if (t.id === "setWatch") saveSetting({ watchOn: t.checked });
  if (t.name === "sk" || t.dataset.sid) sensitiveMarks();
  if (t.id === "setSpread") { saveSetting({ spread: t.checked }).then(() => layoutPages(false)); }
  if (t.id === "setWaraqa") saveSetting({ waraqaOn: t.checked }).then(() => { TL.cache.clear(); document.querySelectorAll(".tlayer").forEach(x => x.remove()); ensureTextLayers(); });
  if (t.id === "setAutoCopy") saveSetting({ autoCopy: t.checked });
  if (t.id === "setHide") { saveSetting({ autohide: t.checked }); chromeOn(); }
  if (t.id === "setFont") { saveSetting({ font: t.value }); S.style.font = t.value; }
  if (t.id === "setSize") { const v = +t.value; if (v >= 6 && v <= 72) { saveSetting({ size: v }); S.style.size = v; } }
});

/* ================================================================ التحويلات */
function jobHtml(j) {
  const s = j.summary; let body = "";
  if (j.status === "queued") body = `<div class="hint">في الانتظار</div>`;
  else if (j.status === "running") {
    const pct = j.total ? Math.round(100 * j.done / j.total) : 3;
    body = `<div class="hint">${esc(j.message || "")}${j.total ? ` — ${j.done} من ${j.total}` : ""}</div><div class="progress"><i style="width:${pct}%"></i></div>
            <div class="acts"><button class="quiet" data-cancel="${j.id}">إلغاء</button></div>`;
  } else if (j.status === "done" && s) {
    const facts = [pagesWord(s.pages), s.digital_pages && s.ocr_pages ? `${s.digital_pages} نص مباشر، ${s.ocr_pages} سكانر` : s.ocr_pages ? "سكانر" : "نص مباشر"];
    if (s.tables) facts.push(plural(s.tables, "جدول واحد", "جدولان", "جداول", "جدولاً"));
    body = `<div class="facts">${facts.map(f => `<span class="fact">${esc(f)}</span>`).join("")}${s.review_items ? `<span class="fact warn" title="مظللة بالأصفر في Word">${s.review_items} للمراجعة</span>` : ""}${s.total_mismatches ? `<span class="fact warn" title="المجموع المكتوب لا يساوي مجموع الأرقام فوقه">${s.total_mismatches} مجموع غير مطابق</span>` : ""}</div>
      ${(s.warnings || []).length ? `<ul class="jwarn${s.low_resolution ? " strong" : ""}">${s.warnings.slice(0, 4).map(w => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}
      <div class="acts"><button class="main" data-open="docx" data-id="${j.id}" title="مطابق للأصل: كل سطر في مكانه">${icon("word")}Word</button>${s.flow_docx ? `<button data-open="flow_docx" data-id="${j.id}" title="نفس النص بفقرات عادية — أسهل للكتابة والإضافة">${icon("word")}Word للتحرير</button>` : ""}${s.xlsx ? `<button data-open="xlsx" data-id="${j.id}">${icon("excel")}Excel</button>` : ""}${s.review_model ? `<button data-review="${j.id}">مراجعة</button>` : ""}<button data-open="out_dir" data-id="${j.id}">${icon("folder")}المجلد</button></div>`;
  } else if (j.status === "empty") {
    body = `<div class="err">ما طلع أي نص من الملف، فما انكتب Word ولا Excel ينفع.</div>
      <ul class="jwarn strong">${(s && s.warnings || []).slice(0, 3).map(w => `<li>${esc(w)}</li>`).join("")}</ul>
      <div class="acts"><button data-open="out_dir" data-id="${j.id}">${icon("folder")}المجلد</button></div>`;
  } else if (j.status === "failed") body = `<div class="err">${esc(j.error || "فشل التحويل")}</div>`;
  else if (j.status === "cancelled") body = `<div class="hint">أُلغي</div>`;
  return `<div class="job"><div class="name" title="${esc(j.name)}">${esc(j.name)}</div>${body}</div>`;
}
function renderJobs(force) {
  const box = $("jobs"); if (!box) return;
  const html = S.app.jobs.length ? S.app.jobs.slice().reverse().map(jobHtml).join("") : (S.sheet === "jobs" ? `<p class="hint">لا توجد تحويلات بعد.</p>` : "");
  if (force || box.dataset.html !== html) { box.innerHTML = html; box.dataset.html = html; }
  const note = $("tessNote"); if (note) note.hidden = S.app.tesseract !== false;
}


/* ================================================================ تعبئة النماذج */
/* القيم المكتوبة لحقل (أو لمجموعة خانات: كل حرف في خانته من اليسار لليمين) */
function formValues(i) {
  const f = formFields[i], row = document.querySelector(`#formList [data-ff="${i}"]`); if (!f || !row) return [];
  if (f.type === "CheckBox") { const on = row.querySelector(".ffcheck .on"); return [{ uid: f.uid, xref: f.xref, value: on ? on.dataset.fv : "" }]; }
  const el = row.querySelector("input,select"); const v = el ? el.value : "";
  if (f.type === "Digits") { const chars = [...v.replace(/\s+/g, "")]; return f.parts.map((p, k) => ({ uid: f.uid, xref: p.xref, value: chars[k] || "" })); }
  return [{ uid: f.uid, xref: f.xref, value: v }];
}
const formSent = new Map();
let formQueue = Promise.resolve();
function applyField(i) {
  const values = formValues(i), key = JSON.stringify(values);
  if (!values.length || formSent.get(i) === key) return formQueue;
  formSent.set(i, key);
  formQueue = formQueue.then(() => run(async () => { setWs(await post("/api/ws/fill_forms", { values })); formFocus(i, false); }));
  return formQueue;
}
function flushForm() {
  const values = [];
  formFields.forEach((_, i) => {
    const v = formValues(i), key = JSON.stringify(v);
    if (v.length && formSent.get(i) !== key) { formSent.set(i, key); values.push(...v); }
  });
  if (values.length) formQueue = formQueue.then(() => run(async () => setWs(await post("/api/ws/fill_forms", { values }))));
  return formQueue;
}

/* مكان الحقل على الصفحة: إطار ملوّن ينتقل معه */
function formFocus(i, scroll = true) {
  document.querySelectorAll(".formfocus").forEach(x => x.remove());
  document.querySelectorAll("#formList .ffld.cur").forEach(x => x.classList.remove("cur"));
  const f = formFields[i]; if (!f) return;
  const row = document.querySelector(`#formList [data-ff="${i}"]`); if (row) row.classList.add("cur");
  const rects = f.parts ? f.parts.map(p => p.rect) : [f.rect];
  const r = [Math.min(...rects.map(x => x[0])), Math.min(...rects.map(x => x[1])), Math.max(...rects.map(x => x[2])), Math.max(...rects.map(x => x[3]))];
  if (scroll) {
    if (S.mode === "pages") { S.mode = "read"; render(); }
    const el = pageEl(f.uid);
    if (el) {
      const desk = $("desk"), top = el.offsetTop + el.clientHeight * r[1] - desk.clientHeight / 3;
      const y = el.offsetTop + el.clientHeight * r[1];
      if (S.current !== f.uid || y < desk.scrollTop + 60 || y > desk.scrollTop + desk.clientHeight - 80) desk.scrollTo({ top, behavior: "smooth" });
      S.current = f.uid;
    }
  }
  const el = pageEl(f.uid); if (!el) return;
  const box = document.createElement("div");
  box.className = "formfocus";
  Object.assign(box.style, { left: r[0] * 100 + "%", top: r[1] * 100 + "%", width: (r[2] - r[0]) * 100 + "%", height: (r[3] - r[1]) * 100 + "%" });
  el.appendChild(box);
}
$("sheetBody").addEventListener("focusin", e => {
  const row = e.target.closest("#formList .ffld"); if (row) formFocus(+row.dataset.ff);
});
$("sheetBody").addEventListener("focusout", e => {
  const row = e.target.closest("#formList .ffld"); if (row && !row.contains(e.relatedTarget)) applyField(+row.dataset.ff);
});
$("sheetBody").addEventListener("click", e => {
  const b = e.target.closest("#formList .ffcheck button"); if (!b) return;
  const row = b.closest(".ffld");
  row.querySelectorAll(".ffcheck button").forEach(x => x.classList.toggle("on", x === b));
  formFocus(+row.dataset.ff); applyField(+row.dataset.ff);
});
$("sheetBody").addEventListener("keydown", e => {
  if (e.key !== "Enter" || !e.target.closest("#formList input")) return;
  e.preventDefault();
  const rows = [...document.querySelectorAll("#formList .ffld")], i = rows.indexOf(e.target.closest(".ffld"));
  const next = rows[i + 1]; if (next) (next.querySelector("input,select,button.on,button") || next).focus(); else $("fGo").focus();
});
$("sheetBody").addEventListener("input", e => {
  const d = e.target.closest(".ffdigits"); if (d) d.value = d.value.replace(/\s+/g, "");
});


const COMPRESS_NOTES = {
  light: "بدون لمس الصور: ينظّف الملف ويضغطه بلا أي فقدان. ينفع للملفات المكتوبة، وفرقه بسيط في السكانر.",
  medium: "الصور بدقة 150: واضحة على الشاشة وبالطباعة. يناسب أغلب الملفات.",
  strong: "الصور بدقة 110 وجودة أقل: للإرسال بالبريد. يُقرأ بوضوح على الشاشة، وتحويله لـ Word ممكن بس الأفضل من الأصل.",
  max: "أصغر حجم (الصور بدقة 96): للإرسال والقراءة على الشاشة فقط. لا تحوّل هالنسخة لـ Word أو Excel، الأرقام ممكن تنقرى غلط، والطباعة تطلع أضعف.",
};
function compressNote() { const on = document.querySelector("#cLevel button.on"); if (on && $("cNote")) $("cNote").textContent = COMPRESS_NOTES[on.dataset.v]; }

/* اختيار الواجهة: تُحفظ ويُعاد تحميل البرنامج بها (الملفات المفتوحة تبقى مفتوحة) */
$("sheetBody").addEventListener("click", e => {
  const b = e.target.closest("#uiPick button"); if (!b) return;
  const ui = b.dataset.ui;
  if ((ui === "studio") === (document.body.dataset.ui === "studio")) return;
  run(async () => {
    if (typeof saveTab === "function") saveTab();
    await post("/api/settings", { ui });
    location.href = ({ modern: "/new", studio: "/studio" })[ui] + "?t=" + window.TOKEN;
  });
});


/* ================================================================ 2.6: ختم وارد / صادر */
let regInfo = null;
function renderRegNext() {
  const box = $("regNext"); if (!box || !regInfo) return;
  const kind = ($("regKind").querySelector(".on") || {}).dataset.v || "in";
  box.innerHTML = `<span class="hint">الرقم التالي</span><b dir="ltr">${regInfo.year}/${regInfo.next[kind]}</b><span class="hint" dir="ltr">${new Date().toLocaleDateString("en-GB")}</span>`;
}

/* ================================================================ 2.6: البيانات الحساسة */
let snData = null;
function clearSensitiveMarks() { document.querySelectorAll(".snmark").forEach(x => x.remove()); }
function sensitiveMarks() {
  clearSensitiveMarks(); if (!snData) return;
  const on = new Set([...document.querySelectorAll("#snOut input[data-sid]:checked")].map(x => x.dataset.sid));
  for (const it of snData.items) {
    const el = pageEl(it.uid); if (!el) continue;
    const m = document.createElement("div");
    m.className = "snmark" + (on.has(it.id) ? " on" : "");
    const [x0, y0, x1, y1] = it.rect;
    Object.assign(m.style, { left: x0 * 100 + "%", top: y0 * 100 + "%", width: (x1 - x0) * 100 + "%", height: (y1 - y0) * 100 + "%" });
    el.appendChild(m);
  }
  const go = $("snGo");
  if (go) { go.disabled = !on.size; go.innerHTML = `${icon("redact")}إخفاء المحدد (${on.size})`; }
}
async function sensitiveFind() {
  const kinds = [...document.querySelectorAll('input[name="sk"]:checked')].map(x => x.value);
  if (!kinds.length) return toast("اختر نوعاً واحداً على الأقل", true);
  $("snOut").innerHTML = `<p class="hint">يدوّر… (صفحات السكانر تنقرا من الصورة وتاخذ وقت)</p>`;
  snData = await post("/api/ws/sensitive_find", { kinds, uids: scope() }); snData.kinds = kinds;
  const out = $("snOut"), items = snData.items;
  const note = snData.scan_pages ? `<p class="note">${pagesWord(snData.scan_pages)} سكانر انقرت من الصورة. القراءة ممكن تفوّت رقم مو واضح، فراجع الصفحات، واللي فات أخفيه بـ «إخفاء نهائي لمنطقة».</p>` : "";
  if (!items.length) { out.innerHTML = `<p class="good">ما لقيت بيانات من الأنواع المختارة في نص الملف.</p>${note}`; clearSensitiveMarks(); return; }
  out.innerHTML = `<div class="tr-bar"><span class="hint">لقيت ${items.length}</span><span class="spring"></span><button class="quiet" id="snAll">الكل</button><button class="quiet" id="snNone">لا شي</button></div>
    <div class="snlist">${items.map(it => `<label class="opt sn"><input type="checkbox" data-sid="${it.id}" checked>
      <span><b>${esc(it.label)}</b> <bdi class="ltr">${esc(it.text)}</bdi> <small class="hint">ص ${it.n}</small></span>
      <button class="ico snjump" data-jump="${it.uid}" title="روح للصفحة">${icon("next")}</button></label>`).join("")}</div>
    ${note}<button class="primary" id="snGo">${icon("redact")}إخفاء المحدد</button>`;
  sensitiveMarks();
}
async function sensitiveRedact() {
  const ids = [...document.querySelectorAll("#snOut input[data-sid]:checked")].map(x => x.dataset.sid);
  if (!ids.length) return;
  if (!await ask("إخفاء نهائي", `${ids.length} موضع بينحذف من الملف عند الحفظ (مو مجرد تغطية). تقدر تتراجع قبل الحفظ بـ Ctrl+Z.`, "إخفاء")) return;
  const r = await post("/api/ws/sensitive_redact", { kinds: snData.kinds, uids: scope(), ids });
  setWs(r); clearSensitiveMarks(); snData = null; $("snOut").innerHTML = "";
  toast(`أُخفي ${plural(r.result.count, "موضع واحد", "موضعان", "مواضع", "موضعاً")} في ${pagesWord(r.result.pages)} — احفظ الملف`);
}
$("sheetBody").addEventListener("click", e => {
  const j = e.target.closest("[data-jump]"); if (!j) return;
  e.preventDefault(); const el = pageEl(j.dataset.jump); if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
});
