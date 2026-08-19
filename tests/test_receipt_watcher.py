from pathlib import Path

import pytest

from hungryhungry import config, receipt_watcher
from hungryhungry.db import db_setup


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "RECEIPTS_DATA_DIR", tmp_path / "receipts_data")
    # RECEIPTS_PENDING_DIR/RECEIPTS_PROCESSED_DIR are computed once from
    # RECEIPTS_DATA_DIR at import time, not derived dynamically - patching
    # RECEIPTS_DATA_DIR alone wouldn't redirect them, so they need their own
    # monkeypatch too or tests would write into the real repo's data/ dir.
    monkeypatch.setattr(config, "RECEIPTS_PENDING_DIR", tmp_path / "receipts_data" / "pending")
    monkeypatch.setattr(config, "RECEIPTS_PROCESSED_DIR", tmp_path / "receipts_data" / "processed")
    # Speed up the stability-polling loop for tests.
    monkeypatch.setattr(receipt_watcher, "STABILITY_CHECK_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(receipt_watcher, "STABILITY_CHECKS_REQUIRED", 2)
    db_setup.init_db(config.DB_PATH)

    watch_folder = tmp_path / "hfs_inbox"
    watch_folder.mkdir()
    return watch_folder


def _write_image(folder: Path, name: str = "receipt1.jpg") -> Path:
    path = folder / name
    path.write_bytes(b"fake image bytes")
    return path


def test_register_receipt_copies_file_and_inserts_row(isolated_env):
    source = _write_image(isolated_env)

    receipt_id = receipt_watcher.register_receipt(source)

    assert receipt_id is not None
    assert source.exists()  # original is never deleted/moved

    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()

    assert row is not None
    dest_path = Path(row["image_path"])
    assert dest_path.exists()
    assert dest_path.read_bytes() == b"fake image bytes"
    assert dest_path.suffix == ".jpg"
    assert "receipt1" not in dest_path.name  # original filename is never retained
    assert row["source_hash"] == receipt_watcher._hash_bytes(b"fake image bytes")


def test_register_receipt_bytes_writes_file_and_inserts_row(isolated_env):
    receipt_id = receipt_watcher.register_receipt_bytes("upload.png", b"fake png bytes")

    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()

    assert row is not None
    assert row["date_source"] == "user"
    dest_path = Path(row["image_path"])
    assert dest_path.exists()
    assert dest_path.read_bytes() == b"fake png bytes"
    assert dest_path.suffix == ".png"
    assert "upload" not in dest_path.name  # original filename is never retained


def test_register_receipt_bytes_rejects_non_image_filenames(isolated_env):
    with pytest.raises(ValueError):
        receipt_watcher.register_receipt_bytes("notes.txt", b"not an image")


def test_register_receipt_ignores_non_image_files(isolated_env):
    source = isolated_env / "notes.txt"
    source.write_text("not an image")

    receipt_id = receipt_watcher.register_receipt(source)

    assert receipt_id is None
    with db_setup.get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM receipts").fetchone()["c"]
    assert count == 0


def test_reconciliation_sweep_picks_up_unregistered_files(isolated_env):
    _write_image(isolated_env, "missed_event.jpg")

    receipt_watcher.reconciliation_sweep(isolated_env)

    with db_setup.get_connection() as conn:
        rows = conn.execute("SELECT image_path, source_hash FROM receipts").fetchall()
    assert len(rows) == 1
    assert rows[0]["source_hash"] == receipt_watcher._hash_bytes(b"fake image bytes")


def test_reconciliation_sweep_does_not_duplicate_already_registered_files(isolated_env):
    source = _write_image(isolated_env, "already_seen.jpg")
    receipt_watcher.register_receipt(source)

    receipt_watcher.reconciliation_sweep(isolated_env)  # should be a no-op

    with db_setup.get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM receipts").fetchone()["c"]
    assert count == 1


def test_already_registered_matches_by_content_not_filename(isolated_env):
    """The bug this guards against: dest filenames are anonymized random
    hashes (not the original name), so a filename-based dedup check can
    never match - only content hash can tell "this exact file was already
    copied in" apart from "this is a new file that happens to share a
    name"."""
    source = _write_image(isolated_env, "photo.jpg")
    receipt_watcher.register_receipt(source)

    # A second file with a totally different name but identical bytes.
    duplicate = isolated_env / "IMG_9999.jpg"
    duplicate.write_bytes(b"fake image bytes")

    assert receipt_watcher._already_registered(duplicate) is True


def test_pdf_is_a_supported_receipt_file(isolated_env):
    pdf_path = isolated_env / "invoice.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake pdf bytes")

    receipt_id = receipt_watcher.register_receipt(pdf_path)

    assert receipt_id is not None
    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT image_path FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    assert Path(row["image_path"]).suffix == ".pdf"


def test_new_upload_lands_in_pending_dir(isolated_env):
    receipt_id = receipt_watcher.register_receipt_bytes("a.jpg", b"bytes")

    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT image_path FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    assert Path(row["image_path"]).parent == config.RECEIPTS_PENDING_DIR


def test_register_receipt_bytes_rejects_exact_duplicate_without_writing_to_disk(isolated_env):
    receipt_watcher.register_receipt_bytes("a.jpg", b"same bytes")
    before = list(config.RECEIPTS_PENDING_DIR.iterdir())

    with pytest.raises(ValueError):
        receipt_watcher.register_receipt_bytes("b.jpg", b"same bytes")  # different name, same content

    after = list(config.RECEIPTS_PENDING_DIR.iterdir())
    assert before == after  # nothing new written to disk
    with db_setup.get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM receipts").fetchone()["c"]
    assert count == 1


def test_register_receipt_skips_exact_duplicate_without_writing_to_disk(isolated_env):
    source = _write_image(isolated_env, "photo.jpg")
    receipt_watcher.register_receipt(source)
    before = list(config.RECEIPTS_PENDING_DIR.iterdir())

    duplicate = isolated_env / "IMG_9999.jpg"
    duplicate.write_bytes(b"fake image bytes")
    result = receipt_watcher.register_receipt(duplicate)

    assert result is None
    after = list(config.RECEIPTS_PENDING_DIR.iterdir())
    assert before == after
    with db_setup.get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM receipts").fetchone()["c"]
    assert count == 1


def test_removed_receipt_can_be_reuploaded_despite_matching_hash(isolated_env):
    receipt_id = receipt_watcher.register_receipt_bytes("a.jpg", b"same bytes")
    receipt_watcher.remove_receipt(receipt_id)

    second_id = receipt_watcher.register_receipt_bytes("b.jpg", b"same bytes")

    assert second_id is not None
    assert second_id != receipt_id


def test_move_to_processed_relocates_file_and_updates_image_path(isolated_env):
    receipt_id = receipt_watcher.register_receipt_bytes("a.jpg", b"bytes")
    with db_setup.get_connection() as conn:
        original_path = conn.execute(
            "SELECT image_path FROM receipts WHERE id = ?", (receipt_id,)
        ).fetchone()["image_path"]

        new_path = receipt_watcher.move_to_processed(conn, receipt_id, original_path)
        conn.commit()

    assert not Path(original_path).exists()
    assert Path(new_path).exists()
    assert Path(new_path).parent == config.RECEIPTS_PROCESSED_DIR
    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT image_path FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    assert row["image_path"] == new_path


def test_remove_receipt_soft_deletes_and_unlinks_matched_transaction(isolated_env):
    receipt_id = receipt_watcher.register_receipt_bytes("a.jpg", b"bytes")
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, matched_receipt_id) "
            "VALUES (1, '2026-08-15', 'Test', 10.0, ?)",
            (receipt_id,),
        )
        conn.commit()

    receipt_watcher.remove_receipt(receipt_id)

    with db_setup.get_connection() as conn:
        receipt = conn.execute("SELECT is_removed FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
        txn = conn.execute("SELECT matched_receipt_id FROM transactions").fetchone()
    assert receipt["is_removed"] == 1
    assert txn["matched_receipt_id"] is None
    # File and row are never deleted - the whole point of soft-delete.
    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT image_path FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
    assert Path(row["image_path"]).exists()


def test_reprocess_receipt_resets_state_and_moves_file_back_to_pending(isolated_env):
    receipt_id = receipt_watcher.register_receipt_bytes("a.jpg", b"bytes")
    with db_setup.get_connection() as conn:
        original_path = conn.execute(
            "SELECT image_path FROM receipts WHERE id = ?", (receipt_id,)
        ).fetchone()["image_path"]
        receipt_watcher.move_to_processed(conn, receipt_id, original_path)
        conn.execute(
            "UPDATE receipts SET llm_processed=1, llm_merchant_name='Costco', "
            "llm_receipt_total=50.0, match_status='matched' WHERE id=?",
            (receipt_id,),
        )
        conn.execute(
            "INSERT INTO receipt_items (receipt_id, item_name) VALUES (?, 'Widget')",
            (receipt_id,),
        )
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, matched_receipt_id) "
            "VALUES (1, '2026-08-15', 'Test', 10.0, ?)",
            (receipt_id,),
        )
        conn.commit()

    receipt_watcher.reprocess_receipt(receipt_id)

    with db_setup.get_connection() as conn:
        receipt = conn.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
        items = conn.execute("SELECT * FROM receipt_items WHERE receipt_id = ?", (receipt_id,)).fetchall()
        txn = conn.execute("SELECT matched_receipt_id FROM transactions").fetchone()

    assert receipt["llm_processed"] == 0
    assert receipt["llm_merchant_name"] is None
    assert receipt["match_status"] == "unmatched"
    assert items == []
    assert txn["matched_receipt_id"] is None
    assert Path(receipt["image_path"]).parent == config.RECEIPTS_PENDING_DIR
    assert Path(receipt["image_path"]).exists()
