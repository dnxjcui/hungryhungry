import pytest

from hungryhungry import categories, config
from hungryhungry.db import db_setup


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db_setup.init_db(config.DB_PATH)
    return config.DB_PATH


def test_get_all_category_names_includes_builtins_by_default(db):
    names = categories.get_all_category_names()

    assert "Groceries" in names
    assert "Income" in names


def test_add_custom_category_appears_in_all_category_names(db):
    categories.add_custom_category("Food")

    names = categories.get_all_category_names()

    assert "Food" in names


def test_add_custom_category_rejects_builtin_duplicate(db):
    with pytest.raises(ValueError):
        categories.add_custom_category("Groceries")


def test_add_custom_category_rejects_empty_name(db):
    with pytest.raises(ValueError):
        categories.add_custom_category("   ")


def test_add_custom_category_is_idempotent(db):
    categories.add_custom_category("Food")
    categories.add_custom_category("Food")  # must not raise or duplicate

    names = [c["name"] for c in categories.list_custom_categories()]
    assert names.count("Food") == 1


def test_remove_custom_category_removes_from_list_but_not_transactions(db):
    categories.add_custom_category("Food")
    custom = categories.list_custom_categories()
    food_id = next(c["id"] for c in custom if c["name"] == "Food")

    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) "
            "VALUES (1, '2026-08-15', 'Test', 10.0, 'Food')"
        )
        conn.commit()

    categories.remove_custom_category(food_id)

    assert "Food" not in categories.get_all_category_names()
    with db_setup.get_connection() as conn:
        txn = conn.execute("SELECT llm_category FROM transactions").fetchone()
    assert txn["llm_category"] == "Food"  # historical data untouched


def test_set_transaction_category_updates_the_row(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        cur = conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) "
            "VALUES (1, '2026-08-15', 'Test', 10.0, 'Other')"
        )
        txn_id = cur.lastrowid
        conn.commit()

    categories.set_transaction_category(txn_id, "Groceries")

    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT llm_category FROM transactions WHERE id = ?", (txn_id,)).fetchone()
    assert row["llm_category"] == "Groceries"
