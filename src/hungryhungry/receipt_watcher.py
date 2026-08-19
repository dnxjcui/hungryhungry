"""Watches the HFS upload folder and registers new receipt images in the DB.

Runs continuously whenever the machine is awake (Startup-folder shortcut or
an "at logon" scheduled task - see docs/setup_hfs_tailscale.md), independent
of the nightly sleep/wake batch cycle.

Deliberately COPIES files into data/receipts/ rather than moving or deleting
them from the HFS folder - per CLAUDE.md rule 2, this app never removes
anything from the user's upload inbox.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from datetime import datetime
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from hungryhungry import config
from hungryhungry.db import db_setup
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

RECEIPT_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".pdf"}
STABILITY_CHECK_INTERVAL_SECONDS = 1.0
STABILITY_CHECKS_REQUIRED = 3
RECONCILIATION_SWEEP_INTERVAL_SECONDS = 300


def _is_supported_receipt_file(path: Path) -> bool:
    return path.suffix.lower() in RECEIPT_EXTENSIONS


def _wait_until_stable(path: Path) -> bool:
    """Polls file size until it stops changing, guarding against reading a
    file HFS hasn't finished writing yet. Returns False if the file
    disappeared before stabilizing."""
    last_size = -1
    stable_count = 0
    while stable_count < STABILITY_CHECKS_REQUIRED:
        if not path.exists():
            return False
        size = path.stat().st_size
        if size == last_size:
            stable_count += 1
        else:
            stable_count = 0
            last_size = size
        time.sleep(STABILITY_CHECK_INTERVAL_SECONDS)
    return True


def _pick_dest_path(original_name: str) -> Path:
    """Date-prefixed random hash, NOT the original filename - receipt images
    often carry personal metadata/context in their original name (e.g. a
    phone's auto-generated name, or something a user typed), and per
    explicit request, uploaded receipts should never retain it."""
    config.RECEIPTS_DATA_DIR.mkdir(parents=True, exist_ok=True)
    date_prefix = datetime.now().strftime("%Y%m%d")
    suffix = Path(original_name).suffix.lower()
    dest_path = config.RECEIPTS_DATA_DIR / f"{date_prefix}_{uuid.uuid4().hex}{suffix}"
    while dest_path.exists():  # practically never collides, but stay safe
        dest_path = config.RECEIPTS_DATA_DIR / f"{date_prefix}_{uuid.uuid4().hex}{suffix}"
    return dest_path


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _insert_receipt_row(dest_path: Path, date: str, date_source: str, source_hash: str) -> int:
    with db_setup.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO receipts (image_path, date, date_source, source_hash) "
            "VALUES (?, ?, ?, ?)",
            (str(dest_path), date, date_source, source_hash),
        )
        conn.commit()
        return cursor.lastrowid


def register_receipt_bytes(original_filename: str, data: bytes) -> int:
    """Used by the Streamlit manual upload button (pages/4_Receipts.py). The
    bytes are already fully in hand, so - unlike register_receipt() below,
    used for files arriving via HFS - there's no need to wait for a stable
    file size."""
    if not _is_supported_receipt_file(Path(original_filename)):
        raise ValueError(f"Not a supported receipt file type: {original_filename}")

    dest_path = _pick_dest_path(original_filename)
    dest_path.write_bytes(data)
    receipt_id = _insert_receipt_row(
        dest_path, datetime.now().date().isoformat(), "user", _hash_bytes(data)
    )
    logger.info(f"Registered manually uploaded receipt {receipt_id}: {dest_path}")
    return receipt_id


def register_receipt(source_path: Path) -> int | None:
    """Copies source_path into data/receipts/ and inserts a receipts row.
    Returns the new receipt id, or None if it was already registered
    (matched by content hash) or the source disappeared."""
    if not _is_supported_receipt_file(source_path):
        return None
    if not _wait_until_stable(source_path):
        logger.warning(f"{source_path} disappeared before stabilizing, skipping")
        return None

    source_bytes = source_path.read_bytes()
    dest_path = _pick_dest_path(source_path.name)
    dest_path.write_bytes(source_bytes)  # not shutil.copy2 - avoids preserving original metadata

    file_mtime = datetime.fromtimestamp(source_path.stat().st_mtime).date().isoformat()
    receipt_id = _insert_receipt_row(dest_path, file_mtime, "file_mtime", _hash_bytes(source_bytes))

    logger.info(f"Registered receipt {receipt_id}: {source_path.name} -> {dest_path}")
    return receipt_id


def _already_registered(source_path: Path) -> bool:
    """Checks by content hash, not filename - filenames are anonymized on
    copy (see _pick_dest_path), so a filename-based check can never match."""
    source_hash = _hash_bytes(source_path.read_bytes())
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM receipts WHERE source_hash = ?", (source_hash,)
        ).fetchone()
    return row is not None


class ReceiptHandler(FileSystemEventHandler):
    def on_created(self, event):
        if event.is_directory:
            return
        register_receipt(Path(event.src_path))


def reconciliation_sweep(watch_folder: Path) -> None:
    """Catches any files whose creation event was missed (e.g. around a
    sleep/wake boundary)."""
    for path in watch_folder.iterdir():
        if path.is_file() and _is_supported_receipt_file(path) and not _already_registered(path):
            logger.info(f"Reconciliation sweep found unregistered file: {path.name}")
            register_receipt(path)


def run() -> None:
    if not config.RECEIPTS_WATCH_FOLDER:
        raise RuntimeError(
            "RECEIPTS_WATCH_FOLDER is not set in .env - see docs/setup_hfs_tailscale.md"
        )
    watch_folder = Path(config.RECEIPTS_WATCH_FOLDER)
    watch_folder.mkdir(parents=True, exist_ok=True)

    observer = Observer()
    observer.schedule(ReceiptHandler(), str(watch_folder), recursive=False)
    observer.start()
    logger.info(f"Watching {watch_folder} for new receipts")

    try:
        last_sweep = time.monotonic()
        while True:
            time.sleep(1)
            if time.monotonic() - last_sweep >= RECONCILIATION_SWEEP_INTERVAL_SECONDS:
                reconciliation_sweep(watch_folder)
                last_sweep = time.monotonic()
    except KeyboardInterrupt:
        observer.stop()
    observer.join()


if __name__ == "__main__":
    run()
