"""Dual-pass OCR for receipt images and PDFs.

Runs pytesseract twice per file with different preprocessing so
process_llm.py can later detect per-item price discrepancies between the two
passes. HEIC photos (default iPhone camera format) are handled transparently
via pillow-heif - PIL can open them like any other format once the opener is
registered. PDFs (e.g. an Amazon order invoice exported digitally) are
rendered to page images via PyMuPDF first, then OCR'd the same way; a
multi-page PDF's pages are concatenated into one text blob per pass.
"""

from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np
import pymupdf as fitz  # "pymupdf" is the current import name; "fitz" is deprecated
import pytesseract
from PIL import Image
from pillow_heif import register_heif_opener

from hungryhungry import config
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

register_heif_opener()
pytesseract.pytesseract.tesseract_cmd = config.TESSERACT_CMD_PATH

# tesseract can't find its own language data without this - conda-forge's
# tesseract package normally sets it via an activation hook, but that hook
# never runs when the conda env's python.exe is invoked directly by full
# path (which every launcher/scheduled task in this project does, to avoid
# `conda run`'s Windows temp-file race - see docs/decisions.md). Confirmed
# the hard way: OCR failed with "Could not initialize tesseract" despite
# the binary itself being found and working moments earlier in the same
# session, purely because of how the process happened to be launched.
_TESSDATA_DIR = Path(config.TESSERACT_CMD_PATH).parents[2] / "share" / "tessdata"
if _TESSDATA_DIR.exists():
    os.environ.setdefault("TESSDATA_PREFIX", str(_TESSDATA_DIR))
else:
    logger.warning(
        f"Expected tessdata at {_TESSDATA_DIR} but it doesn't exist - OCR may fail "
        "with 'Could not initialize tesseract' unless TESSDATA_PREFIX is already set."
    )

PASS1_METHOD = "grayscale"
PASS2_METHOD = "denoised_adaptive_threshold"

PDF_RENDER_DPI = 200


def _pil_to_cv2(img: Image.Image) -> np.ndarray:
    rgb = img.convert("RGB")
    return cv2.cvtColor(np.array(rgb), cv2.COLOR_RGB2BGR)


def _load_pages_as_cv2_images(path: Path) -> list[np.ndarray]:
    """Returns one image per page - a single-element list for a normal
    image file (incl. HEIC), one element per page for a PDF."""
    if path.suffix.lower() == ".pdf":
        pages = []
        with fitz.open(path) as doc:
            zoom = PDF_RENDER_DPI / 72  # PDF points are 72/inch
            matrix = fitz.Matrix(zoom, zoom)
            for page in doc:
                pixmap = page.get_pixmap(matrix=matrix)
                img = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                pages.append(_pil_to_cv2(img))
        return pages

    with Image.open(path) as img:
        return [_pil_to_cv2(img)]


def _preprocess_pass1(image: np.ndarray) -> np.ndarray:
    """Minimal preprocessing: plain grayscale."""
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def _preprocess_pass2(image: np.ndarray) -> np.ndarray:
    """Heavier preprocessing: denoise + adaptive threshold, to give the two
    passes a genuinely different shot at the same image rather than two
    near-identical reads."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    denoised = cv2.fastNlMeansDenoising(gray, h=10)
    return cv2.adaptiveThreshold(
        denoised, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 11
    )


def run_ocr(image_path: Path) -> dict:
    """Returns a dict with ocr_text_pass1/2 and ocr_pass1/2_method, matching
    the `receipts` table columns. Each pass is independently try/excepted so
    one preprocessing pipeline failing doesn't lose the other pass's
    result. For a multi-page PDF, each pass's text is the pages'
    text concatenated in order, separated by a form-feed marker."""
    result = {
        "ocr_text_pass1": None,
        "ocr_text_pass2": None,
        "ocr_pass1_method": PASS1_METHOD,
        "ocr_pass2_method": PASS2_METHOD,
    }

    try:
        pages = _load_pages_as_cv2_images(image_path)
    except Exception:
        logger.exception(f"Failed to load file for OCR: {image_path}")
        return result

    try:
        result["ocr_text_pass1"] = "\n\f\n".join(
            pytesseract.image_to_string(_preprocess_pass1(page)) for page in pages
        )
    except Exception:
        logger.exception(f"Pass 1 OCR failed for {image_path}")

    try:
        result["ocr_text_pass2"] = "\n\f\n".join(
            pytesseract.image_to_string(_preprocess_pass2(page)) for page in pages
        )
    except Exception:
        logger.exception(f"Pass 2 OCR failed for {image_path}")

    return result
