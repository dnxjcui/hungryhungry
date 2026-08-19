import pytest

from hungryhungry import categories, config
from hungryhungry.db import db_setup


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db_setup.init_db(config.DB_PATH)
    return config.DB_PATH


def test_seeded_tree_has_food_with_groceries_and_dining(db):
    tree = categories.get_category_tree()
    food = next(c for c in tree if c["name"] == "Food")

    assert set(food["children"]) == {"Groceries", "Dining"}


def test_get_all_category_names_includes_seeded_categories(db):
    names = categories.get_all_category_names()

    assert "Food" in names
    assert "Groceries" in names
    assert "Income" in names


def test_add_category_top_level_appears_in_tree(db):
    categories.add_category("Flights")

    tree = categories.get_category_tree()
    assert any(c["name"] == "Flights" for c in tree)


def test_add_category_with_existing_parent_becomes_a_child(db):
    categories.add_category("Coffee Shops", parent_name="Food")

    tree = categories.get_category_tree()
    food = next(c for c in tree if c["name"] == "Food")
    assert "Coffee Shops" in food["children"]


def test_add_category_with_new_parent_creates_both(db):
    categories.add_category("Rideshare", parent_name="Transportation")

    tree = categories.get_category_tree()
    transportation = next(c for c in tree if c["name"] == "Transportation")
    assert "Rideshare" in transportation["children"]


def test_add_category_rejects_duplicate_name(db):
    with pytest.raises(ValueError):
        categories.add_category("Food")


def test_add_category_rejects_empty_name(db):
    with pytest.raises(ValueError):
        categories.add_category("   ")


def test_add_category_with_children_adds_parent_and_all_children(db):
    categories.add_category_with_children("Travel", ["Flights", "Hotels"])

    tree = categories.get_category_tree()
    travel = next(c for c in tree if c["name"] == "Travel")
    assert set(travel["children"]) == {"Flights", "Hotels"}


def test_remove_category_removes_parent_and_children_from_tree(db):
    categories.add_category_with_children("Travel", ["Flights", "Hotels"])
    tree = categories.get_category_tree()
    travel_id = next(c["id"] for c in tree if c["name"] == "Travel")

    categories.remove_category(travel_id)

    tree = categories.get_category_tree()
    assert not any(c["name"] == "Travel" for c in tree)
    assert "Flights" not in categories.get_all_category_names()


def test_remove_category_does_not_touch_historical_transactions(db):
    tree = categories.get_category_tree()
    food_id = next(c["id"] for c in tree if c["name"] == "Food")

    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) "
            "VALUES (1, '2026-08-15', 'Test', 10.0, 'Food')"
        )
        conn.commit()

    categories.remove_category(food_id)

    with db_setup.get_connection() as conn:
        txn = conn.execute("SELECT llm_category FROM transactions").fetchone()
    assert txn["llm_category"] == "Food"  # historical data untouched


def test_get_top_level_ancestor_for_child_returns_parent(db):
    assert categories.get_top_level_ancestor("Groceries") == "Food"


def test_get_top_level_ancestor_for_top_level_returns_itself(db):
    assert categories.get_top_level_ancestor("Food") == "Food"


def test_get_top_level_ancestor_for_unknown_name_returns_itself(db):
    assert categories.get_top_level_ancestor("Something Made Up") == "Something Made Up"


def test_set_merchant_category_updates_matching_transactions(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category, "
            "llm_normalized_merchant) VALUES "
            "(1, '2026-08-15', 'TRADER JOES #123', 10.0, 'Groceries', 'Trader Joe''s'), "
            "(1, '2026-08-16', 'TRADER JOES #456', 15.0, 'Groceries', 'Trader Joe''s'), "
            "(1, '2026-08-17', 'COSTCO WHOLESALE', 50.0, 'Groceries', 'Costco')"
        )
        conn.commit()

    updated = categories.set_merchant_category("Trader Joe's", "Food")

    assert updated == 2
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT raw_name, llm_category FROM transactions ORDER BY id"
        ).fetchall()
    assert rows[0]["llm_category"] == "Food"
    assert rows[1]["llm_category"] == "Food"
    assert rows[2]["llm_category"] == "Groceries"  # different merchant, untouched


def test_set_merchant_category_matches_raw_name_when_not_normalized(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount) "
            "VALUES (1, '2026-08-15', 'SQ *TRADER JOES #123', 10.0)"
        )
        conn.commit()

    updated = categories.set_merchant_category("Trader Joe's", "Food")

    assert updated == 1


def test_set_merchant_category_persists_rule_for_future_transactions(db):
    categories.set_merchant_category("Trader Joe's", "Food")

    rules = categories.list_merchant_rules()
    assert len(rules) == 1
    assert rules[0]["merchant_name"] == "Trader Joe's"
    assert rules[0]["category"] == "Food"


def test_set_merchant_category_is_idempotent_on_rule(db):
    categories.set_merchant_category("Trader Joe's", "Food")
    categories.set_merchant_category("Trader Joe's", "Groceries")  # changed their mind

    rules = categories.list_merchant_rules()
    assert len(rules) == 1
    assert rules[0]["category"] == "Groceries"


def test_remove_merchant_rule(db):
    categories.set_merchant_category("Trader Joe's", "Food")
    rule_id = categories.list_merchant_rules()[0]["id"]

    categories.remove_merchant_rule(rule_id)

    assert categories.list_merchant_rules() == []
