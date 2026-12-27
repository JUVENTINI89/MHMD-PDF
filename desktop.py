# -*- coding: utf-8 -*-
"""MHMD — نافذة البرنامج على سطح المكتب (WebView2 من مايكروسوفت، المدمج في ويندوز 10 و11).

    pythonw desktop.py [ملف.pdf ...]

- النافذة تظهر فوراً بشاشة تحميل، والمحرك (الثقيل) يُحمَّل خلفها.
- نسخة واحدة فقط: فتح ملف PDF آخر من ويندوز يرسله للنافذة المفتوحة كتبويب جديد.
- إذا لم تتوفر مكتبة النافذة (pywebview) يرجع للطريقة السابقة: نافذة Edge.
"""

import json
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
sys.path.insert(0, str(HERE))

SPLASH = """<!doctype html><html dir="rtl"><head><meta charset="utf-8"><style>
html,body{margin:0;height:100%;background:#e6e9ec;font-family:"Dubai","Segoe UI",Tahoma,sans-serif;color:#6b7685}
body{display:flex;align-items:center;justify-content:center}
.b{display:flex;flex-direction:column;align-items:center;gap:14px}
.m{width:96px;height:96px;border-radius:22px;background:#0a2e4a;color:#fff;display:flex;align-items:center;justify-content:center;
font:700 22px "Segoe UI",sans-serif;letter-spacing:-.01em;box-shadow:0 10px 30px #0a2e4a33;direction:ltr}
.m i{display:inline-block;width:6px;height:6px;border-radius:50%;background:#f0a202;margin-left:2px;align-self:flex-end;margin-bottom:36px}
.l{width:120px;height:3px;border-radius:3px;background:#d3d8de;overflow:hidden}
.l i{display:block;width:40%;height:100%;background:#f0a202;border-radius:3px;animation:a 1s ease-in-out infinite alternate}
@keyframes a{from{transform:translateX(0)}to{transform:translateX(-180%)}}
@media (prefers-color-scheme:dark){html,body{background:#15191e;color:#8b95a1}.l{background:#323a44}}
</style></head><body><div class="b"><div class="m">MHMD<i></i></div><div class="l"><i></i></div></div></body></html>"""


def user_dir():
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "MHMD"
    base.mkdir(parents=True, exist_ok=True)
    return base


INSTANCE = user_dir() / "instance.json"


def _post(port, token, path, body, timeout=3):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "X-MHMD-Token": token}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def page_arg():
    """--page=N: يفتح الملف على صفحة معينة (من بحث الأرشيف)."""
    for a in sys.argv:
        if a.startswith("--page="):
            try:
                return int(a.split("=", 1)[1])
            except ValueError:
                return None
    return None


def pid_alive(pid):
    """العملية شغالة؟ (os.kill(pid, 0) في ويندوز يرسل Ctrl+C، فنسأل النظام مباشرة)"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        k.CloseHandle(ctypes.c_void_p(h))
        return bool(ok) and code.value == 259            # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_instance():
    try:
        return json.loads(INSTANCE.read_text(encoding="utf-8"))
    except Exception:
        return None


def raise_hwnd(hwnd):
    """يطلع النافذة فوق كل النوافذ. المكبرة تبقى مكبرة (الاسترجاع للمصغرة بس)."""
    if sys.platform != "win32" or not hwnd:
        return False
    import ctypes
    u = ctypes.windll.user32
    h = ctypes.c_void_p(int(hwnd))
    if not u.IsWindow(h):
        return False
    u.ShowWindow(h, 9 if u.IsIconic(h) else 5)           # SW_RESTORE / SW_SHOW
    flags = 0x0001 | 0x0002 | 0x0040                     # بدون تغيير حجم أو مكان، مع الإظهار
    u.SetWindowPos(h, ctypes.c_void_p(-1), 0, 0, 0, 0, flags)    # فوق الكل…
    u.SetWindowPos(h, ctypes.c_void_p(-2), 0, 0, 0, 0, flags)    # …ثم ترجع نافذة عادية
    u.BringWindowToTop(h)
    return bool(u.SetForegroundWindow(h))


# ---------------------------------------------------------------- نسخة وحدة، وكم ملف مع بعض
# ويندوز يشغّل البرنامج مرة لكل ملف محدد. أول نسخة تمسك قفل من النظام (ينفك لحاله لو انقفلت فجأة)،
# والباقي يحطون اسم ملفهم بصندوق على القرص ويطلعون فوراً، وهي تجمعهم وتفتحهم دفعة وحدة.
SPOOL = user_dir() / "to-open"
_HOLD = None


def take_turn():
    """True: إحنا النافذة. False: فيه وحدة قبلنا. None: النظام ما عطانا قفل (نرجع للطريقة القديمة)."""
    global _HOLD
    try:
        if sys.platform == "win32":
            import ctypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateMutexW.restype = ctypes.c_void_p
            k.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
            h = k.CreateMutexW(None, 0, "Local\\MHMD.PDF.Window")
            busy = ctypes.get_last_error() == 183              # ERROR_ALREADY_EXISTS
            if not h:
                return None
            if busy:
                k.CloseHandle(ctypes.c_void_p(h))
                return False
            _HOLD = h
            return True
        import fcntl
        f = open(user_dir() / "window.lock", "a")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        _HOLD = f
        return True
    except Exception:
        return None


def leave_files(paths, page=None):
    """نحط الملفات بالصندوق. يرجّع اسم الورقة."""
    SPOOL.mkdir(parents=True, exist_ok=True)
    note = SPOOL / f"{time.time_ns()}-{os.getpid()}.json"
    tmp = note.with_suffix(".tmp")
    tmp.write_text(json.dumps({"paths": [str(Path(p).resolve()) for p in paths], "page": page}), encoding="utf-8")
    os.replace(tmp, note)                                      # تطلع كاملة أو ما تطلع
    return note


def collect_files(quiet=0.0, limit=3.0):
    """يجمع اللي بالصندوق (وينتظر لين يهدأ quiet ثانية: الباقي على وصول). يرجّع (الملفات، الصفحة، جا أحد؟)."""
    paths, page, came = [], None, False
    end, last = time.time() + limit, time.time()
    while True:
        for note in sorted(SPOOL.glob("*.json")) if SPOOL.is_dir() else []:
            try:
                data = json.loads(note.read_text(encoding="utf-8"))
                fresh = time.time() - note.stat().st_mtime < 120      # بقايا قديمة ما تنفتح
                note.unlink()
            except Exception:
                continue
            if fresh:
                came, last = True, time.time()
                paths += [p for p in data.get("paths") or [] if p not in paths]
                page = data.get("page") or page
        if not came or time.time() - last >= quiet or time.time() >= end:
            return paths, page, came
        time.sleep(0.05)


def hand_over(paths):
    """فيه نافذة مفتوحة: نعطيها الملفات ونطلع. False = انقفلت وإحنا ننتظر، فصرنا إحنا النافذة."""
    note = leave_files(paths, page_arg())
    end, told = time.time() + 60, 0
    while note.exists() and time.time() < end:
        info = read_instance() or {}
        if sys.platform == "win32" and info.get("pid") and info["pid"] != told:
            told = info["pid"]
            try:                                               # المستخدم ضغط علينا، فنعطيها إذن تطلع قدام
                import ctypes
                ctypes.windll.user32.AllowSetForegroundWindow(int(told))
            except Exception:
                pass
        time.sleep(0.1)
        if note.exists() and take_turn():
            try:
                note.unlink()
            except OSError:
                pass
            return False
    return True


def forward(paths):
    """نافذة MHMD مفتوحة أصلاً؟ نرسل لها الملفات (أو نطلب ظهورها) ونخرج.
    مشغولة (ترد متأخر) غير مقفلة: نعيد المحاولة، ما نفتح برنامج ثاني."""
    deadline = time.time() + 40
    while True:
        info = read_instance()
        if not info or not pid_alive(info.get("pid")):
            return False
        if info.get("port") and info.get("token"):
            if sys.platform == "win32":
                # هذي العملية فتحها المستخدم بيده، فويندوز يسمح لها تعطي إذن الظهور للنافذة المفتوحة
                try:
                    import ctypes
                    ctypes.windll.user32.AllowSetForegroundWindow(int(info["pid"]))
                except Exception:
                    pass
            try:
                _post(info["port"], info["token"], "/api/external",
                      {"paths": [str(Path(p).resolve()) for p in paths], "page": page_arg()}, timeout=10)
                try:
                    raise_hwnd(info.get("hwnd"))
                except Exception:
                    pass
                return True
            except Exception:
                pass
        if time.time() > deadline:
            return False
        time.sleep(0.25)


def claim_instance():
    """نحجز ملف «النسخة الوحيدة». False = نسخة ثانية سبقتنا (فتح عدة ملفات مع بعض)."""
    for _ in range(2):
        try:
            fd = os.open(str(INSTANCE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps({"pid": os.getpid()}))
            return True
        except FileExistsError:
            for _ in range(8):                           # ممكن الثانية لسه تكتبه
                info = read_instance()
                if info:
                    break
                time.sleep(0.05)
            if info and info.get("pid") != os.getpid() and pid_alive(info.get("pid")):
                return False
            try:
                INSTANCE.unlink()                        # بقايا نسخة انقفلت فجأة
            except OSError:
                pass
        except OSError:
            break
    return True


def release_instance():
    info = read_instance()
    if info and info.get("pid") == os.getpid():
        try:
            INSTANCE.unlink()
        except OSError:
            pass


def native_dialog(window, webview):
    """نوافذ اختيار الملفات من النافذة نفسها (أسرع وأوضح من نوافذ tkinter)."""
    FD = getattr(webview, "FileDialog", None)
    OPEN = getattr(FD, "OPEN", None) if FD else getattr(webview, "OPEN_DIALOG", 10)
    SAVE = getattr(FD, "SAVE", None) if FD else getattr(webview, "SAVE_DIALOG", 30)
    FOLDER = getattr(FD, "FOLDER", None) if FD else getattr(webview, "FOLDER_DIALOG", 20)

    def dialog(kind, title="MHMD", folder="", name=""):
        folder = str(folder or "")
        if kind == "open":
            r = window.create_file_dialog(OPEN, directory=folder, allow_multiple=True,
                                          file_types=("ملفات PDF وصور (*.pdf;*.jpg;*.jpeg;*.png;*.bmp;*.tif;*.tiff;*.webp)",
                                                      "كل الملفات (*.*)"))
            return list(r or [])
        if kind == "idimage":
            r = window.create_file_dialog(OPEN, directory=folder, allow_multiple=False,
                                          file_types=("صور أو PDF (*.png;*.jpg;*.jpeg;*.bmp;*.webp;*.tif;*.tiff;*.heic;*.pdf)",))
            return (r or [""])[0] if isinstance(r, (list, tuple)) else (r or "")
        if kind == "pdf_one":
            r = window.create_file_dialog(OPEN, directory=folder, allow_multiple=False,
                                          file_types=("ملفات PDF (*.pdf)",))
            return (r or [""])[0] if isinstance(r, (list, tuple)) else (r or "")
        if kind == "office":
            r = window.create_file_dialog(OPEN, directory=folder, allow_multiple=False,
                                          file_types=("PDF وExcel وWord (*.pdf;*.xlsx;*.xlsm;*.docx)",))
            return (r or [""])[0] if isinstance(r, (list, tuple)) else (r or "")
        if kind == "letters":
            r = window.create_file_dialog(OPEN, directory=folder, allow_multiple=True,
                                          file_types=("كتب (*.pdf;*.docx;*.png;*.jpg;*.jpeg;*.tif;*.tiff)",))
            return list(r or [])
        if kind == "docjson":
            r = window.create_file_dialog(OPEN, directory=folder, allow_multiple=False,
                                          file_types=("ملف مراجعة MHMD (*.doc.json)", "كل الملفات (*.*)"))
            return (r or [""])[0] if isinstance(r, (list, tuple)) else (r or "")
        if kind == "image":
            r = window.create_file_dialog(OPEN, directory=folder, allow_multiple=False,
                                          file_types=("صور (*.png;*.jpg;*.jpeg;*.bmp;*.webp)",))
            return (r or [""])[0] if isinstance(r, (list, tuple)) else (r or "")
        if kind == "save":
            r = window.create_file_dialog(SAVE, directory=folder, save_filename=name or "",
                                          file_types=("PDF (*.pdf)",))
            p = (r[0] if isinstance(r, (list, tuple)) and r else r) or ""
            if p and not p.lower().endswith(".pdf"):
                p += ".pdf"
            return p
        r = window.create_file_dialog(FOLDER, directory=folder)
        return (r[0] if isinstance(r, (list, tuple)) and r else r) or ""
    return dialog


def window_handle(window):
    """مقبض نافذة ويندوز من pywebview، وإلا بعنوانها."""
    if sys.platform != "win32":
        return 0
    try:
        return int(window.native.Handle.ToInt64())
    except Exception:
        pass
    try:
        import ctypes
        u = ctypes.windll.user32
        u.FindWindowW.restype = ctypes.c_void_p
        return int(u.FindWindowW(None, "MHMD") or 0)
    except Exception:
        return 0


def bring_to_front(window):
    try:
        if sys.platform == "win32":
            hwnd = window_handle(window)
            if hwnd:
                raise_hwnd(hwnd)
                return
        window.show()
        window.on_top = True
        time.sleep(0.15)
        window.on_top = False
    except Exception:
        pass


def selftest(report):
    """يتأكد إن مكتبات التحويل تشتغل داخل الـ exe نفسه (يستدعيه build_exe.bat بعد البناء)."""
    import traceback
    lines, ok = [f"python {sys.version}"], True
    for name in ("numpy", "cv2", "pymupdf", "pypdfium2", "PIL.Image", "docx", "openpyxl", "print_layout", "winprint", "text_check", "tess_api", "glyph_fix", "fontTools.ttLib.tables.G_S_U_B_", "waraqa_reader", "scan_layer", "turn", "app"):
        try:
            mod = __import__(name, fromlist=["_"])
            lines.append(f"OK   {name} {getattr(mod, '__version__', '')}")
        except Exception:
            ok = False
            lines.append(f"FAIL {name}\n{traceback.format_exc()}")
    if ok:
        try:
            import numpy, cv2
            img = numpy.zeros((40, 40), numpy.uint8)
            cv2.threshold(img, 0, 255, cv2.THRESH_OTSU)
            lines.append("OK   numpy+cv2 run")
        except Exception:
            ok = False
            lines.append(f"FAIL numpy+cv2 run\n{traceback.format_exc()}")
    if ok and sys.platform == "win32":
        # قارئ السكانر المرفق داخل البرنامج (لا الموجود على جهاز البناء) يشتغل ويعرف العربي
        import subprocess
        import engine
        here = Path(engine.__file__).resolve().parent
        exe = here / "tools" / "Tesseract-OCR" / "tesseract.exe"
        try:
            r = subprocess.run([str(exe), "--list-langs", "--tessdata-dir", str(engine.prepare_tessdata())],
                               capture_output=True, text=True, timeout=60, creationflags=0x08000000)
            langs = (r.stdout + r.stderr).split()
            if "ara" not in langs:
                raise RuntimeError(f"Arabic missing: {langs[-6:]}")
            lines.append(f"OK   bundled tesseract {exe}")
            import tess_api
            info = tess_api.dll_info(str(exe))
            lines.append(f"OK   libtesseract {info['dll']} ({info['version']})" if info else "INFO libtesseract fallback to subprocess")
        except Exception:
            ok = False
            lines.append(f"FAIL bundled tesseract {exe}\n{traceback.format_exc()}")
    if ok:
        # تحويل سكانر حقيقي فيه جدول (Word + Excel) داخل الـ exe: يكشف أي مكتبة تتعطل وقت التحويل
        try:
            import tempfile
            import engine
            import selftest_page
            with tempfile.TemporaryDirectory() as tmp:
                sample = selftest_page.make(Path(tmp) / "scan.pdf")
                r = engine.convert(sample, Path(tmp), workers=2)
                docx = r.get("docx") if isinstance(r, dict) else None
                if not docx or not Path(docx).is_file():
                    raise RuntimeError(f"no Word output: {r}")
                # الجدول لازم يكون مقروءاً فعلاً (مو جدول فاضي): أرقام وأسماء معروفة من الملف التجريبي
                import openpyxl
                cells = [str(v) for ws in openpyxl.load_workbook(r["xlsx"]).worksheets
                         for row in ws.iter_rows(values_only=True) for v in row if v not in (None, "")]
                found = " ".join(cells)
                missing = [w for w in ("142300", "مؤسسة النور", "مطابق للشروط") if w not in found]
                if missing:
                    raise RuntimeError(f"table read is wrong, missing {missing}: {cells[:12]}")
                lines.append(f"OK   scan conversion ({r.get('tables', '?')} tables, {len(cells)} cells read)")
        except Exception:
            ok = False
            lines.append(f"FAIL scan conversion\n{traceback.format_exc()}")
    if ok:                                         # ورقة: خيار، فشلها ما يوقف البناء
        try:
            import waraqa_reader
            lines.append("OK   waraqa model" if waraqa_reader.reader() else f"INFO waraqa off: {waraqa_reader._FAILED}")
        except Exception as error:
            lines.append(f"INFO waraqa off: {error}")
    report.write_text("\n".join(lines) + ("\nPASS\n" if ok else "\nFAILED\n"), encoding="utf-8")
    sys.exit(0 if ok else 3)


def main():
    # البرنامج المجمّع (exe) يشغّل أدواته الجانبية بنفسه بدل python
    if len(sys.argv) > 1 and sys.argv[1] == "--setup-tools":
        if sys.stdout is None:                     # exe بلا نافذة أوامر: المخرجات إلى ملف
            sys.stdout = sys.stderr = open(user_dir() / "setup_tools.log", "a", encoding="utf-8")
        import setup_tools
        return setup_tools.main()
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        return selftest(Path(sys.argv[2]))
    if len(sys.argv) > 2 and sys.argv[1] == "--review":
        import review_workspace
        return review_workspace.run(Path(sys.argv[2]))
    files = [a for a in sys.argv[1:] if not a.startswith("--")]
    solo = "--solo" in sys.argv                     # ملف أو صفحة طلعها المستخدم بنافذة لحالها
    first = None if solo else take_turn()
    if first is False and hand_over(files):
        return
    if not solo and first is not None:
        old = read_instance()                       # نسخة أقدم من 2.9 مفتوحة (ما تعرف الصندوق)
        if (first and old and not old.get("spool") and old.get("port") and pid_alive(old.get("pid")) and forward(files)):
            return
        INSTANCE.write_text(json.dumps({"pid": os.getpid(), "spool": 1}), encoding="utf-8")
    elif not solo and forward(files):
        return
    elif not solo and not claim_instance():
        if forward(files):                          # سبقتنا نسخة ثانية بنفس اللحظة: الملف يروح لها كتبويب
            return
        INSTANCE.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    browser = "--browser" in sys.argv or "--serve" in sys.argv
    try:
        if browser:
            raise ImportError("browser mode")
        import webview
    except Exception:
        release_instance()
        import app                                  # بلا pywebview: الطريقة السابقة (نافذة Edge)
        sys.argv = [sys.argv[0]] + (["--no-open", "--keep"] if "--serve" in sys.argv else []) + files
        return app.main()

    window = webview.create_window("MHMD", html=SPLASH, width=1320, height=880, min_size=(760, 540),
                                   background_color="#e6e9ec", text_select=True, confirm_close=False)
    state = {"app": None}

    def boot():
        try:
            import app                              # المحرك: PyMuPDF وغيره (الجزء الأبطأ)
            state["app"] = app
            app.DESKTOP = True
            try:
                app.dialog = native_dialog(window, webview)
            except Exception:
                pass
            _, url = app.start_server(keep=True)
            port = int(url.split(":")[2].split("/")[0])
            if not solo:
                INSTANCE.write_text(json.dumps({"pid": os.getpid(), "port": port, "token": app.TOKEN, "spool": 1,
                                                "hwnd": window_handle(window)}), encoding="utf-8")
            # الملف الذي فُتح به البرنامج (نقر مزدوج على PDF) ينتظر في الصندوق، والواجهة تفتحه أول ما تحمّل.
            # لا نخاطب النافذة قبل تحميل الواجهة: كان هذا يعلّق البرنامج على شاشة التحميل.
            more, page, _ = ([], None, False) if solo else collect_files()      # ملفات ثانية انضغطت مع هذا
            app.external_open(files + [p for p in more if p not in files], page_arg() or page)
            window.load_url(url)

            def external():
                # ملف جديد والبرنامج مفتوح: في خيط مستقل حتى لا يتعطل الخادم بانتظار النافذة
                def go():
                    bring_to_front(window)
                    try:
                        window.evaluate_js("window.MHMD && MHMD.inbox && MHMD.inbox(); 1")
                    except Exception:
                        pass
                threading.Thread(target=go, daemon=True).start()
            app.ON_EXTERNAL = external

            def watch_spool():
                while True:
                    time.sleep(0.15)
                    try:
                        got, where, came = collect_files(quiet=0.4)
                        if got:
                            app.external_open(got, where)
                        elif came:                             # فتح البرنامج مرة ثانية بدون ملف: نطلع النافذة بس
                            external()
                    except Exception:
                        pass
            if not solo:
                threading.Thread(target=watch_spool, daemon=True).start()
        except Exception as error:
            fatal_log()
            try:
                window.load_html(SPLASH.replace('<div class="l"><i></i></div>',
                                 f'<p style="max-width:520px;text-align:center">تعذر تشغيل MHMD: {error}<br>'
                                 'التفاصيل في %LOCALAPPDATA%\\MHMD\\mhmd_errors.log</p>'))
            except Exception:
                pass

    def closing():
        """إغلاق النافذة وفيه تعديلات غير محفوظة: نسأل أولاً.
        (يُسأل البرنامج نفسه لا الصفحة: هذا الحدث يعمل على خيط النافذة، وانتظار الصفحة منه يجمّدها)"""
        app = state["app"]
        if not app:
            return True
        try:
            unsaved = [w.name or "بدون اسم" for w in list(app.DOCS.values())
                       if w.pages and (w.dirty or any(w.objects.values()))]
        except Exception:
            unsaved = []
        if not unsaved:
            return True
        names = "، ".join(unsaved[:3]) + (" وغيرها" if len(unsaved) > 3 else "")
        text = f"فيه تعديلات لم تُحفظ في: {names}\n\nإغلاق البرنامج بدون حفظ؟"
        if sys.platform == "win32":
            import ctypes
            # نعم/لا، مع «لا» افتراضياً، وبمحاذاة عربية
            r = ctypes.windll.user32.MessageBoxW(None, text, "MHMD", 0x04 | 0x30 | 0x100 | 0x10000 | 0x40000 | 0x80000 | 0x100000)
            return r == 6
        return True

    def closed():
        try:
            info = json.loads(INSTANCE.read_text(encoding="utf-8"))
            if info.get("pid") == os.getpid():
                INSTANCE.unlink()
        except Exception:
            pass
        os._exit(0)

    window.events.closing += closing
    window.events.closed += closed
    storage = user_dir() / "webview"
    kwargs = {"private_mode": False, "storage_path": str(storage)}
    if sys.platform == "win32":
        kwargs["gui"] = "edgechromium"
    try:
        try:
            webview.start(boot, **kwargs)
        except TypeError:                           # إصدارات pywebview القديمة
            webview.start(boot)
    except Exception:
        # النافذة لم تعمل (مثلاً WebView2 غير مثبت): نكمل في نافذة Edge بدلها
        fatal_log()
        import app
        if state["app"] is None:
            sys.argv = [sys.argv[0]] + files
            return app.main()
        app.open_window(app_url(app))
        while True:
            time.sleep(3600)


def _set_window_icon(title, ico):
    """أيقونة النافذة وشريط المهام لبرنامج فرعي يشتغل من نفس الـ exe."""
    if sys.platform != "win32" or not Path(ico).is_file():
        return
    import ctypes
    user32 = ctypes.windll.user32
    for _ in range(60):
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            for size, which in ((16, 0), (32, 1)):          # ICON_SMALL=0, ICON_BIG=1
                h = user32.LoadImageW(None, str(ico), 1, size, size, 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
                if h:
                    user32.SendMessageW(hwnd, 0x80, which, h)                # WM_SETICON
            return
        time.sleep(0.25)


def app_url(app):
    info = json.loads(INSTANCE.read_text(encoding="utf-8"))
    return f"http://127.0.0.1:{info['port']}/?t={app.TOKEN}"


def fatal_log():
    import traceback
    try:
        with open(user_dir() / "mhmd_errors.log", "a", encoding="utf-8") as f:
            f.write(f"\n==== window {time.strftime('%Y-%m-%d %H:%M:%S')}\n{traceback.format_exc()}")
    except Exception:
        pass


def fatal(error):
    import traceback
    detail = traceback.format_exc()
    try:
        with open(user_dir() / "mhmd_errors.log", "a", encoding="utf-8") as f:
            f.write(f"\n==== desktop {time.strftime('%Y-%m-%d %H:%M:%S')}\n{detail}")
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, f"تعذر تشغيل MHMD:\n{error}", "MHMD", 0x10)
        except Exception:
            pass
    else:
        print(detail, file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        fatal(error)
        sys.exit(1)
