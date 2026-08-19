# Tesseract Setup

_Status: placeholder — to be completed in Phase 4 (OCR + receipt pipeline)._

## Planned outline

- Installing the Tesseract-OCR Windows binary (UB Mannheim build).
- Setting `TESSERACT_CMD_PATH` in `.env` to the installed `tesseract.exe` path.
- Verifying `pytesseract` can find the binary.
- Notes on the two preprocessing passes used for dual-pass OCR (raw grayscale
  vs. denoised/adaptive-threshold via OpenCV), and on `pillow-heif` handling
  HEIC photos from iPhone uploads before OCR runs.
