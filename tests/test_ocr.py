"""Mocked per CLAUDE.md convention - no real tesseract binary required to run
these in CI. Tesseract itself was verified working manually (see
docs/setup_tesseract.md)."""

from pathlib import Path
from unittest.mock import patch

import numpy as np

from hungryhungry import ocr


def test_run_ocr_returns_both_passes_on_success(tmp_path):
    fake_image = np.zeros((10, 10, 3), dtype=np.uint8)

    with patch.object(ocr, "_load_as_cv2_image", return_value=fake_image), patch.object(
        ocr.pytesseract, "image_to_string", side_effect=["pass1 text", "pass2 text"]
    ):
        result = ocr.run_ocr(tmp_path / "receipt.jpg")

    assert result["ocr_text_pass1"] == "pass1 text"
    assert result["ocr_text_pass2"] == "pass2 text"
    assert result["ocr_pass1_method"] == "grayscale"
    assert result["ocr_pass2_method"] == "denoised_adaptive_threshold"


def test_run_ocr_survives_one_pass_failing(tmp_path):
    fake_image = np.zeros((10, 10, 3), dtype=np.uint8)

    with patch.object(ocr, "_load_as_cv2_image", return_value=fake_image), patch.object(
        ocr.pytesseract,
        "image_to_string",
        side_effect=[Exception("tesseract choked"), "pass2 text"],
    ):
        result = ocr.run_ocr(tmp_path / "receipt.jpg")

    assert result["ocr_text_pass1"] is None
    assert result["ocr_text_pass2"] == "pass2 text"


def test_run_ocr_returns_empty_result_when_image_cannot_be_loaded(tmp_path):
    with patch.object(ocr, "_load_as_cv2_image", side_effect=Exception("bad file")):
        result = ocr.run_ocr(tmp_path / "corrupt.jpg")

    assert result["ocr_text_pass1"] is None
    assert result["ocr_text_pass2"] is None


def test_preprocess_pass1_converts_to_grayscale():
    import cv2

    color_image = np.zeros((10, 10, 3), dtype=np.uint8)
    result = ocr._preprocess_pass1(color_image)

    assert result.shape == (10, 10)  # grayscale has no channel dimension


def test_preprocess_pass2_produces_binary_image():
    color_image = np.full((20, 20, 3), 128, dtype=np.uint8)
    result = ocr._preprocess_pass2(color_image)

    assert result.shape == (20, 20)
    assert set(np.unique(result)).issubset({0, 255})  # adaptive threshold output
