"""Database initialization and the single connection choke point.

Every other module in this app must go through get_connection() rather than
calling sqlite3.connect() directly, so that pragmas (WAL, foreign keys,
busy_timeout) and row_factory stay consistent everywhere.
"""

from __future__ import annotations

import datetime as dt
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from hungryhungry import config
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
CURRENT_SCHEMA_VERSION = 12

# Columns added after a table's initial CREATE TABLE IF NOT EXISTS shipped -
# that statement is a no-op against an already-existing table, so a column
# added to schema.sql alone would never reach a database created before the
# change. Checked/applied on every init_db() call (idempotent, cheap - see
# get_connection()) so this can never require a manual migration step.
_ADDED_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "plaid_items": [
        ("is_active", "BOOLEAN NOT NULL DEFAULT 1"),
        ("kind", "TEXT NOT NULL DEFAULT 'bank'"),
    ],
    "transactions": [
        ("plaid_category_detailed", "TEXT"),
        ("is_internal_transfer", "BOOLEAN NOT NULL DEFAULT 0"),
    ],
    "receipts": [
        ("source_hash", "TEXT"),
        ("duplicate_of_receipt_id", "INTEGER"),
        ("is_removed", "BOOLEAN NOT NULL DEFAULT 0"),
        ("bank_merchant_id", "INTEGER"),
    ],
    "receipt_items": [
        ("suggested_category", "TEXT"),
    ],
    "categories": [
        ("is_active", "BOOLEAN NOT NULL DEFAULT 1"),
    ],
    "category_deactivations": [
        ("caused_by_deactivation_id", "INTEGER"),
    ],
}


def _apply_added_columns(conn: sqlite3.Connection) -> None:
    for table, columns in _ADDED_COLUMNS.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, coldef in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {coldef}")


def _backfill_brokerage_kind(conn: sqlite3.Connection) -> None:
    """The kind column defaults every existing row to 'bank' (it didn't
    exist before), which is wrong for institutions actually linked as
    investments-only (e.g. Fidelity) - confirmed via a real sync failure:
    calling /transactions/sync for such an item returns
    ADDITIONAL_CONSENT_REQUIRED, since it was never granted that product.
    Idempotent and safe to run every time: reclassifies any item whose
    active accounts are ALL type='investment' as kind='brokerage'."""
    conn.execute(
        "UPDATE plaid_items SET kind = 'brokerage' WHERE kind = 'bank' AND id IN ("
        "  SELECT a.plaid_item_id FROM accounts a "
        "  WHERE a.is_active = 1 "
        "  GROUP BY a.plaid_item_id "
        "  HAVING COUNT(*) = SUM(CASE WHEN a.type = 'investment' THEN 1 ELSE 0 END)"
        ")"
    )


def _migrate_custom_categories_table(conn: sqlite3.Connection) -> None:
    """custom_categories (flat, no hierarchy) was replaced by categories
    (parent_id-based) - migrates any rows a user already added over to the
    new table as top-level categories (preserving them, not losing data),
    then drops the old table. Safe to run every time: no-ops once the old
    table is gone."""
    exists = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='custom_categories'"
    ).fetchone()
    if not exists:
        return
    conn.execute(
        "INSERT OR IGNORE INTO categories (name) "
        "SELECT name FROM custom_categories"
    )
    conn.execute("DROP TABLE custom_categories")


_ROOT_CATEGORY_NAME = "All Spending (Other By Default)"


def _migrate_category_root(conn: sqlite3.Connection) -> None:
    """Restructures the category tree so all categories sit under a single
    root named 'All Spending (Other By Default)'.  Idempotent: no-ops once
    the root already exists and owns every other category."""
    root = conn.execute(
        "SELECT id FROM categories WHERE name = ?", (_ROOT_CATEGORY_NAME,)
    ).fetchone()

    if root is None:
        old_other = conn.execute(
            "SELECT id FROM categories WHERE name = 'Other'"
        ).fetchone()
        if old_other:
            root_id = old_other[0]
            conn.execute(
                "UPDATE categories SET name = ? WHERE id = ?",
                (_ROOT_CATEGORY_NAME, root_id),
            )
            for tbl, col in [
                ("transactions", "llm_category"),
                ("receipt_items", "category"),
                ("merchant_category_rules", "category"),
            ]:
                conn.execute(
                    f"UPDATE {tbl} SET {col} = ? WHERE {col} = 'Other'",
                    (_ROOT_CATEGORY_NAME,),
                )
        else:
            conn.execute(
                "INSERT INTO categories (name) VALUES (?)", (_ROOT_CATEGORY_NAME,)
            )
            root_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    else:
        root_id = root[0]

    conn.execute(
        "UPDATE categories SET parent_id = ? "
        "WHERE parent_id IS NULL AND id != ?",
        (root_id, root_id),
    )

    normalizations = {
        "Food - Groceries": "Groceries",
        "Food-Dining": "Dining",
        "Food-Groceries": "Groceries",
    }
    for wrong, right in normalizations.items():
        conn.execute(
            "UPDATE receipt_items SET category = ? WHERE category = ?",
            (right, wrong),
        )
        conn.execute(
            "UPDATE transactions SET llm_category = ? WHERE llm_category = ?",
            (right, wrong),
        )

    orphan_cats = conn.execute(
        "SELECT DISTINCT llm_category AS cat FROM transactions "
        "WHERE llm_category IS NOT NULL AND llm_category NOT IN "
        "(SELECT name FROM categories) "
        "UNION "
        "SELECT DISTINCT category AS cat FROM receipt_items "
        "WHERE category IS NOT NULL AND category NOT IN "
        "(SELECT name FROM categories)"
    ).fetchall()
    if orphan_cats:
        names = [r[0] for r in orphan_cats]
        logger.warning("Orphan category strings in DB (not promoted to tree): %s", names)


def _populate_merchant_db(conn: sqlite3.Connection) -> None:
    """Auto-populates the merchants and merchant_raw_names tables from
    existing bank transaction data.  Idempotent: only inserts raw_names not
    already in the table."""
    rows = conn.execute(
        "SELECT DISTINCT raw_name, llm_normalized_merchant "
        "FROM transactions WHERE raw_name IS NOT NULL"
    ).fetchall()
    for row in rows:
        raw = row[0]
        normalized = row[1] or raw
        existing = conn.execute(
            "SELECT id FROM merchant_raw_names WHERE raw_name = ?", (raw,)
        ).fetchone()
        if existing:
            continue
        merchant = conn.execute(
            "SELECT id FROM merchants WHERE normalized_name = ?", (normalized,)
        ).fetchone()
        if merchant:
            merchant_id = merchant[0]
        else:
            conn.execute(
                "INSERT INTO merchants (normalized_name) VALUES (?)", (normalized,)
            )
            merchant_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO merchant_raw_names (raw_name, merchant_id) VALUES (?, ?)",
            (raw, merchant_id),
        )


import re as _re

_TRANSFER_PATTERNS = _re.compile(
    r"(?:PAYMENT\s*(?:THANK\s*YOU|RECEIVED)|"
    r"AUTOPAY|"
    r"AUTOMATIC\s+PAYMENT|"
    r"CREDIT\s+CARD\s+PAYMENT|"
    r"CREDIT\s+CRD\s+(?:AUTO)?PAY|"
    r"ONLINE\s+(?:PAYMENT|TRANSFER)|"
    r"ACH\s+(?:CREDIT|DEBIT)\s+(?:PAYMENT|TRANSFER)|"
    r"BALANCE\s+TRANSFER)",
    _re.IGNORECASE,
)

_NON_SPEND_PRIMARY = {"TRANSFER_IN", "TRANSFER_OUT"}
_NON_SPEND_DETAILED = {"LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"}


def _detect_internal_transfers(conn: sqlite3.Connection) -> None:
    """Marks transactions as internal transfers based on Plaid categories
    or raw_name pattern matching. Idempotent."""
    conn.execute(
        "UPDATE transactions SET is_internal_transfer = 1 "
        "WHERE is_internal_transfer = 0 AND ("
        "  plaid_category IN ({primary}) OR "
        "  plaid_category_detailed IN ({detailed})"
        ")".format(
            primary=",".join(f"'{c}'" for c in _NON_SPEND_PRIMARY),
            detailed=",".join(f"'{c}'" for c in _NON_SPEND_DETAILED),
        )
    )
    rows = conn.execute(
        "SELECT id, raw_name FROM transactions "
        "WHERE is_internal_transfer = 0 AND plaid_category IS NULL"
    ).fetchall()
    ids_to_mark = [
        row[0] for row in rows
        if row[1] and _TRANSFER_PATTERNS.search(row[1])
    ]
    if ids_to_mark:
        placeholders = ",".join("?" * len(ids_to_mark))
        conn.execute(
            f"UPDATE transactions SET is_internal_transfer = 1 WHERE id IN ({placeholders})",
            ids_to_mark,
        )


_INCOME_ROOT = "All Income"
_INCOME_CHILDREN = ["Job", "Gift", "Investments"]


def _migrate_income_tree(conn: sqlite3.Connection) -> None:
    """Creates the income tree (separate root from spending) if not present.
    Also ensures 'Tax' category exists under the spending root, and moves
    'Income' from spending tree to income tree if it exists. Idempotent."""
    existing = conn.execute(
        "SELECT id, parent_id FROM categories WHERE name = ?", (_INCOME_ROOT,)
    ).fetchone()
    if existing is not None:
        if existing[1] is not None:
            conn.execute(
                "UPDATE categories SET parent_id = NULL WHERE id = ?", (existing[0],)
            )
        income_root_id = existing[0]
    else:
        conn.execute("INSERT INTO categories (name) VALUES (?)", (_INCOME_ROOT,))
        income_root_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    for child in _INCOME_CHILDREN:
        if not conn.execute("SELECT 1 FROM categories WHERE name = ?", (child,)).fetchone():
            conn.execute(
                "INSERT INTO categories (name, parent_id) VALUES (?, ?)",
                (child, income_root_id),
            )

    old_income = conn.execute(
        "SELECT id, parent_id FROM categories WHERE name = 'Income' AND id != ?",
        (income_root_id,),
    ).fetchone()
    if old_income:
        conn.execute(
            "UPDATE categories SET parent_id = ? WHERE id = ?",
            (income_root_id, old_income[0]),
        )

    spending_root = conn.execute(
        "SELECT id FROM categories WHERE name = ?", (_ROOT_CATEGORY_NAME,)
    ).fetchone()
    if spending_root:
        if not conn.execute("SELECT 1 FROM categories WHERE name = 'Tax'").fetchone():
            conn.execute(
                "INSERT INTO categories (name, parent_id) VALUES ('Tax', ?)",
                (spending_root[0],),
            )


def _merge_duplicate_categories(conn: sqlite3.Connection) -> None:
    """Merges known duplicate categories. Currently: 'Health & Wellness' → 'Health'.
    Idempotent."""
    merges = [("Health & Wellness", "Health")]
    for old_name, keep_name in merges:
        old = conn.execute(
            "SELECT id FROM categories WHERE name = ?", (old_name,)
        ).fetchone()
        if old is None:
            continue
        keep = conn.execute(
            "SELECT id FROM categories WHERE name = ?", (keep_name,)
        ).fetchone()
        if keep is None:
            conn.execute(
                "UPDATE categories SET name = ? WHERE id = ?", (keep_name, old[0])
            )
            continue
        for tbl, col in [
            ("transactions", "llm_category"),
            ("receipt_items", "category"),
            ("merchant_category_rules", "category"),
        ]:
            conn.execute(
                f"UPDATE {tbl} SET {col} = ? WHERE {col} = ?",
                (keep_name, old_name),
            )
        conn.execute(
            "UPDATE categories SET parent_id = ? WHERE parent_id = ?",
            (keep[0], old[0]),
        )
        conn.execute("DELETE FROM categories WHERE id = ?", (old[0],))


def backup_db_file(db_path: Path | None = None) -> Path | None:
    """Copies finance.db (+ its WAL/SHM sidecar files, if present) to a
    timestamped backup before a risky/bulk write - same pattern as
    config.backup_env_file(), extended to the database after a cursor-reset
    re-sync (see docs/decisions.md). Returns the backup path, or None if the
    db doesn't exist yet."""
    db_path = db_path or config.DB_PATH
    if not db_path.exists():
        return None
    timestamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_path = db_path.with_name(f"{db_path.name}.backup.{timestamp}_{uuid.uuid4().hex[:8]}")
    shutil.copy2(db_path, backup_path)
    for sidecar_suffix in ("-wal", "-shm"):
        sidecar = db_path.with_name(db_path.name + sidecar_suffix)
        if sidecar.exists():
            shutil.copy2(sidecar, backup_path.with_name(backup_path.name + sidecar_suffix))
    return backup_path


_SEED_CATEGORIES = [
    "Food", "Transportation", "Utilities", "Entertainment",
    "Shopping", "Health", "Housing", "Income", "Subscriptions",
]
_SEED_CHILDREN = {"Food": ["Groceries", "Dining"]}


def _seed_categories(conn: sqlite3.Connection) -> None:
    """Populates the default category tree on a brand-new database.
    Only runs when the categories table is completely empty."""
    count = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
    if count > 0:
        return
    conn.execute(
        "INSERT INTO categories (name) VALUES (?)", (_ROOT_CATEGORY_NAME,)
    )
    root_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    for name in _SEED_CATEGORIES:
        conn.execute(
            "INSERT INTO categories (name, parent_id) VALUES (?, ?)",
            (name, root_id),
        )
        parent_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        for child in _SEED_CHILDREN.get(name, []):
            conn.execute(
                "INSERT INTO categories (name, parent_id) VALUES (?, ?)",
                (child, parent_id),
            )
    logger.info("Seeded default categories (first-time setup)")


_db_initialized: set[Path] = set()


def init_db(db_path: Path | None = None) -> None:
    """Create the database file and apply the schema if not already present."""
    db_path = db_path or config.DB_PATH
    if db_path in _db_initialized:
        return
    db_path.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(db_path) as conn:
        conn.executescript(SCHEMA_PATH.read_text())
        _seed_categories(conn)
        _apply_added_columns(conn)
        _backfill_brokerage_kind(conn)
        _migrate_custom_categories_table(conn)
        _migrate_category_root(conn)
        _populate_merchant_db(conn)
        _detect_internal_transfers(conn)
        _migrate_income_tree(conn)
        _merge_duplicate_categories(conn)
        row = conn.execute("SELECT version FROM schema_version").fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO schema_version (version) VALUES (?)",
                (CURRENT_SCHEMA_VERSION,),
            )
        else:
            conn.execute(
                "UPDATE schema_version SET version = ?", (CURRENT_SCHEMA_VERSION,)
            )
        conn.commit()
    _db_initialized.add(db_path)


def force_init_db(db_path: Path | None = None) -> None:
    """Clears the init flag and re-runs init_db — for tests that need fresh DBs."""
    db_path = db_path or config.DB_PATH
    _db_initialized.discard(db_path)
    init_db(db_path)


@contextmanager
def get_connection(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager yielding a configured sqlite3 connection.

    Sets WAL journal mode (so Streamlit can read while a batch job writes),
    enables foreign keys, sets a busy_timeout to ride out brief lock
    contention, and uses sqlite3.Row for dict-like row access.

    Calls init_db() first (idempotent - CREATE TABLE IF NOT EXISTS) so the
    schema always exists regardless of which entry point runs first. Found
    the hard way: sqlite3.connect() silently creates an empty, schema-less
    file if none exists, which then fails with "no such table" on first
    real use rather than at startup - now impossible.
    """
    db_path = db_path or config.DB_PATH
    init_db(db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        yield conn
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    print(f"Database initialized at {config.DB_PATH}")
