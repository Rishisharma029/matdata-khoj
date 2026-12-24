"""Configuration, paths, limits, and OCR tool detection."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Dict, Any

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("MATDATA_DATA_DIR", str(BASE_DIR / "data")))
UPLOADS_DIR = DATA_DIR / "uploads"
CACHE_DIR = DATA_DIR / "cache"
LOCAL_TESSDATA_DIR = DATA_DIR / "tessdata"
EXPORTS_DIR = DATA_DIR / "exports"
DB_PATH = DATA_DIR / "electoral_roll.db"
STATIC_DIR = BASE_DIR / "static"

MAX_PDFS = 30
MAX_PDF_SIZE_MB = 150
ALLOWED_EXTENSIONS = {".pdf"}

# Ensure runtime directories exist
for _d in (DATA_DIR, UPLOADS_DIR, CACHE_DIR, EXPORTS_DIR, LOCAL_TESSDATA_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def detect_tesseract() -> Dict[str, Any]:
    """Detect Tesseract OCR binary and Hindi ('hin') traineddata availability."""
    candidates = [
        os.environ.get("TESSERACT_CMD", ""),
        shutil.which("tesseract") or "",
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe"),
    ]
    exe = None
    for c in candidates:
        if c and Path(c).is_file():
            exe = str(Path(c))
            break

    if not exe:
        return {
            "available": False,
            "path": None,
            "tessdata_dir": None,
            "has_hindi": False,
            "has_english": False,
            "languages": [],
            "hint": "Run setup_ocr.ps1 to install Tesseract-OCR with Hindi (hin) language data for scanned PDFs.",
        }

    # Check system tessdata first, then app-local data/tessdata (no admin required!)
    sys_tessdata = Path(exe).parent / "tessdata"
    chosen_tessdata: str | None = None
    langs: list[str] = []

    if (LOCAL_TESSDATA_DIR / "hin.traineddata").is_file():
        chosen_tessdata = str(LOCAL_TESSDATA_DIR)
        langs = sorted(p.stem for p in LOCAL_TESSDATA_DIR.glob("*.traineddata"))
    elif sys_tessdata.is_dir():
        langs = sorted(p.stem for p in sys_tessdata.glob("*.traineddata"))

    return {
        "available": True,
        "path": exe,
        "tessdata_dir": chosen_tessdata,
        "has_hindi": "hin" in langs,
        "has_english": "eng" in langs,
        "languages": langs,
        "hint": None if "hin" in langs else "Tesseract found, but Hindi ('hin.traineddata') is missing. Run setup_ocr.ps1.",
    }
