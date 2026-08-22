import datetime as dt

import pytest

from hungryhungry import analytics, config
from hungryhungry.db import db_setup
from hungryhungry.db.db_setup import force_init_db


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    force_init_db(config.DB_PATH)
    return config.DB_PATH


def test_get_net_worth_flips_sign_for_credit_and_loan(db):
    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO accounts (name, type, current_balance) VALUES "
            "('Checking', 'checking', 1000), "
            "('Credit Card', 'credit', 200), "
            "('Auto Loan', 'loan', 5000)"
        )
        conn.commit()

    net_worth = analytics.get_net_worth()

    assert net_worth == 1000 - 200 - 5000


def test_get_net_worth_ignores_inactive_accounts(db):
    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO accounts (name, type, current_balance, is_active) VALUES "
            "('Checking', 'checking', 1000, 1), "
            "('Closed', 'checking', 9999, 0)"
        )
        conn.commit()

    assert analytics.get_net_worth() == 1000


def test_get_daily_spend_ignores_income_transactions(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount) VALUES "
            "(1, '2026-08-15', 'Coffee', 5.00), "
            "(1, '2026-08-15', 'Paycheck', -2000.00)"  # income, negative amount
        )
        conn.commit()

    df = analytics.get_daily_spend(dt.date(2026, 8, 1), dt.date(2026, 8, 31))

    assert len(df) == 1
    assert df.iloc[0]["amount"] == 5.00  # paycheck excluded


def test_get_daily_spend_matched_receipt_does_not_double_count(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        cur = conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount) "
            "VALUES (1, '2026-08-15', 'Trader Joes', 42.17)"
        )
        txn_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO receipts (image_path, date, llm_processed, match_status, "
            "llm_receipt_total) VALUES ('/r1.jpg', '2026-08-15', 1, 'matched', 42.17)"
        )
        receipt_id = cur.lastrowid
        conn.execute(
            "UPDATE transactions SET matched_receipt_id = ? WHERE id = ?",
            (receipt_id, txn_id),
        )
        conn.execute(
            "INSERT INTO receipt_items (receipt_id, item_name, price_final, "
            "include_in_totals, category) VALUES (?, 'Bananas', 42.17, 1, 'Groceries')",
            (receipt_id,),
        )
        conn.commit()

    df = analytics.get_daily_spend(dt.date(2026, 8, 1), dt.date(2026, 8, 31))

    assert len(df) == 1
    assert df.iloc[0]["amount"] == 42.17  # not 84.34 - counted once, via the transaction


def test_get_daily_spend_unmatched_receipt_adds_new_spend(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount) "
            "VALUES (1, '2026-08-15', 'Trader Joes', 42.17)"
        )
        cur = conn.execute(
            "INSERT INTO receipts (image_path, date, llm_processed, match_status) "
            "VALUES ('/r1.jpg', '2026-08-16', 1, 'unmatched')"
        )
        receipt_id = cur.lastrowid
        conn.execute(
            "INSERT INTO receipt_items (receipt_id, item_name, price_final, "
            "include_in_totals, category) VALUES (?, 'Coffee', 5.50, 1, 'Dining')",
            (receipt_id,),
        )
        conn.commit()

    df = analytics.get_daily_spend(dt.date(2026, 8, 1), dt.date(2026, 8, 31))

    total = df["amount"].sum()
    assert total == pytest.approx(42.17 + 5.50)  # both count - unrelated cash purchase


def test_get_category_breakdown_matched_uses_item_categories(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        cur = conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) "
            "VALUES (1, '2026-08-15', 'Trader Joes', 42.17, 'Groceries')"
        )
        txn_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO receipts (image_path, date, llm_processed, match_status) "
            "VALUES ('/r1.jpg', '2026-08-15', 1, 'matched')"
        )
        receipt_id = cur.lastrowid
        conn.execute(
            "UPDATE transactions SET matched_receipt_id = ? WHERE id = ?",
            (receipt_id, txn_id),
        )
        conn.execute(
            "INSERT INTO receipt_items (receipt_id, item_name, price_final, "
            "include_in_totals, category) VALUES "
            "(?, 'Bananas', 30.0, 1, 'Groceries'), "
            "(?, 'Wine', 12.17, 1, 'Alcohol')",
            (receipt_id, receipt_id),
        )
        conn.commit()

    df = analytics.get_category_breakdown(dt.date(2026, 8, 1), dt.date(2026, 8, 31))
    by_category = dict(zip(df["category"], df["amount"]))

    assert by_category == {"Groceries": 30.0, "Alcohol": 12.17}  # split by item, not one lump


def test_get_category_breakdown_matched_but_unverified_falls_back_to_transaction(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        cur = conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) "
            "VALUES (1, '2026-08-15', 'Trader Joes', 42.17, 'Groceries')"
        )
        txn_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO receipts (image_path, date, llm_processed, match_status) "
            "VALUES ('/r1.jpg', '2026-08-15', 1, 'matched')"
        )
        receipt_id = cur.lastrowid
        conn.execute(
            "UPDATE transactions SET matched_receipt_id = ? WHERE id = ?",
            (receipt_id, txn_id),
        )
        # item exists but is flagged/unverified - include_in_totals=0
        conn.execute(
            "INSERT INTO receipt_items (receipt_id, item_name, price_final, "
            "include_in_totals, category) VALUES (?, 'Bananas', NULL, 0, 'Groceries')",
            (receipt_id,),
        )
        conn.commit()

    df = analytics.get_category_breakdown(dt.date(2026, 8, 1), dt.date(2026, 8, 31))
    by_category = dict(zip(df["category"], df["amount"]))

    assert by_category == {"Groceries": 42.17}  # spend doesn't vanish while awaiting review


def test_get_category_breakdown_uncategorized_bucket(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount) "
            "VALUES (1, '2026-08-15', 'Mystery Charge', 10.0)"
        )
        conn.commit()

    df = analytics.get_category_breakdown(dt.date(2026, 8, 1), dt.date(2026, 8, 31))

    assert df.iloc[0]["category"] == analytics.UNCATEGORIZED
    assert df.iloc[0]["amount"] == 10.0


def test_get_balance_history_sums_across_accounts_with_sign_flip(db):
    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO accounts (name, type) VALUES ('Checking', 'checking'), ('Card', 'credit')"
        )
        conn.execute(
            "INSERT INTO balance_history (account_id, date, balance) VALUES "
            "(1, '2026-08-15', 1000), (2, '2026-08-15', 100)"
        )
        conn.commit()

    df = analytics.get_balance_history(days=30)

    assert len(df) == 1
    assert df.iloc[0]["balance"] == 900  # 1000 checking - 100 owed on the card


def test_get_projection_extends_past_history_and_flags_projected_rows(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        today = dt.date.today()
        for i in range(10):
            date = (today - dt.timedelta(days=9 - i)).isoformat()
            conn.execute(
                "INSERT INTO balance_history (account_id, date, balance) VALUES (1, ?, ?)",
                (date, 1000 + i * 10),  # steadily increasing
            )
        conn.commit()

    df = analytics.get_projection(days_ahead=30)

    historical = df[~df["is_projected"]]
    projected = df[df["is_projected"]]
    assert len(historical) == 10
    assert len(projected) == 30
    # Increasing trend -> the last projected balance should exceed the last historical one
    assert projected.iloc[-1]["balance"] > historical.iloc[-1]["balance"]


def test_get_projection_with_insufficient_history_returns_empty(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.commit()

    df = analytics.get_projection(days_ahead=30)

    assert df.empty
