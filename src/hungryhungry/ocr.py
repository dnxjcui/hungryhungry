"""Dual-pass OCR for receipt images.

Runs pytesseract twice per image with different preprocessing so
process_llm.py can later detect per-item price discrepancies between the two
passes. HEIC photos (default iPhone camera format) are handled transparently
via pillow-heif - PIL can open them like any other format once the opener is
registered.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytesseract
from PIL import Image
from pillow_heif import register_heif_opener

from hungryhungry import config
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

register_heif_opener()
pytesseract.pytesseract.tesseract_cmd = config.TESSERACT_CMD_PATH

PASS1_METHOD = "grayscale"
PASS2_METHOD = "denoised_adaptive_threshold"


def _load_as_cv2_image(image_path: Path) -> np.ndarray:
    """Loads any PIL-supported image (incl. HEIC, once pillow-heif is
    registered) into an OpenCV BGR array."""
    with Image.open(image_path) as img:
        rgb = img.convert("RGB")
        return cv2.cvtColor(np.array(rgb), cv2.COLOR_RGB2BGR)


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
    one preprocessing pipeline failing doesn't lose the other pass's result."""
    result = {
        "ocr_text_pass1": None,
        "ocr_text_pass2": None,
        "ocr_pass1_method": PASS1_METHOD,
        "ocr_pass2_method": PASS2_METHOD,
    }

    try:
        image = _load_as_cv2_image(image_path)
    except Exception:
        logger.exception(f"Failed to load image for OCR: {image_path}")
        return result

    try:
        result["ocr_text_pass1"] = pytesseract.image_to_string(_preprocess_pass1(image))
    except Exception:
        logger.exception(f"Pass 1 OCR failed for {image_path}")

    try:
        result["ocr_text_pass2"] = pytesseract.image_to_string(_preprocess_pass2(image))
    except Exception:
        logger.exception(f"Pass 2 OCR failed for {image_path}")

    return result
