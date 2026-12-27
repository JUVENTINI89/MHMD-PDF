<div dir="rtl">

# MHMD PDF

قارئ ومحرر PDF عربي لويندوز، ويحوّل الملفات (حتى الممسوحة بالسكانر) إلى Word و Excel. مجاني ومفتوح المصدر، وكل الشغل على جهازك.

## شنو يسوي

- يفتح ملفاتك بتبويبات في نافذة وحدة، مع بحث ونسخ حتى من صفحات السكانر.
- يعدّل: نص، توقيع، تظليل، إخفاء بيانات، ترتيب الصفحات ودمجها وفصلها، ضغط، وحماية بكلمة مرور.
- يحوّل إلى Word و Excel مع الجداول والاتجاه من اليمين.
- يطلّع صفحة أو تبويب برا البرنامج كملف مستقل.

## التثبيت

نزّل ملف `MHMD-Setup` من صفحة **Releases** وشغّله. يحتاج ويندوز 10 أو 11 (64 بت)، وما يحتاج صلاحيات مدير.

البرنامج غير موقّع رقمياً، فممكن يطلع تحذير «Windows protected your PC». إذا نزّلته من هالصفحة نفسها: More info ثم Run anyway.

## حدوده

- قراءة السكانر مو مضمونة 100%. **راجع الأرقام والمبالغ والأسماء** قبل ما تعتمد عليها.
- الأسطر اللي تخلط عربي وإنجليزي، والوحدات والكسور داخل خلايا الجداول، أكثر مكان تصير فيه أخطاء.
- الخط اليدوي ما ينقرا.
- شكل ملف Word يقرب من الأصل، ومو نسخة طبق الأصل دايماً.

## الخصوصية

ملفاتك ونصوصها ما تطلع من جهازك. ما فيه حسابات ولا إعلانات ولا تتبّع. التفاصيل في [سياسة الخصوصية](PRIVACY.md).

## بلاغ عن مشكلة

افتح Issue واكتب رقم النسخة وشنو صار. **لا ترفق ملفات فيها بيانات خاصة أو سرية**، لأن البلاغات عامة.

</div>

---

## English

MHMD PDF is a free, open-source Arabic PDF reader and editor for Windows. It also converts PDFs, including scans, to Word and Excel. Everything runs locally.

**Install:** download `MHMD-Setup` from Releases (Windows 10/11, 64-bit). The installer is not code-signed, so SmartScreen may warn you.

**Limits:** OCR makes mistakes. Always check numbers, amounts and names against the original. The interface is in Arabic only.

**Run from source** (Python 3.12 or 3.13, Tesseract 5 installed):

```
pip install -r requirements.txt onnxruntime pywebview
python desktop.py
```

**Build:** the workflow in `.github/workflows/build.yml` builds and self-tests the program on Windows. Pushing a tag such as `v2.9.0` also creates a draft release.

Copyright (C) 2026 MHMD. **License:** [AGPL-3.0](LICENSE). Bundled components are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
