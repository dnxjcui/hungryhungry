"""Database initialization and the single connection choke point.

Every other module in this app must go through get_connection() rather than
calling sqlite3.connect() directly, so that pragmas (WAL, foreign keys,
busy_timeout) and row_factory stay consistent everywhere.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from hungryhungry import config

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
CURRENT_SCHEMA_VERSION = 1


def init_db(db_path: Path | None = None) -> None:
    """Create the database file and apply the schema if not already present."""
    db_path = db_path or config.DB_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(db_path) as conn:
        conn.executescript(SCHEMA_PATH.read_text())
        row = conn.execute("SELECT version FROM schema_version").fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO schema_version (version) VALUES (?)",
                (CURRENT_SCHEMA_VERSION,),
            )
        conn.commit()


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
