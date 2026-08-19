"""Mocked per CLAUDE.md convention - no real tesseract binary required to run
these in CI. Tesseract itself was verified working manually (see
docs/setup_tesseract.md)."""

from unittest.mock import patch

import numpy as np

from hungryhungry import ocr


def test_run_ocr_returns_both_passes_on_success(tmp_path):
    fake_pages = [np.zeros((10, 10, 3), dtype=np.uint8)]

    with patch.object(ocr, "_load_pages_as_cv2_images", return_value=fake_pages), patch.object(
        ocr.pytesseract, "image_to_string", side_effect=["pass1 text", "pass2 text"]
    ):
        result = ocr.run_ocr(tmp_path / "receipt.jpg")

    assert result["ocr_text_pass1"] == "pass1 text"
    assert result["ocr_text_pass2"] == "pass2 text"
    assert result["ocr_pass1_method"] == "grayscale"
    assert result["ocr_pass2_method"] == "denoised_adaptive_threshold"


def test_run_ocr_survives_one_pass_failing(tmp_path):
    fake_pages = [np.zeros((10, 10, 3), dtype=np.uint8)]

    with patch.object(ocr, "_load_pages_as_cv2_images", return_value=fake_pages), patch.object(
        ocr.pytesseract,
        "image_to_string",
        side_effect=[Exception("tesseract choked"), "pass2 text"],
    ):
        result = ocr.run_ocr(tmp_path / "receipt.jpg")

    assert result["ocr_text_pass1"] is None
    assert result["ocr_text_pass2"] == "pass2 text"


def test_run_ocr_returns_empty_result_when_file_cannot_be_loaded(tmp_path):
    with patch.object(ocr, "_load_pages_as_cv2_images", side_effect=Exception("bad file")):
        result = ocr.run_ocr(tmp_path / "corrupt.jpg")

    assert result["ocr_text_pass1"] is None
    assert result["ocr_text_pass2"] is None


def test_run_ocr_concatenates_multipage_pdf_text(tmp_path):
    fake_pages = [np.zeros((10, 10, 3), dtype=np.uint8), np.zeros((10, 10, 3), dtype=np.uint8)]

    with patch.object(ocr, "_load_pages_as_cv2_images", return_value=fake_pages), patch.object(
        ocr.pytesseract,
        "image_to_string",
        side_effect=["page1 pass1", "page2 pass1", "page1 pass2", "page2 pass2"],
    ):
        result = ocr.run_ocr(tmp_path / "invoice.pdf")

    assert "page1 pass1" in result["ocr_text_pass1"]
    assert "page2 pass1" in result["ocr_text_pass1"]
    assert "page1 pass2" in result["ocr_text_pass2"]
    assert "page2 pass2" in result["ocr_text_pass2"]


def test_preprocess_pass1_converts_to_grayscale():
    color_image = np.zeros((10, 10, 3), dtype=np.uint8)
    result = ocr._preprocess_pass1(color_image)

    assert result.shape == (10, 10)  # grayscale has no channel dimension


def test_preprocess_pass2_produces_binary_image():
    color_image = np.full((20, 20, 3), 128, dtype=np.uint8)
    result = ocr._preprocess_pass2(color_image)

    assert result.shape == (20, 20)
    assert set(np.unique(result)).issubset({0, 255})  # adaptive threshold output


def test_load_pages_as_cv2_images_renders_real_pdf(tmp_path):
    """Real (non-mocked) check that PyMuPDF can actually open and rasterize
    a PDF - a minimal valid single-page PDF, not a receipt, just enough to
    prove the render path works end-to-end."""
    import pymupdf as fitz

    pdf_path = tmp_path / "test.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Hello Receipt")
    doc.save(pdf_path)
    doc.close()

    pages = ocr._load_pages_as_cv2_images(pdf_path)

    assert len(pages) == 1
    assert pages[0].ndim == 3  # a real BGR image array, not empty
