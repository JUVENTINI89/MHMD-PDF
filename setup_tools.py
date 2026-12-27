# -*- coding: utf-8 -*-
"""MHMD — يتأكد من وجود Tesseract (لقراءة السكانر) ويثبّته عبر winget إن لم يوجد.

ملفات اللغة العربية والإنجليزية مرفقة مع البرنامج (مجلد tessdata)، فلا يلزم اختيارها وقت التثبيت.
"""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine  # noqa: E402


def main():
    exe = engine.find_tesseract()
    if exe:
        print("Tesseract:", exe)
        return 0
    if sys.platform != "win32":
        print("Tesseract not found. Install it with your package manager (tesseract-ocr).")
        return 1
    print("Installing Tesseract with winget (accept the Windows prompt if it appears) ...", flush=True)
    try:
        subprocess.run(["winget", "install", "-e", "--id", "UB-Mannheim.TesseractOCR", "--source", "winget", "--accept-source-agreements",
                        "--accept-package-agreements", "--silent"], timeout=1500)
    except FileNotFoundError:
        print("winget is not available on this PC.")
    except Exception as error:
        print("winget failed:", error)
    exe = engine.find_tesseract()
    if exe:
        print("Tesseract:", exe)
        return 0
    print("Tesseract was NOT installed. Download the installer from:")
    print("  https://github.com/UB-Mannheim/tesseract/wiki")
    print("Scanned PDFs need it. Digital PDFs work without it.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
