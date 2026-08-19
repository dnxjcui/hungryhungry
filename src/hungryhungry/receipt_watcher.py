"""Watches the HFS upload folder and registers new receipt images in the DB.

Runs continuously whenever the machine is awake (Startup-folder shortcut or
an "at logon" scheduled task - see docs/setup_hfs_tailscale.md), independent
of the nightly sleep/wake batch cycle.

Deliberately COPIES files into data/receipts/ rather than moving or deleting
them from the HFS folder - per CLAUDE.md rule 2, this app never removes
anything from the user's upload inbox.
"""

from __future__ import annotations

import shutil
import time
from datetime import datetime
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from hungryhungry import config
from hungryhungry.db import db_setup
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".heif"}
STABILITY_CHECK_INTERVAL_SECONDS = 1.0
STABILITY_CHECKS_REQUIRED = 3
RECONCILIATION_SWEEP_INTERVAL_SECONDS = 300


def _is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_EXTENSIONS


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
    config.RECEIPTS_DATA_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest_path = config.RECEIPTS_DATA_DIR / f"{timestamp}_{original_name}"
    while dest_path.exists():  # avoid collisions within the same second
        dest_path = dest_path.with_name(f"{dest_path.stem}_1{dest_path.suffix}")
    return dest_path


def _insert_receipt_row(dest_path: Path, date: str, date_source: str) -> int:
    with db_setup.get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO receipts (image_path, date, date_source) VALUES (?, ?, ?)",
            (str(dest_path), date, date_source),
        )
        conn.commit()
        return cursor.lastrowid


def register_receipt_bytes(original_filename: str, data: bytes) -> int:
    """Used by the Streamlit manual upload button (pages/4_Receipts.py). The
    bytes are already fully in hand, so - unlike register_receipt() below,
    used for files arriving via HFS - there's no need to wait for a stable
    file size."""
    if not _is_image(Path(original_filename)):
        raise ValueError(f"Not a supported image type: {original_filename}")

    dest_path = _pick_dest_path(original_filename)
    dest_path.write_bytes(data)
    receipt_id = _insert_receipt_row(dest_path, datetime.now().date().isoformat(), "user")
    logger.info(f"Registered manually uploaded receipt {receipt_id}: {dest_path}")
    return receipt_id


def register_receipt(source_path: Path) -> int | None:
    """Copies source_path into data/receipts/ and inserts a receipts row.
    Returns the new receipt id, or None if it was already registered
    (matched by destination path) or the source disappeared."""
    if not _is_image(source_path):
        return None
    if not _wait_until_stable(source_path):
        logger.warning(f"{source_path} disappeared before stabilizing, skipping")
        return None

    dest_path = _pick_dest_path(source_path.name)
    shutil.copy2(source_path, dest_path)

    file_mtime = datetime.fromtimestamp(source_path.stat().st_mtime).date().isoformat()
    receipt_id = _insert_receipt_row(dest_path, file_mtime, "file_mtime")

    logger.info(f"Registered receipt {receipt_id}: {source_path.name} -> {dest_path}")
    return receipt_id


def _already_registered(image_path: Path) -> bool:
    """Checks by matching the original filename against existing receipts'
    stored (copied) filenames, since the copy is renamed with a timestamp
    prefix but keeps the original name as a suffix."""
    with db_setup.get_connection() as conn:
        rows = conn.execute("SELECT image_path FROM receipts").fetchall()
    return any(Path(row["image_path"]).name.endswith(image_path.name) for row in rows)


class ReceiptHandler(FileSystemEventHandler):
    def on_created(self, event):
        if event.is_directory:
            return
        register_receipt(Path(event.src_path))


def reconciliation_sweep(watch_folder: Path) -> None:
    """Catches any files whose creation event was missed (e.g. around a
    sleep/wake boundary)."""
    for path in watch_folder.iterdir():
        if path.is_file() and _is_image(path) and not _already_registered(path):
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
