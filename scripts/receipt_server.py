"""Lightweight always-on receipt upload server.

Runs on port 8766, accepts receipt images/PDFs via POST /upload with
API-key auth. Uploaded files land in data/receipts/pending/ and get
processed on the next "Categorize Now" run.

Start at login via Task Scheduler or a Startup-folder shortcut:
  %USERPROFILE%\miniforge3\envs\hungryhungry\python.exe scripts/receipt_server.py

Auth: set HFS_API_KEY in .env to any random string. Clients send it as
the X-API-Key header. Without a key configured, the server refuses to start.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fastapi import FastAPI, File, Header, UploadFile
from fastapi.responses import JSONResponse

from hungryhungry import config, receipt_watcher
from hungryhungry.logging_setup import get_logger

logger = get_logger("receipt_server")

API_KEY = config._get("HFS_API_KEY", "")
PORT = int(config._get("HFS_PORT", "8766"))

if not API_KEY:
    print("ERROR: HFS_API_KEY not set in .env — refusing to start without auth.")
    sys.exit(1)

app = FastAPI(title="HungryHungry Receipt Upload", docs_url=None, redoc_url=None)


@app.post("/upload")
async def upload(
    file: UploadFile = File(...),
    x_api_key: str = Header(""),
):
    if x_api_key != API_KEY:
        return JSONResponse(status_code=401, content={"error": "Invalid API key"})

    data = await file.read()
    filename = file.filename or "receipt"
    try:
        receipt_id = receipt_watcher.register_receipt_bytes(filename, data)
    except ValueError as exc:
        return JSONResponse(status_code=409, content={"error": str(exc)})

    logger.info("Receipt %d uploaded via HFS: %s (%d bytes)", receipt_id, filename, len(data))
    return {"receipt_id": receipt_id, "status": "pending"}


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    logger.info("Starting receipt upload server on port %d", PORT)
    uvicorn.run(app, host="0.0.0.0", port=PORT)
