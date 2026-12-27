# -*- coding: utf-8 -*-
"""MHMD — ربط ملفات PDF بالبرنامج في ويندوز (للمستخدم الحالي فقط، بلا صلاحيات مدير).

يسجّل MHMD كبرنامج يفتح ملفات PDF (يظهر في «فتح باستخدام» وفي «التطبيقات الافتراضية»)،
ثم يفتح صفحة الإعدادات ليختاره المستخدم افتراضياً: ويندوز 10 و11 لا يسمحان لأي برنامج
بتغيير البرنامج الافتراضي بنفسه، والاختيار يكون بضغطة واحدة من المستخدم.
"""

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROGID = "MHMD.PDF"
APP_KEY = r"Software\MHMD"


def launch_command():
    """الأمر الذي يفتح به ويندوز ملف PDF: البرنامج المجمّع (exe) أو pythonw مع desktop.py."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" "%1"', sys.executable
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    if w.exists():
        exe = w
    return f'"{exe}" "{HERE / "desktop.py"}" "%1"', str(HERE / "MHMD.ico")


def packaged():
    """هل البرنامج مثبّت من متجر مايكروسوفت (حزمة MSIX)؟"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        n = ctypes.c_uint32(0)
        # 15700 = APPMODEL_ERROR_NO_PACKAGE (برنامج عادي)، 122 = المساحة صغيرة (يعني فيه حزمة)
        return ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(n), None) != 15700
    except Exception:
        return False


def register(open_settings=False):
    if sys.platform != "win32":
        return {"ok": False, "error": "ربط الملفات متاح في ويندوز فقط"}
    if packaged():
        # نسخة المتجر: ارتباط PDF مسجّل في الحزمة نفسها، ويبقى فقط اختيار المستخدم
        os.startfile("ms-settings:defaultapps")  # noqa: S606
        return {"ok": True}
    import winreg
    command, icon = launch_command()
    icon = str(HERE / "MHMD.ico") if (HERE / "MHMD.ico").exists() else icon
    root = winreg.HKEY_CURRENT_USER

    def put(path, name, value):
        with winreg.CreateKeyEx(root, path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

    base = rf"Software\Classes\{PROGID}"
    put(base, "", "مستند PDF")
    put(base, "FriendlyTypeName", "مستند PDF")
    put(base + r"\DefaultIcon", "", f"{icon},0")
    put(base + r"\shell", "", "open")
    put(base + r"\shell\open", "FriendlyAppName", "MHMD")
    put(base + r"\shell\open\command", "", command)
    put(r"Software\Classes\.pdf\OpenWithProgids", PROGID, "")
    put(APP_KEY + r"\Capabilities", "ApplicationName", "MHMD")
    put(APP_KEY + r"\Capabilities", "ApplicationDescription", "قارئ ومحرر PDF عربي، وتحويل إلى Word و Excel")
    put(APP_KEY + r"\Capabilities\FileAssociations", ".pdf", PROGID)
    put(r"Software\RegisteredApplications", "MHMD", APP_KEY + r"\Capabilities")
    if getattr(sys, "frozen", False):
        app = rf"Software\Classes\Applications\{Path(sys.executable).name}"
        put(app + r"\SupportedTypes", ".pdf", "")
        put(app + r"\shell\open\command", "", command)
    try:                                   # إعلام ويندوز بتغير الارتباطات
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
    except Exception:
        pass
    if open_settings:
        try:
            os.startfile("ms-settings:defaultapps?registeredAppUser=MHMD")  # noqa: S606
        except Exception:
            subprocess.Popen(["control", "/name", "Microsoft.DefaultPrograms"])
    return {"ok": True}
