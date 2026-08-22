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
import shutil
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
    explicit request, uploaded receipts should never retain it. Every new
    upload lands in pending/ - move_to_processed() relocates it once
    process_llm.parse_receipts() finishes with it, so pending/ only ever
    holds what's actually left to process."""
    config.RECEIPTS_PENDING_DIR.mkdir(parents=True, exist_ok=True)
    date_prefix = datetime.now().strftime("%Y%m%d")
    suffix = Path(original_name).suffix.lower()
    dest_path = config.RECEIPTS_PENDING_DIR / f"{date_prefix}_{uuid.uuid4().hex}{suffix}"
    while dest_path.exists():  # practically never collides, but stay safe
        dest_path = config.RECEIPTS_PENDING_DIR / f"{date_prefix}_{uuid.uuid4().hex}{suffix}"
    return dest_path


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _find_existing_by_hash(source_hash: str) -> int | None:
    """An ACTIVE (not soft-removed) receipt already holding these exact
    bytes - checked before ever writing a new upload to disk, so a
    byte-for-byte re-upload (e.g. double-tapping "Save" on the same file)
    can't waste storage. A removed receipt's hash is not a match, so
    "Remove" + re-upload the same file is still possible."""
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM receipts WHERE source_hash = ? AND is_removed = 0",
            (source_hash,),
        ).fetchone()
    return row["id"] if row else None


def move_to_processed(conn, receipt_id: int, current_path: str) -> str:
    """Relocates a receipt's file from pending/ to processed/ once
    process_llm.parse_receipts() has finished with it, and updates
    receipts.image_path to match."""
    src = Path(current_path)
    config.RECEIPTS_PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    dest = config.RECEIPTS_PROCESSED_DIR / src.name
    if src == dest or (src.resolve() == dest.resolve()):
        return current_path
    if not src.exists():
        if dest.exists():
            conn.execute("UPDATE receipts SET image_path = ? WHERE id = ?", (str(dest), receipt_id))
            return str(dest)
        logger.warning(f"Receipt {receipt_id}'s file is missing, can't move to processed/: {src}")
        return current_path
    shutil.move(str(src), str(dest))
    conn.execute("UPDATE receipts SET image_path = ? WHERE id = ?", (str(dest), receipt_id))
    return str(dest)


def move_to_pending(conn, receipt_id: int, current_path: str) -> str:
    """The reverse of move_to_processed() - used by the Receipts page's
    "Reprocess" action to put a single receipt's file back in the
    processing queue without touching any other receipt."""
    src = Path(current_path)
    config.RECEIPTS_PENDING_DIR.mkdir(parents=True, exist_ok=True)
    dest = config.RECEIPTS_PENDING_DIR / src.name
    if src == dest or (src.resolve() == dest.resolve()):
        return current_path
    if not src.exists():
        if dest.exists():
            conn.execute("UPDATE receipts SET image_path = ? WHERE id = ?", (str(dest), receipt_id))
            return str(dest)
        logger.warning(f"Receipt {receipt_id}'s file is missing, can't move to pending/: {src}")
        return current_path
    shutil.move(str(src), str(dest))
    conn.execute("UPDATE receipts SET image_path = ? WHERE id = ?", (str(dest), receipt_id))
    return str(dest)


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
    file size. Raises ValueError (without writing anything to disk) if these
    exact bytes already belong to an active receipt - the actual fix for
    duplicate-upload storage waste, since the file is rejected before it
    ever touches disk rather than being cleaned up after the fact."""
    if not _is_supported_receipt_file(Path(original_filename)):
        raise ValueError(f"Not a supported receipt file type: {original_filename}")

    source_hash = _hash_bytes(data)
    existing_id = _find_existing_by_hash(source_hash)
    if existing_id is not None:
        raise ValueError(f"Already uploaded as receipt #{existing_id} - this exact file was skipped")

    dest_path = _pick_dest_path(original_filename)
    dest_path.write_bytes(data)
    receipt_id = _insert_receipt_row(
        dest_path, datetime.now().date().isoformat(), "user", source_hash
    )
    logger.info(f"Registered manually uploaded receipt {receipt_id}: {dest_path}")
    return receipt_id


def register_receipt(source_path: Path) -> int | None:
    """Copies source_path into data/receipts/pending/ and inserts a receipts
    row. Returns the new receipt id, or None if it's a supported file type
    but already registered (matched by content hash against an active
    receipt), the source disappeared, or it's not a supported file type."""
    if not _is_supported_receipt_file(source_path):
        return None
    if not _wait_until_stable(source_path):
        logger.warning(f"{source_path} disappeared before stabilizing, skipping")
        return None

    source_bytes = source_path.read_bytes()
    source_hash = _hash_bytes(source_bytes)
    existing_id = _find_existing_by_hash(source_hash)
    if existing_id is not None:
        logger.info(f"{source_path.name} matches active receipt #{existing_id} by content hash, skipping")
        return None

    dest_path = _pick_dest_path(source_path.name)
    dest_path.write_bytes(source_bytes)  # not shutil.copy2 - avoids preserving original metadata

    file_mtime = datetime.fromtimestamp(source_path.stat().st_mtime).date().isoformat()
    receipt_id = _insert_receipt_row(dest_path, file_mtime, "file_mtime", source_hash)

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


def remove_receipt(receipt_id: int) -> None:
    """Soft-deletes a receipt (never hard-delete, per CLAUDE.md) - the row
    and its file both stay in place, just excluded from every future OCR/
    parse/match/analytics pass (see the is_removed filters throughout).
    Unlinks it from any transaction it was matched to, so that transaction's
    spend falls back to its own category instead of pointing at a receipt
    that's no longer counted."""
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE receipts SET is_removed = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (receipt_id,),
        )
        conn.execute(
            "UPDATE transactions SET matched_receipt_id = NULL, updated_at = CURRENT_TIMESTAMP "
            "WHERE matched_receipt_id = ?",
            (receipt_id,),
        )
        conn.commit()


def reprocess_receipt(receipt_id: int) -> None:
    """Resets a single already-processed receipt back to its pre-OCR state
    and moves its file back into pending/ - lets one receipt be redone (e.g.
    after fixing a categorization bug) without re-running OCR/LLM on
    anything else, which is the whole point of the pending/processed folder
    split. Its parsed items are deleted (regenerable output, not source
    data - the underlying file is untouched) and any transaction match is
    cleared so matching.match_all_pending() re-evaluates it fresh next run."""
    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT image_path FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
        if row is None:
            raise ValueError(f"No receipt with id={receipt_id}")

        conn.execute("DELETE FROM receipt_items WHERE receipt_id = ?", (receipt_id,))
        conn.execute(
            "UPDATE transactions SET matched_receipt_id = NULL, updated_at = CURRENT_TIMESTAMP "
            "WHERE matched_receipt_id = ?",
            (receipt_id,),
        )
        conn.execute(
            "UPDATE receipts SET ocr_text_pass1=NULL, ocr_text_pass2=NULL, ocr_pass1_method=NULL, "
            "ocr_pass2_method=NULL, ocr_completed_at=NULL, llm_processed=0, llm_processed_at=NULL, "
            "llm_merchant_name=NULL, llm_receipt_total=NULL, llm_raw_response=NULL, "
            "has_discrepancy=0, needs_review=0, match_status='unmatched', match_confidence=NULL, "
            "duplicate_of_receipt_id=NULL, is_removed=0, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (receipt_id,),
        )
        move_to_pending(conn, receipt_id, row["image_path"])
        conn.commit()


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
