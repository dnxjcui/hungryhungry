from pathlib import Path

import pytest

from hungryhungry import config, receipt_watcher
from hungryhungry.db import db_setup


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "RECEIPTS_DATA_DIR", tmp_path / "receipts_data")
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
    assert dest_path.name.endswith("receipt1.jpg")


def test_register_receipt_bytes_writes_file_and_inserts_row(isolated_env):
    receipt_id = receipt_watcher.register_receipt_bytes("upload.png", b"fake png bytes")

    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()

    assert row is not None
    assert row["date_source"] == "user"
    dest_path = Path(row["image_path"])
    assert dest_path.exists()
    assert dest_path.read_bytes() == b"fake png bytes"
    assert dest_path.name.endswith("upload.png")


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
        rows = conn.execute("SELECT image_path FROM receipts").fetchall()
    assert len(rows) == 1
    assert "missed_event.jpg" in rows[0]["image_path"]


def test_reconciliation_sweep_does_not_duplicate_already_registered_files(isolated_env):
    source = _write_image(isolated_env, "already_seen.jpg")
    receipt_watcher.register_receipt(source)

    receipt_watcher.reconciliation_sweep(isolated_env)  # should be a no-op

    with db_setup.get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM receipts").fetchone()["c"]
    assert count == 1
