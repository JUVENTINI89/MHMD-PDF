# -*- mode: python ; coding: utf-8 -*-
# بناء MHMD.exe (مجلد واحد فيه البرنامج كاملاً، يفتح أسرع من ملف exe واحد).
# الاستخدام: build_exe.bat   ← الناتج في dist\MHMD\MHMD.exe
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

datas = [("ui2", "ui2"), ("ui3", "ui3"), ("tessdata", "tessdata"), ("models", "models"), ("waraqa_lite/LICENSE", "waraqa_lite"), ("waraqa_lite/NOTICE", "waraqa_lite"), ("lexicon_ara.tsv.gz", "."),
         ("font_model.json", "."), ("custom_glossary.txt", "."), ("MHMD.ico", "."), ("README.md", "."), ("LICENSE", "."), ("THIRD_PARTY_NOTICES.md", ".")]
datas += collect_data_files("docx") + collect_data_files("openpyxl") + collect_data_files("webview")
binaries = collect_dynamic_libs("freetype") + collect_dynamic_libs("pypdfium2") + collect_dynamic_libs("pypdfium2_raw") + collect_dynamic_libs("onnxruntime")
hidden = ["app", "engine", "viewer", "scan_page", "scan_style", "scan_extract", "table_ocr", "tess_api", "office_export",
          "native_extract", "layout", "bidi_text", "font_detect", "font_model", "lexicon", "ocr_layer", "winreg_assoc",
          "setup_tools", "review_workspace", "review_api", "diff_pdf", "print_layout", "winprint", "continued_tables", "word_check", "review_print", "batch_review",
          "sensitive", "docphoto", "text_check", "glyph_fix", "waraqa_reader", "scan_layer", "turn", "selftest_page", "waraqa_lite.ocr", "waraqa_lite.bidi", "waraqa_lite._onnx", "onnxruntime"]
hidden += collect_submodules("webview") + ["clr"] + collect_submodules("fontTools.ttLib.tables")   # glyph_fix: GSUB/glyf تنقرا ديناميكياً

a = Analysis(["desktop.py"], pathex=["."], binaries=binaries, datas=datas, hiddenimports=hidden,
             excludes=["matplotlib", "pandas", "scipy", "IPython", "pytest"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="MHMD", icon="MHMD.ico", console=False,
          version=None, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="MHMD")
