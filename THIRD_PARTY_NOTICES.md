# Third-party notices

MHMD PDF is distributed under AGPL-3.0 (see `LICENSE`). It uses or bundles the components below, each under its own license.

| Component | Use | License |
|---|---|---|
| PyMuPDF / MuPDF (Artifex) | PDF reading and writing | AGPL-3.0 (also sold commercially by Artifex) |
| pypdfium2 / PDFium | PDF text and rendering | BSD-3-Clause, Apache-2.0 and dependency licenses |
| Tesseract OCR | Scan reading | Apache-2.0 (`TESSERACT_LICENSE.txt`) |
| tessdata_best (ara, eng) | OCR models | Apache-2.0 (`tessdata/LICENSE`) |
| Waraqa (iEasyBooks) | Second word reader | Apache-2.0 (`waraqa_lite/LICENSE`, `waraqa_lite/NOTICE`) |
| wordfreq Arabic word list | Spelling correction data (`lexicon_ara.tsv.gz`) | CC BY-SA 4.0 |
| ONNX Runtime | Runs the Waraqa model | MIT |
| OpenCV | Image processing | Apache-2.0 and dependency licenses |
| NumPy | Numerics | BSD-3-Clause and others |
| Pillow | Images | MIT-CMU |
| python-docx, openpyxl | Word and Excel files | MIT |
| fontTools | Font tables | MIT |
| uharfbuzz / HarfBuzz | Text shaping | Apache-2.0 / Old MIT |
| freetype-py / FreeType | Glyph rendering | BSD / FreeType License |
| pywebview | Program window | BSD-3-Clause |
| Python | Runtime | PSF License |
| PyInstaller | Packaging | GPL-2.0 with bootloader exception |

`lexicon_ara.tsv.gz` is derived from [wordfreq](https://github.com/rspeer/wordfreq) by Robyn Speer, with the format changed, and stays under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).

The Windows build of Tesseract comes from UB Mannheim and includes its own dependencies (Leptonica, libpng, libjpeg, libtiff, zlib and others) under their respective licenses.

