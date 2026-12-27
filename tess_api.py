# -*- coding: utf-8 -*-
"""MHMD — واجهة libtesseract المقيمة بالذاكرة (ctypes) مع بديل تلقائي لـ subprocess.

تُحمَّل مكتبة libtesseract DLL من نفس مجلد tesseract.exe المضمّن أو المثبّت، وبعد التأكد من
تطابق رقم الإصدار تماماً، وبنفس مجلد tessdata. تُحتفظ بمقابض TessBaseAPI في حوض آمن للخيوط
(thread-safe pool) حتى لا يُعاد تشغيل عملية جديدة أو تحميل قاموس العربي لكل خلية جدول.

لتعطيلها قسراً والعودة لـ subprocess (للاختبار أو المقارنة): MHMD_TESS_SUBPROCESS=1
"""
from __future__ import annotations

import atexit
import ctypes
import os
import shutil
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

import numpy as np

TSV_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
    "left\ttop\twidth\theight\tconf\ttext\n"
)
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
MAX_IDLE_PER_KEY = 8
MAX_IDLE_TOTAL = 20

_RT_LOCK = threading.Lock()
_RUNTIMES = {}              # resolved_exe_str -> _Runtime | None
_DLL_DIR_HANDLES = []       # يُبقى حيّاً على ويندوز للحفاظ على مسار DLL

_POOL_LOCK = threading.Lock()
_IDLE = {}                  # (exe_key, tessdata_str, lang) -> list[int handle]
_IDLE_ORDER = []            # ترتيب LRU للحفاظ على سقف الذاكرة
_STATS = {"hits": 0, "misses": 0, "calls": 0, "fallbacks": 0}


def _resolve_exe(exe_path=None):
    exe = exe_path or os.environ.get("MHMD_TESSERACT_PATH") or shutil.which("tesseract")
    if not exe:
        return None
    p = Path(exe)
    if not p.exists():
        return None
    try:
        return p.resolve()
    except OSError:
        return p


def find_dll(exe_path):
    """يجد مكتبة libtesseract المرافقة لنفس نسخة tesseract.exe فقط (لا يبحث في مسارات أخرى)."""
    exe = _resolve_exe(exe_path)
    if exe is None:
        return None
    folder = exe.parent
    if sys.platform == "win32":
        preferred = folder / "libtesseract-5.dll"
        if preferred.is_file():
            return preferred
        matches = sorted(folder.glob("libtesseract*.dll"), reverse=True)
        return matches[0] if matches else None
    search_dirs = [folder, folder.parent / "lib", folder.parent / "lib64"]
    patterns = ("libtesseract*.dylib",) if sys.platform == "darwin" else ("libtesseract.so.5*", "libtesseract.so*")
    for d in search_dirs:
        if not d.is_dir():
            continue
        for pat in patterns:
            matches = sorted(d.glob(pat))
            if matches:
                return matches[0]
    return None


def _exe_version_line(exe: Path):
    r = subprocess.run(
        [str(exe), "--version"],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        creationflags=NO_WINDOW,
    )
    if r.returncode:
        return ""
    lines = (r.stdout + "\n" + r.stderr).splitlines()
    return lines[0].strip() if lines else ""


def _versions_match(exe_first_line: str, dll_version: str) -> bool:
    """يتأكد أن نسخة DLL مطابقة لنفس نسخة tesseract.exe."""
    a = (exe_first_line or "").strip().lower()
    b = (dll_version or "").strip().lower()
    if not a or not b:
        return False
    if b in a:
        return True
    # مطابقة رقم الإصدار الأساسي (مثل 5.4.0) إذا اختلفت اللاحقة
    b_clean = b.lstrip("v")
    return bool(b_clean) and b_clean in a


class _Runtime:
    def __init__(self, exe: Path, dll_path: Path, dll, version: str):
        self.exe = exe
        self.exe_key = str(exe)
        self.dll_path = dll_path
        self.dll = dll
        self.version = version

    def read_and_free(self, ptr) -> str:
        if not ptr:
            return ""
        try:
            return ctypes.string_at(ptr).decode("utf-8", "replace")
        finally:
            self.dll.TessDeleteText(ptr)

    def create_handle(self, tessdata_str: str, lang: str):
        h = self.dll.TessBaseAPICreate()
        if not h:
            raise RuntimeError("TessBaseAPICreate returned NULL")
        rc = self.dll.TessBaseAPIInit3(
            h,
            tessdata_str.encode("utf-8"),
            lang.encode("utf-8"),
        )
        if rc != 0:
            self.dll.TessBaseAPIDelete(h)
            raise RuntimeError(f"TessBaseAPIInit3 failed (rc={rc}) for lang={lang!r}")
        # منع رسائل Tesseract التشخيصية (مثل Estimating resolution) من طباعة ضجيج في الطرفية
        self.dll.TessBaseAPISetVariable(h, b"debug_file", os.devnull.encode("ascii", "ignore"))
        return h

    def delete_handle(self, handle):
        if handle:
            try:
                self.dll.TessBaseAPIDelete(handle)
            except Exception:
                pass


def _bind_symbols(dll):
    required = [
        ("TessVersion", [], ctypes.c_char_p),
        ("TessBaseAPICreate", [], ctypes.c_void_p),
        ("TessBaseAPIDelete", [ctypes.c_void_p], None),
        ("TessBaseAPIInit3", [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p], ctypes.c_int),
        ("TessBaseAPISetVariable", [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p], ctypes.c_int),
        ("TessBaseAPISetPageSegMode", [ctypes.c_void_p, ctypes.c_int], None),
        (
            "TessBaseAPISetImage",
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int],
            None,
        ),
        ("TessBaseAPISetSourceResolution", [ctypes.c_void_p, ctypes.c_int], None),
        ("TessBaseAPIRecognize", [ctypes.c_void_p, ctypes.c_void_p], ctypes.c_int),
        ("TessBaseAPIGetUTF8Text", [ctypes.c_void_p], ctypes.c_void_p),
        ("TessBaseAPIGetTsvText", [ctypes.c_void_p, ctypes.c_int], ctypes.c_void_p),
        ("TessBaseAPIClear", [ctypes.c_void_p], None),
        ("TessBaseAPIClearAdaptiveClassifier", [ctypes.c_void_p], None),
        ("TessDeleteText", [ctypes.c_void_p], None),
    ]
    for name, argtypes, restype in required:
        fn = getattr(dll, name, None)
        if fn is None:
            return False
        fn.argtypes = argtypes
        fn.restype = restype
    return True


def _get_runtime(exe_path=None):
    if os.environ.get("MHMD_TESS_SUBPROCESS", "").strip().lower() in ("1", "true", "yes"):
        return None
    exe = _resolve_exe(exe_path)
    if exe is None:
        return None
    key = str(exe)
    with _RT_LOCK:
        if key in _RUNTIMES:
            return _RUNTIMES[key]
        rt = None
        try:
            dll_path = find_dll(exe)
            if dll_path is not None:
                # منع OpenMP داخل libtesseract من فتح عشرات الخيوط والتزاحم مع ThreadPoolExecutor
                os.environ.setdefault("OMP_THREAD_LIMIT", "1")
                if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
                    _DLL_DIR_HANDLES.append(os.add_dll_directory(str(dll_path.parent)))
                dll = ctypes.CDLL(str(dll_path))
                if _bind_symbols(dll):
                    raw_ver = dll.TessVersion()
                    dll_ver = raw_ver.decode("utf-8", "replace").strip() if raw_ver else ""
                    exe_ver = _exe_version_line(exe)
                    if _versions_match(exe_ver, dll_ver):
                        rt = _Runtime(exe, dll_path, dll, dll_ver)
        except Exception:
            rt = None
        _RUNTIMES[key] = rt
        return rt


def is_available(exe_path=None) -> bool:
    return _get_runtime(exe_path) is not None


def dll_info(exe_path=None):
    rt = _get_runtime(exe_path)
    if rt is None:
        return None
    return {"exe": str(rt.exe), "dll": str(rt.dll_path), "version": rt.version}


def stats() -> dict:
    with _POOL_LOCK:
        idle = sum(len(v) for v in _IDLE.values())
        return {**_STATS, "idle_handles": idle, "pool_keys": len(_IDLE)}


def close_all():
    """يحرر كل مقابض TessBaseAPI المحتفظ بها في الحوض."""
    to_delete = []
    with _POOL_LOCK:
        for (exe_key, _, _), handles in list(_IDLE.items()):
            for h in handles:
                to_delete.append((exe_key, h))
        _IDLE.clear()
        _IDLE_ORDER.clear()
    with _RT_LOCK:
        runtimes = dict(_RUNTIMES)
    for exe_key, h in to_delete:
        rt = runtimes.get(exe_key)
        if rt is not None:
            rt.delete_handle(h)


atexit.register(close_all)


@contextmanager
def _acquire(rt: _Runtime, tessdata_str: str, lang: str):
    key = (rt.exe_key, tessdata_str, lang)
    handle = None
    with _POOL_LOCK:
        bucket = _IDLE.get(key)
        if bucket:
            handle = bucket.pop()
            if not bucket:
                _IDLE.pop(key, None)
            try:
                _IDLE_ORDER.remove(key)
            except ValueError:
                pass
            _STATS["hits"] += 1
        else:
            _STATS["misses"] += 1
    if handle is None:
        handle = rt.create_handle(tessdata_str, lang)
    broken = False
    try:
        yield handle
    except Exception:
        broken = True
        raise
    finally:
        if broken:
            rt.delete_handle(handle)
        else:
            try:
                rt.dll.TessBaseAPIClear(handle)
                rt.dll.TessBaseAPIClearAdaptiveClassifier(handle)
            except Exception:
                rt.delete_handle(handle)
                return
            evict = []
            with _POOL_LOCK:
                bucket = _IDLE.setdefault(key, [])
                if len(bucket) >= MAX_IDLE_PER_KEY:
                    evict.append((rt.exe_key, handle))
                else:
                    bucket.append(handle)
                    _IDLE_ORDER.append(key)
                    while len(_IDLE_ORDER) > MAX_IDLE_TOTAL:
                        old_key = _IDLE_ORDER.pop(0)
                        old_bucket = _IDLE.get(old_key)
                        if old_bucket:
                            evict.append((old_key[0], old_bucket.pop(0)))
                            if not old_bucket:
                                _IDLE.pop(old_key, None)
            if evict:
                with _RT_LOCK:
                    runtimes = dict(_RUNTIMES)
                for e_key, e_h in evict:
                    e_rt = runtimes.get(e_key)
                    if e_rt is not None:
                        e_rt.delete_handle(e_h)


def recognize(
    gray,
    tessdata,
    lang: str = "ara",
    psm: int = 6,
    dpi=None,
    preserve_interword_spaces: bool = False,
    want_text: bool = False,
    exe_path=None,
):
    """يقرأ صورة رمادية (uint8 2D) عبر libtesseract في الذاكرة.
    يعيد {'tsv': str, 'text': str | None} أو None إذا تعذّر استخدام DLL (للرجوع التلقائي لـ subprocess)."""
    rt = _get_runtime(exe_path)
    if rt is None:
        with _POOL_LOCK:
            _STATS["fallbacks"] += 1
        return None
    if gray is None or gray.size == 0 or gray.ndim != 2:
        return {"tsv": TSV_HEADER, "text": "" if want_text else None}
    arr = np.ascontiguousarray(gray, dtype=np.uint8)
    h_px, w_px = arr.shape
    tessdata_str = str(Path(tessdata))
    with _acquire(rt, tessdata_str, lang) as handle:
        rt.dll.TessBaseAPISetVariable(
            handle,
            b"preserve_interword_spaces",
            b"1" if preserve_interword_spaces else b"0",
        )
        rt.dll.TessBaseAPISetPageSegMode(handle, int(psm))
        rt.dll.TessBaseAPISetImage(handle, arr.ctypes.data, w_px, h_px, 1, int(arr.strides[0]))
        # 70 هو نفس kMinCredibleResolution الافتراضي الذي يستخدمه tesseract.exe عند غياب --dpi
        rt.dll.TessBaseAPISetSourceResolution(handle, int(dpi) if dpi else 70)
        rc = rt.dll.TessBaseAPIRecognize(handle, None)
        if rc != 0:
            raise RuntimeError(f"TessBaseAPIRecognize failed (rc={rc})")
        tsv_body = rt.read_and_free(rt.dll.TessBaseAPIGetTsvText(handle, 0))
        text = rt.read_and_free(rt.dll.TessBaseAPIGetUTF8Text(handle)) if want_text else None
    with _POOL_LOCK:
        _STATS["calls"] += 1
    return {"tsv": TSV_HEADER + tsv_body, "text": text}
