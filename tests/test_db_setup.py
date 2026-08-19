from pathlib import Path

from hungryhungry.db import db_setup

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

    db_setup.init_db(db_path)

    with db_setup.get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
        table_names = {row["name"] for row in rows}

    assert EXPECTED_TABLES.issubset(table_names)


def test_init_db_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"

    db_setup.init_db(db_path)
    db_setup.init_db(db_path)  # must not raise or duplicate schema_version rows

    with db_setup.get_connection(db_path) as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM schema_version").fetchone()["c"]

    assert count == 1


def test_get_connection_sets_pragmas(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    db_setup.init_db(db_path)

    with db_setup.get_connection(db_path) as conn:
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]

    assert journal_mode == "wal"
    assert foreign_keys == 1


def test_account_type_check_constraint(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    db_setup.init_db(db_path)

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
