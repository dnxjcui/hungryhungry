# Tesseract Setup

## Install

Installed via conda-forge directly into the `hungryhungry` environment
(`environment.yml` includes `tesseract` alongside `pytesseract`) rather than
a separate Windows system installer — keeps the whole toolchain inside one
conda env. Verified working: `tesseract 5.5.3`.

Binary location: `<conda envs dir>\hungryhungry\Library\bin\tesseract.exe`
(on this machine: `C:\Users\dnxjc\miniforge3\envs\hungryhungry\Library\bin\tesseract.exe`).
`TESSERACT_CMD_PATH` in `.env` is set to this path; `.env.example` documents
it as `C:\Users\<username>\miniforge3\envs\hungryhungry\Library\bin\tesseract.exe`
for other setups.

## Planned (Phase 4)

- `ocr.py`'s two preprocessing passes for dual-pass OCR (raw grayscale vs.
  denoised/adaptive-threshold via OpenCV).
- `pillow-heif` handling HEIC photos from iPhone uploads before OCR runs.
- Verifying `pytesseract.pytesseract.tesseract_cmd` picks up
  `config.TESSERACT_CMD_PATH` correctly.
