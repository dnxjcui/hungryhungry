from pathlib import Path

from hungryhungry.db import db_setup
from hungryhungry.db.db_setup import force_init_db

EXPECTED_TABLES = {
    "schema_version",
    "plaid_items",
    "accounts",
    "balance_history",
    "receipts",
    "transactions",
    "receipt_items",
    "batch_runs",
}


def test_init_db_creates_all_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"

    force_init_db(db_path)

    with db_setup.get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
        table_names = {row["name"] for row in rows}

    assert EXPECTED_TABLES.issubset(table_names)


def test_init_db_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"

    force_init_db(db_path)
    force_init_db(db_path)  # must not raise or duplicate schema_version rows

    with db_setup.get_connection(db_path) as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM schema_version").fetchone()["c"]

    assert count == 1


def test_get_connection_sets_pragmas(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    force_init_db(db_path)

    with db_setup.get_connection(db_path) as conn:
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]

    assert journal_mode == "wal"
    assert foreign_keys == 1


def test_account_type_check_constraint(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    force_init_db(db_path)

    with db_setup.get_connection(db_path) as conn:
        try:
            conn.execute(
                "INSERT INTO accounts (name, type) VALUES (?, ?)",
                ("Test Account", "not_a_real_type"),
            )
            conn.commit()
            raised = False
        except Exception:
            raised = True

    assert raised


def test_backup_db_file_copies_current_contents(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    force_init_db(db_path)

    backup_path = db_setup.backup_db_file(db_path)

    assert backup_path is not None
    assert backup_path.exists()
    assert backup_path.read_bytes() == db_path.read_bytes()
    assert backup_path != db_path


def test_backup_db_file_returns_none_when_no_db_exists(tmp_path: Path) -> None:
    assert db_setup.backup_db_file(tmp_path / "does_not_exist.db") is None


def test_backfill_reclassifies_investment_only_items_as_brokerage(tmp_path: Path) -> None:
    """Real bug this fixes: an item linked before the kind column existed
    defaults to 'bank', but if it's actually investments-only (e.g.
    Fidelity), syncing it calls /transactions/sync and fails with
    ADDITIONAL_CONSENT_REQUIRED - confirmed against the real API."""
    db_path = tmp_path / "test.db"
    force_init_db(db_path)

    with db_setup.get_connection(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO plaid_items (item_id, institution_name, access_token_env_var) "
            "VALUES (?, ?, ?)",
            ("item-fidelity", "Fidelity", "PLAID_ACCESS_TOKEN_FIDELITY"),
        )
        fidelity_id = cur.lastrowid
        conn.execute(
            "INSERT INTO accounts (plaid_account_id, plaid_item_id, name, type, is_active) "
            "VALUES (?, ?, ?, ?, 1)",
            ("acct-1", fidelity_id, "Brokerage", "investment"),
        )
        conn.execute(
            "INSERT INTO accounts (plaid_account_id, plaid_item_id, name, type, is_active) "
            "VALUES (?, ?, ?, ?, 1)",
            ("acct-2", fidelity_id, "401k", "investment"),
        )

        cur = conn.execute(
            "INSERT INTO plaid_items (item_id, institution_name, access_token_env_var) "
            "VALUES (?, ?, ?)",
            ("item-bofa", "Bank of America", "PLAID_ACCESS_TOKEN_BANK_OF_AMERICA"),
        )
        bofa_id = cur.lastrowid
        conn.execute(
            "INSERT INTO accounts (plaid_account_id, plaid_item_id, name, type, is_active) "
            "VALUES (?, ?, ?, ?, 1)",
            ("acct-3", bofa_id, "Checking", "checking"),
        )
        conn.commit()

    force_init_db(db_path)  # re-run to trigger the backfill against this data

    with db_setup.get_connection(db_path) as conn:
        fidelity_kind = conn.execute(
            "SELECT kind FROM plaid_items WHERE id = ?", (fidelity_id,)
        ).fetchone()["kind"]
        bofa_kind = conn.execute(
            "SELECT kind FROM plaid_items WHERE id = ?", (bofa_id,)
        ).fetchone()["kind"]

    assert fidelity_kind == "brokerage"  # all-investment accounts -> reclassified
    assert bofa_kind == "bank"  # mixed/non-investment accounts -> left alone
