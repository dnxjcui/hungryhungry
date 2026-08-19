"""Populate the local database with fake data for dashboard development.

Not used in production — only for exercising the Streamlit UI (Phase 6) and
analytics logic before real Plaid/OCR data exists. Safe to run repeatedly
against a throwaway dev database; never run against a database containing
real synced data (it does not check for or protect existing rows).
"""

from __future__ import annotations

import datetime as dt
import sys

from hungryhungry import config
from hungryhungry.db import db_setup


def seed(db_path=None) -> None:
    db_path = db_path or config.DB_PATH
    db_setup.init_db(db_path)

    today = dt.date.today()

    with db_setup.get_connection(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO plaid_items (item_id, institution_name, access_token_env_var) "
            "VALUES (?, ?, ?)",
            ("dev-item-chase", "Chase", "PLAID_ACCESS_TOKEN_CHASE"),
        )
        item_id = cur.lastrowid

        cur = conn.execute(
            "INSERT INTO accounts (plaid_account_id, plaid_item_id, name, type, "
            "current_balance, available_balance) VALUES (?, ?, ?, ?, ?, ?)",
            ("dev-acct-checking", item_id, "Chase Checking", "checking", 2450.32, 2450.32),
        )
        account_id = cur.lastrowid

        for i in range(30):
            date = today - dt.timedelta(days=i)
            conn.execute(
                "INSERT OR IGNORE INTO balance_history (account_id, date, balance) "
                "VALUES (?, ?, ?)",
                (account_id, date.isoformat(), 2450.32 + i * 12.5),
            )

        sample_transactions = [
            ("Trader Joe's", 42.17, "Groceries"),
            ("Shell Gas Station", 38.50, "Transportation"),
            ("Netflix", 15.49, "Entertainment"),
            ("Chipotle", 12.85, None),  # left uncategorized on purpose
        ]
        for idx, (name, amount, category) in enumerate(sample_transactions):
            date = today - dt.timedelta(days=idx * 2)
            conn.execute(
                "INSERT INTO transactions (plaid_transaction_id, account_id, date, "
                "raw_name, amount, llm_category) VALUES (?, ?, ?, ?, ?, ?)",
                (f"dev-txn-{idx}", account_id, date.isoformat(), name, amount, category),
            )

        conn.commit()

    print(f"Seeded dev data into {db_path}")


if __name__ == "__main__":
    if config.DB_PATH.exists():
        answer = input(
            f"{config.DB_PATH} already exists. Seeding may add duplicate/conflicting "
            "rows if it contains real data. Continue? [y/N] "
        )
        if answer.strip().lower() != "y":
            print("Aborted.")
            sys.exit(1)
    seed()
