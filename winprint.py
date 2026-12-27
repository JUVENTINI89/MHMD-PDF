"""MHMD — الطباعة المباشرة على ويندوز: قائمة الطابعات، وإرسال الصفحات للطابعة المختارة
بحجم الورق والاتجاه وعدد النسخ والوجهين والألوان (بدون نافذة طباعة المتصفح).
يعتمد على ctypes فقط (winspool + gdi32). على غير ويندوز: available() = False."""
import ctypes
import sys

DMPAPER = {"A3": 8, "A4": 9, "A5": 11, "B4": 12, "B5": 13, "Letter": 1, "Legal": 5}
PAPER_MM = {"A3": (297, 420), "A4": (210, 297), "A5": (148, 210), "B4": (257, 364), "B5": (182, 257),
            "Letter": (215.9, 279.4), "Legal": (215.9, 355.6)}

DM_ORIENTATION, DM_PAPERSIZE, DM_COPIES, DM_COLOR, DM_DUPLEX, DM_COLLATE = 0x1, 0x2, 0x100, 0x800, 0x1000, 0x8000
DM_OUT_BUFFER, DM_IN_BUFFER = 2, 8
DC_DUPLEX, DC_COLORDEVICE = 7, 32
HORZRES, VERTRES, LOGPIXELSX, LOGPIXELSY = 8, 10, 88, 90
PHYSICALWIDTH, PHYSICALHEIGHT, PHYSICALOFFSETX, PHYSICALOFFSETY = 110, 111, 112, 113


def available():
    return sys.platform == "win32"


if available():
    from ctypes import wintypes as wt

    class DEVMODEW(ctypes.Structure):
        _fields_ = [("dmDeviceName", ctypes.c_wchar * 32), ("dmSpecVersion", wt.WORD), ("dmDriverVersion", wt.WORD),
                    ("dmSize", wt.WORD), ("dmDriverExtra", wt.WORD), ("dmFields", wt.DWORD),
                    ("dmOrientation", ctypes.c_short), ("dmPaperSize", ctypes.c_short), ("dmPaperLength", ctypes.c_short),
                    ("dmPaperWidth", ctypes.c_short), ("dmScale", ctypes.c_short), ("dmCopies", ctypes.c_short),
                    ("dmDefaultSource", ctypes.c_short), ("dmPrintQuality", ctypes.c_short), ("dmColor", ctypes.c_short),
                    ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short),
                    ("dmCollate", ctypes.c_short), ("dmFormName", ctypes.c_wchar * 32), ("dmLogPixels", wt.WORD),
                    ("dmBitsPerPel", wt.DWORD), ("dmPelsWidth", wt.DWORD), ("dmPelsHeight", wt.DWORD),
                    ("dmDisplayFlags", wt.DWORD), ("dmDisplayFrequency", wt.DWORD), ("dmICMMethod", wt.DWORD),
                    ("dmICMIntent", wt.DWORD), ("dmMediaType", wt.DWORD), ("dmDitherType", wt.DWORD),
                    ("dmReserved1", wt.DWORD), ("dmReserved2", wt.DWORD), ("dmPanningWidth", wt.DWORD),
                    ("dmPanningHeight", wt.DWORD)]

    class DOCINFOW(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_int), ("lpszDocName", wt.LPCWSTR), ("lpszOutput", wt.LPCWSTR),
                    ("lpszDatatype", wt.LPCWSTR), ("fwType", wt.DWORD)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                    ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                    ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                    ("biClrImportant", wt.DWORD)]

    class PRINTER_INFO_4W(ctypes.Structure):
        _fields_ = [("pPrinterName", wt.LPWSTR), ("pServerName", wt.LPWSTR), ("Attributes", wt.DWORD)]

    _ws = ctypes.WinDLL("winspool.drv", use_last_error=True)
    _gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    _ws.OpenPrinterW.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.HANDLE), ctypes.c_void_p]
    _ws.ClosePrinter.argtypes = [wt.HANDLE]
    _ws.DocumentPropertiesW.argtypes = [wt.HWND, wt.HANDLE, wt.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.DWORD]
    _ws.DocumentPropertiesW.restype = ctypes.c_long
    _ws.EnumPrintersW.argtypes = [wt.DWORD, wt.LPWSTR, wt.DWORD, ctypes.c_void_p, wt.DWORD,
                                  ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
    _ws.GetDefaultPrinterW.argtypes = [wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    _ws.DeviceCapabilitiesW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.WORD, ctypes.c_void_p, ctypes.c_void_p]
    _ws.DeviceCapabilitiesW.restype = ctypes.c_int
    _gdi.CreateDCW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ctypes.c_void_p]
    _gdi.CreateDCW.restype = wt.HDC
    _gdi.ResetDCW.argtypes = [wt.HDC, ctypes.c_void_p]
    _gdi.ResetDCW.restype = wt.HDC
    _gdi.StartDocW.argtypes = [wt.HDC, ctypes.POINTER(DOCINFOW)]
    _gdi.StartPage.argtypes = [wt.HDC]
    _gdi.EndPage.argtypes = [wt.HDC]
    _gdi.EndDoc.argtypes = [wt.HDC]
    _gdi.AbortDoc.argtypes = [wt.HDC]
    _gdi.DeleteDC.argtypes = [wt.HDC]
    _gdi.GetDeviceCaps.argtypes = [wt.HDC, ctypes.c_int]
    _gdi.SetStretchBltMode.argtypes = [wt.HDC, ctypes.c_int]
    _gdi.StretchDIBits.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                                   wt.UINT, wt.DWORD]


def default_printer():
    if not available():
        return ""
    n = wt.DWORD(0)
    _ws.GetDefaultPrinterW(None, ctypes.byref(n))
    if not n.value:
        return ""
    buf = ctypes.create_unicode_buffer(n.value)
    return buf.value if _ws.GetDefaultPrinterW(buf, ctypes.byref(n)) else ""


def printers():
    """[{name, default, duplex, color}] — الطابعات المثبتة على الجهاز والمتصلة بالشبكة."""
    if not available():
        return []
    flags = 0x2 | 0x4                                   # LOCAL | CONNECTIONS
    need, count = wt.DWORD(0), wt.DWORD(0)
    _ws.EnumPrintersW(flags, None, 4, None, 0, ctypes.byref(need), ctypes.byref(count))
    if not need.value:
        return []
    buf = ctypes.create_string_buffer(need.value)
    if not _ws.EnumPrintersW(flags, None, 4, buf, need, ctypes.byref(need), ctypes.byref(count)):
        return []
    infos = ctypes.cast(buf, ctypes.POINTER(PRINTER_INFO_4W))
    names = [infos[i].pPrinterName for i in range(count.value) if infos[i].pPrinterName]
    dflt = default_printer()
    out = []
    for name in names:
        try:
            duplex = _ws.DeviceCapabilitiesW(name, None, DC_DUPLEX, None, None) == 1
            color = _ws.DeviceCapabilitiesW(name, None, DC_COLORDEVICE, None, None) == 1
        except Exception:
            duplex = color = False
        out.append({"name": name, "default": name == dflt, "duplex": duplex, "color": color})
    out.sort(key=lambda p: (not p["default"], p["name"].lower()))
    return out


def _devmode(name, paper, landscape, copies, duplex, color):
    """إعدادات الطابعة (DEVMODE) كما يقبلها تعريفها."""
    h = wt.HANDLE()
    if not _ws.OpenPrinterW(name, ctypes.byref(h), None):
        raise RuntimeError(f"تعذر فتح الطابعة: {name}")
    try:
        size = _ws.DocumentPropertiesW(None, h, name, None, None, 0)
        if size <= 0:
            raise RuntimeError(f"تعذر قراءة إعدادات الطابعة: {name}")
        buf = ctypes.create_string_buffer(size)
        if _ws.DocumentPropertiesW(None, h, name, buf, None, DM_OUT_BUFFER) < 0:
            raise RuntimeError(f"تعذر قراءة إعدادات الطابعة: {name}")
        dm = ctypes.cast(buf, ctypes.POINTER(DEVMODEW)).contents
        dm.dmFields |= DM_ORIENTATION | DM_COPIES | DM_COLLATE
        dm.dmOrientation = 2 if landscape else 1
        dm.dmCopies = max(1, min(99, int(copies)))
        dm.dmCollate = 1
        if paper in DMPAPER:
            dm.dmFields |= DM_PAPERSIZE
            dm.dmPaperSize = DMPAPER[paper]
        if duplex:
            dm.dmFields |= DM_DUPLEX
            dm.dmDuplex = {"long": 2, "short": 3}.get(duplex, 1)
        if color is not None:
            dm.dmFields |= DM_COLOR
            dm.dmColor = 2 if color else 1
        _ws.DocumentPropertiesW(None, h, name, buf, buf, DM_IN_BUFFER | DM_OUT_BUFFER)
        return buf, dm.dmCopies
    finally:
        _ws.ClosePrinter(h)


def paper_name(w_mm, h_mm):
    a, b = sorted((w_mm, h_mm))
    for name, (pw, ph) in PAPER_MM.items():
        if abs(a - pw) < 3 and abs(b - ph) < 3:
            return name
    return ""


def print_pdf(path, printer, copies=1, duplex="", color=True, title="MHMD", dpi=300):
    """يطبع ملف PDF (صفحاته بحجم الورق المطلوب أصلاً) على الطابعة المختارة. يعيد عدد الصفحات."""
    import numpy as np
    import pymupdf as fitz
    if not available():
        raise RuntimeError("الطباعة المباشرة متوفرة على ويندوز فقط")
    doc = fitz.open(path)
    try:
        first = doc[0].rect
        paper = paper_name(first.width / 72 * 25.4, first.height / 72 * 25.4)
        land = first.width > first.height
        buf, real_copies = _devmode(printer, paper, land, copies, duplex, color)
        hdc = _gdi.CreateDCW("WINSPOOL", printer, None, buf)
        if not hdc:
            raise RuntimeError(f"تعذر الاتصال بالطابعة: {printer}")
        # بعض التعريفات تتجاهل عدد النسخ: نكرر الإرسال بأنفسنا
        loops = 1 if real_copies >= max(1, int(copies)) else max(1, int(copies))
        info = DOCINFOW(ctypes.sizeof(DOCINFOW), title, None, None, 0)
        if _gdi.StartDocW(hdc, ctypes.byref(info)) <= 0:
            _gdi.DeleteDC(hdc)
            raise RuntimeError("الطابعة رفضت المهمة (قد تكون متوقفة أو غير متصلة)")
        current_land = land
        try:
            for _ in range(loops):
                for page in doc:
                    land = page.rect.width > page.rect.height
                    if land != current_land:     # اتجاه مختلف لهذه الصفحة
                        b2, _c = _devmode(printer, paper_name(page.rect.width / 72 * 25.4, page.rect.height / 72 * 25.4)
                                          or paper, land, copies, duplex, color)
                        _gdi.ResetDCW(hdc, b2)
                        current_land = land
                    _gdi.StartPage(hdc)
                    _blit(hdc, page, dpi, color, fitz, np)
                    _gdi.EndPage(hdc)
            _gdi.EndDoc(hdc)
        except Exception:
            _gdi.AbortDoc(hdc)
            raise
        finally:
            _gdi.DeleteDC(hdc)
        return doc.page_count * loops
    finally:
        doc.close()


def _blit(hdc, page, dpi, color, fitz, np):
    """يرسم الصفحة على الورقة كاملة (الورقة الفعلية، مع مراعاة الهامش اللي الطابعة ما توصله) بشرائح."""
    dev_dpi_x = _gdi.GetDeviceCaps(hdc, LOGPIXELSX) or 300
    dev_dpi_y = _gdi.GetDeviceCaps(hdc, LOGPIXELSY) or 300
    phys_w = _gdi.GetDeviceCaps(hdc, PHYSICALWIDTH)
    phys_h = _gdi.GetDeviceCaps(hdc, PHYSICALHEIGHT)
    off_x = _gdi.GetDeviceCaps(hdc, PHYSICALOFFSETX)
    off_y = _gdi.GetDeviceCaps(hdc, PHYSICALOFFSETY)
    if phys_w <= 0 or phys_h <= 0:
        phys_w, phys_h = _gdi.GetDeviceCaps(hdc, HORZRES), _gdi.GetDeviceCaps(hdc, VERTRES)
        off_x = off_y = 0
    scale = min(dpi, dev_dpi_x, 600) / 72
    W = int(page.rect.width * scale)
    H = int(page.rect.height * scale)
    _gdi.SetStretchBltMode(hdc, 4)                       # HALFTONE
    band = 600
    cs = fitz.csRGB if color else fitz.csGRAY
    for y0 in range(0, H, band):
        y1 = min(H, y0 + band)
        clip = fitz.Rect(0, y0 / scale, page.rect.width, y1 / scale)
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, colorspace=cs, alpha=False)
        a = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * pix.n]
        a = a.reshape(pix.height, pix.width, pix.n)
        bgr = np.repeat(a, 3, axis=2) if pix.n == 1 else a[:, :, ::-1]
        stride = (pix.width * 3 + 3) & ~3
        rows = np.zeros((pix.height, stride), np.uint8)
        rows[:, :pix.width * 3] = bgr.reshape(pix.height, -1)
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), pix.width, -pix.height, 1, 24, 0, 0, 0, 0, 0, 0)
        # مكان الشريحة على الورقة (إحداثيات الطابعة تبدأ من المنطقة القابلة للطباعة)
        dx0 = -off_x
        dy0 = int(round(y0 / H * phys_h)) - off_y
        dy1 = int(round(y1 / H * phys_h)) - off_y
        _gdi.StretchDIBits(hdc, dx0, dy0, phys_w, dy1 - dy0, 0, 0, pix.width, pix.height,
                           rows.ctypes.data, ctypes.byref(bmi), 0, 0x00CC0020)
