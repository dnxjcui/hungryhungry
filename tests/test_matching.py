import pytest

from hungryhungry import config, matching
from hungryhungry.db import db_setup
from hungryhungry.db.db_setup import force_init_db


@pytest.fixture
def db_with_account(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    force_init_db(config.DB_PATH)
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.commit()
    return tmp_path


def _insert_transaction(conn, date, amount, raw_name, normalized=None):
    cur = conn.execute(
        "INSERT INTO transactions (account_id, date, raw_name, amount, llm_normalized_merchant) "
        "VALUES (1, ?, ?, ?, ?)",
        (date, raw_name, amount, normalized),
    )
    return cur.lastrowid


def _insert_receipt(conn, date, total, merchant):
    import uuid

    cur = conn.execute(
        "INSERT INTO receipts (image_path, date, llm_processed, llm_receipt_total, "
        "llm_merchant_name) VALUES (?, ?, 1, ?, ?)",
        (f"/receipts/{date}-{uuid.uuid4().hex}.jpg", date, total, merchant),
    )
    return cur.lastrowid


def test_match_receipt_links_clear_winner(db_with_account):
    with db_setup.get_connection() as conn:
        txn_id = _insert_transaction(conn, "2026-08-15", 42.17, "TRADER JOES #123", "Trader Joe's")
        receipt_id = _insert_receipt(conn, "2026-08-15", 42.17, "Trader Joe's")
        conn.commit()

        result = matching.match_receipt(conn, receipt_id)
        conn.commit()

        txn = conn.execute("SELECT * FROM transactions WHERE id = ?", (txn_id,)).fetchone()
        receipt = conn.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()

    assert result == "matched"
    assert txn["matched_receipt_id"] == receipt_id
    assert receipt["match_status"] == "matched"
    assert receipt["needs_review"] == 0


def test_match_receipt_no_candidates_in_range(db_with_account):
    with db_setup.get_connection() as conn:
        _insert_transaction(conn, "2026-01-01", 42.17, "TRADER JOES", "Trader Joe's")  # far away
        receipt_id = _insert_receipt(conn, "2026-08-15", 42.17, "Trader Joe's")
        conn.commit()

        result = matching.match_receipt(conn, receipt_id)

    assert result == "no_candidates"


def test_match_receipt_amount_outside_tolerance_is_no_candidate(db_with_account):
    with db_setup.get_connection() as conn:
        _insert_transaction(conn, "2026-08-15", 55.00, "TRADER JOES", "Trader Joe's")
        receipt_id = _insert_receipt(conn, "2026-08-15", 42.17, "Trader Joe's")
        conn.commit()

        result = matching.match_receipt(conn, receipt_id)

    assert result == "no_candidates"


def test_match_receipt_ambiguous_when_two_close_candidates(db_with_account):
    with db_setup.get_connection() as conn:
        # Two transactions with the same amount and very similar merchant
        # similarity to the receipt - neither should win outright.
        _insert_transaction(conn, "2026-08-15", 42.17, "STORE A", "Store")
        _insert_transaction(conn, "2026-08-16", 42.17, "STORE B", "Store")
        receipt_id = _insert_receipt(conn, "2026-08-15", 42.17, "Store")
        conn.commit()

        result = matching.match_receipt(conn, receipt_id)
        conn.commit()

        receipt = conn.execute("SELECT * FROM receipts WHERE id = ?", (receipt_id,)).fetchone()

    assert result == "ambiguous"
    assert receipt["needs_review"] == 1
    assert receipt["match_status"] == "unmatched"


def test_match_receipt_does_not_relink_already_matched_transaction(db_with_account):
    with db_setup.get_connection() as conn:
        txn_id = _insert_transaction(conn, "2026-08-15", 42.17, "TRADER JOES", "Trader Joe's")
        receipt1_id = _insert_receipt(conn, "2026-08-15", 42.17, "Trader Joe's")
        receipt2_id = _insert_receipt(conn, "2026-08-15", 42.17, "Trader Joe's")
        conn.commit()

        matching.match_receipt(conn, receipt1_id)
        conn.commit()
        result2 = matching.match_receipt(conn, receipt2_id)
        conn.commit()

        txn = conn.execute("SELECT * FROM transactions WHERE id = ?", (txn_id,)).fetchone()

    assert result2 == "no_candidates"  # txn already claimed by receipt1
    assert txn["matched_receipt_id"] == receipt1_id


def test_match_all_pending_processes_only_processed_unmatched_receipts(db_with_account):
    with db_setup.get_connection() as conn:
        _insert_transaction(conn, "2026-08-15", 42.17, "TRADER JOES", "Trader Joe's")
        matched_receipt_id = _insert_receipt(conn, "2026-08-15", 42.17, "Trader Joe's")
        conn.execute(
            "INSERT INTO receipts (image_path, date, llm_processed) VALUES (?, ?, 0)",
            ("/receipts/unprocessed.jpg", "2026-08-15"),
        )
        conn.commit()

        counts = matching.match_all_pending(conn)

    assert counts["matched"] == 1
    assert counts["ambiguous"] == 0
    assert counts["no_candidates"] == 0  # the unprocessed receipt is skipped entirely
