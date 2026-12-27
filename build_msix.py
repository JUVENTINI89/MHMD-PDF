# -*- coding: utf-8 -*-
"""MHMD — يبني حزمة متجر مايكروسوفت (MSIX) من dist\\MHMD.

    python build_msix.py          ← installer\\MHMD-<الإصدار>.msix (للرفع على Partner Center)

القيم الخاصة بحساب المتجر تُقرأ من msix_config.txt (انسخ msix_config.example.txt).
الحزمة غير موقّعة عن قصد: المتجر يوقّعها بنفسه بعد المراجعة.
أدوات البناء (makeappx و makepri) تُنزَّل تلقائياً من NuGet أول مرة (حزمة Microsoft الرسمية).
"""

import io
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
NUGET = "https://www.nuget.org/api/v2/package/Microsoft.Windows.SDK.BuildTools"
FIELDS = ("IdentityName", "Publisher", "PublisherDisplayName", "DisplayName")


def say(text):
    print(text, flush=True)


def read_config():
    path = HERE / "msix_config.txt"
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip()
    missing = [k for k in FIELDS if not values.get(k) or values[k].startswith("<")]
    if missing:
        sys.exit("msix_config.txt ناقص: " + ", ".join(missing) +
                 "\nانسخ القيم من Partner Center ← تطبيقك ← Product identity، ثم أعد التشغيل.")
    if not values["Publisher"].startswith("CN="):
        sys.exit("قيمة Publisher لازم تبدأ بـ CN= كما تظهر في Partner Center (Package/Identity/Publisher).")
    return values


def version():
    m = re.search(r'VERSION = "(\d+)\.(\d+)\.(\d+)"', (HERE / "engine.py").read_text(encoding="utf-8"))
    if not m:
        sys.exit("تعذر قراءة رقم الإصدار من engine.py")
    return ".".join(m.groups()) + ".0"          # المتجر يشترط أن يكون الجزء الرابع صفراً


def sdk_tools():
    """makeappx.exe و makepri.exe من حزمة Microsoft.Windows.SDK.BuildTools (بلا تثبيت ولا صلاحيات مدير)."""
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "MHMD" / "sdk"
    found = sorted(base.glob("bin/*/x64/makeappx.exe"))
    if not found:
        say("تنزيل أدوات الحزم من مايكروسوفت (مرة واحدة، قرابة 100 ميجا)…")
        with urllib.request.urlopen(NUGET, timeout=600) as r:
            data = r.read()
        base.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in z.namelist():
                if name.startswith("bin/") and "/x64/" in name:
                    z.extract(name, base)
        found = sorted(base.glob("bin/*/x64/makeappx.exe"))
    if not found:
        sys.exit("لم أجد makeappx.exe داخل أدوات مايكروسوفت.")
    makeappx = found[-1]
    makepri = makeappx.with_name("makepri.exe")
    return makeappx, makepri if makepri.exists() else None


def main():
    app = HERE / "dist" / "MHMD"
    if not (app / "MHMD.exe").exists():
        sys.exit("ابنِ البرنامج أولاً: build_exe.bat")
    cfg = read_config()
    ver = version()
    makeappx, makepri = sdk_tools()

    stage = HERE / "build" / "msix"
    shutil.rmtree(stage, ignore_errors=True)
    say("[1/3] تجهيز ملفات الحزمة…")
    shutil.copytree(app, stage)
    shutil.copytree(HERE / "msix" / "Assets", stage / "Assets")
    manifest = (HERE / "msix" / "AppxManifest.template.xml").read_text(encoding="utf-8")
    for k, v in {**cfg, "Version": ver}.items():
        manifest = manifest.replace("{{" + k + "}}", v.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;"))
    if "{{" in manifest:
        sys.exit("قيمة ناقصة في القالب: " + re.search(r"\{\{\w+\}\}", manifest).group(0))
    (stage / "AppxManifest.xml").write_text(manifest, encoding="utf-8")

    if makepri:                                  # أيقونات واضحة بكل الأحجام في شريط المهام وقائمة ابدأ
        say("[2/3] فهرسة الأيقونات…")
        cfgfile = HERE / "build" / "priconfig.xml"
        subprocess.run([str(makepri), "createconfig", "/cf", str(cfgfile), "/dq", "en-US", "/o"],
                       check=False, capture_output=True)
        r = subprocess.run([str(makepri), "new", "/pr", str(stage), "/cf", str(cfgfile),
                            "/of", str(stage / "resources.pri"), "/mn", str(stage / "AppxManifest.xml"), "/o"],
                           capture_output=True, text=True)
        if r.returncode:
            say("   (تخطّي فهرسة الأيقونات: " + (r.stdout + r.stderr).strip().splitlines()[-1][:200] + ")")
            (stage / "resources.pri").unlink(missing_ok=True)

    if "--test" in sys.argv:
        # تجربة على جهازك قبل الرفع: يثبّت الحزمة من المجلد مباشرة (يحتاج «وضع المطوّر» في إعدادات ويندوز)
        say("تثبيت تجريبي على هذا الجهاز…")
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"Add-AppxPackage -Register '{stage / 'AppxManifest.xml'}' -ForceUpdateFromAnyVersion"],
                           capture_output=True, text=True)
        if r.returncode:
            say((r.stdout + r.stderr)[-1500:])
            sys.exit("فشل التثبيت التجريبي. فعّل «وضع المطوّر»: الإعدادات ← الخصوصية والأمان ← للمطورين.")
        say("تم: افتح MHMD من قائمة ابدأ وجرّبه، وجرّب فتح ملف PDF. للإزالة: الإعدادات ← التطبيقات.")
        return 0

    out = HERE / "installer" / f"MHMD-{ver}.msix"
    out.parent.mkdir(exist_ok=True)
    say("[3/3] بناء الحزمة…")
    r = subprocess.run([str(makeappx), "pack", "/d", str(stage), "/p", str(out), "/o"], capture_output=True, text=True)
    if r.returncode:
        say(r.stdout[-3000:] + r.stderr[-2000:])
        sys.exit("فشل بناء الحزمة.")
    say(f"\nتم: {out}  ({out.stat().st_size // 1048576} MB)")
    say("ارفعه في Partner Center ← تطبيقك ← Submission ← Packages.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
