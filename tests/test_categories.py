import pytest

from hungryhungry import categories, config
from hungryhungry.db import db_setup


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db_setup.init_db(config.DB_PATH)
    return config.DB_PATH


def _child_names(parent: dict) -> set[str]:
    return {c["name"] for c in parent["children"]}


def test_seeded_tree_has_food_with_groceries_and_dining(db):
    tree = categories.get_category_tree()
    food = next(c for c in tree if c["name"] == "Food")

    assert _child_names(food) == {"Groceries", "Dining"}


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
    assert "Coffee Shops" in _child_names(food)


def test_add_category_with_new_parent_creates_both(db):
    categories.add_category("Rideshare", parent_name="Transportation")

    tree = categories.get_category_tree()
    transportation = next(c for c in tree if c["name"] == "Transportation")
    assert "Rideshare" in _child_names(transportation)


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
    assert _child_names(travel) == {"Flights", "Hotels"}


def _category_id(name: str) -> int:
    tree = categories.get_category_tree(include_inactive=True)
    for parent in tree:
        if parent["name"] == name:
            return parent["id"]
        for child in parent["children"]:
            if child["name"] == name:
                return child["id"]
    raise AssertionError(f"{name} not found in tree")


def test_deactivate_category_hides_it_from_active_tree_and_pick_list(db):
    categories.deactivate_category(_category_id("Groceries"))

    tree = categories.get_category_tree()
    food = next(c for c in tree if c["name"] == "Food")
    assert "Groceries" not in _child_names(food)
    assert "Groceries" not in categories.get_all_category_names()


def test_deactivate_category_still_shows_in_include_inactive_tree(db):
    categories.deactivate_category(_category_id("Groceries"))

    tree = categories.get_category_tree(include_inactive=True)
    food = next(c for c in tree if c["name"] == "Food")
    groceries = next(c for c in food["children"] if c["name"] == "Groceries")
    assert groceries["is_active"] is False


def test_deactivate_child_reassigns_usages_to_parent(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) "
            "VALUES (1, '2026-08-15', 'Test', 10.0, 'Groceries')"
        )
        conn.commit()

    result = categories.deactivate_category(_category_id("Groceries"))

    assert result["reassigned_to"] == "Food"
    assert result["transactions"] == 1
    with db_setup.get_connection() as conn:
        txn = conn.execute("SELECT llm_category FROM transactions").fetchone()
    assert txn["llm_category"] == "Food"


def test_deactivate_top_level_reassigns_usages_to_other(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) "
            "VALUES (1, '2026-08-15', 'Test', 10.0, 'Utilities')"
        )
        conn.commit()

    result = categories.deactivate_category(_category_id("Utilities"))

    assert result["reassigned_to"] == "Other"
    with db_setup.get_connection() as conn:
        txn = conn.execute("SELECT llm_category FROM transactions").fetchone()
    assert txn["llm_category"] == "Other"


def test_deactivate_category_cannot_deactivate_fallback(db):
    with pytest.raises(ValueError):
        categories.deactivate_category(_category_id("Other"))


def test_deactivate_category_reassigns_merchant_rules_too(db):
    categories.set_merchant_category("Trader Joe's", "Groceries")

    categories.deactivate_category(_category_id("Groceries"))

    rules = categories.list_merchant_rules()
    assert rules[0]["category"] == "Food"


def test_reactivate_category_reverts_reassigned_transactions(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) "
            "VALUES (1, '2026-08-15', 'Test', 10.0, 'Groceries')"
        )
        conn.commit()
    groceries_id = _category_id("Groceries")
    categories.deactivate_category(groceries_id)

    result = categories.reactivate_category(groceries_id)

    assert result["reverted"] == 1
    with db_setup.get_connection() as conn:
        txn = conn.execute("SELECT llm_category FROM transactions").fetchone()
    assert txn["llm_category"] == "Groceries"
    assert "Groceries" in categories.get_all_category_names()


def test_reactivate_category_does_not_clobber_a_later_manual_recategorization(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) "
            "VALUES (1, '2026-08-15', 'Test', 10.0, 'Groceries')"
        )
        conn.commit()
    groceries_id = _category_id("Groceries")
    categories.deactivate_category(groceries_id)  # reassigns the row to "Food"

    with db_setup.get_connection() as conn:
        conn.execute("UPDATE transactions SET llm_category = 'Dining'")  # user manually changed it since
        conn.commit()

    result = categories.reactivate_category(groceries_id)

    assert result["reverted"] == 0
    assert result["skipped"] == 1
    with db_setup.get_connection() as conn:
        txn = conn.execute("SELECT llm_category FROM transactions").fetchone()
    assert txn["llm_category"] == "Dining"  # not clobbered back to Groceries


def test_deactivate_then_reactivate_cycle_twice_only_reverts_latest(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) "
            "VALUES (1, '2026-08-15', 'Test', 10.0, 'Groceries')"
        )
        conn.commit()
    groceries_id = _category_id("Groceries")

    categories.deactivate_category(groceries_id)
    categories.reactivate_category(groceries_id)
    categories.deactivate_category(groceries_id)
    result = categories.reactivate_category(groceries_id)

    assert result["reverted"] == 1
    with db_setup.get_connection() as conn:
        txn = conn.execute("SELECT llm_category FROM transactions").fetchone()
    assert txn["llm_category"] == "Groceries"


def test_deactivate_parent_cascades_to_active_children(db):
    food_id = _category_id("Food")

    result = categories.deactivate_category(food_id)

    assert result["cascaded_children"] == 2  # Groceries, Dining
    tree = categories.get_category_tree(include_inactive=True)
    food = next(c for c in tree if c["name"] == "Food")
    assert food["is_active"] is False
    assert all(not c["is_active"] for c in food["children"])


def test_deactivate_parent_reassigns_own_and_childrens_usages_to_other_not_to_parent(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) VALUES "
            "(1, '2026-08-15', 'A', 10.0, 'Food'), "
            "(1, '2026-08-15', 'B', 20.0, 'Groceries'), "
            "(1, '2026-08-15', 'C', 30.0, 'Dining')"
        )
        conn.commit()
    food_id = _category_id("Food")

    result = categories.deactivate_category(food_id)

    assert result["reassigned_to"] == "Other"
    assert result["transactions"] == 3  # Food's own row + both children's rows
    with db_setup.get_connection() as conn:
        categories_used = {
            r["llm_category"] for r in conn.execute("SELECT llm_category FROM transactions").fetchall()
        }
    # Everything lands on "Other", never on "Food" - Food is inactive too,
    # so reassigning a child's usages into it would leave them pointed at
    # a category that's also hidden from every pick-list.
    assert categories_used == {"Other"}


def test_reactivate_parent_cascades_back_only_the_children_it_deactivated(db):
    dining_id = _category_id("Dining")
    categories.deactivate_category(dining_id)  # independently inactive beforehand
    food_id = _category_id("Food")
    categories.deactivate_category(food_id)  # cascades to Groceries only (Dining already inactive)

    result = categories.reactivate_category(food_id)

    assert result["cascaded_children"] == 1  # only Groceries
    tree = categories.get_category_tree(include_inactive=True)
    food = next(c for c in tree if c["name"] == "Food")
    assert food["is_active"] is True
    groceries = next(c for c in food["children"] if c["name"] == "Groceries")
    dining = next(c for c in food["children"] if c["name"] == "Dining")
    assert groceries["is_active"] is True  # cascaded back
    assert dining["is_active"] is False  # was independently inactive, stays inactive


def test_reactivate_parent_reverts_childrens_reassigned_rows_too(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) "
            "VALUES (1, '2026-08-15', 'B', 20.0, 'Groceries')"
        )
        conn.commit()
    food_id = _category_id("Food")
    categories.deactivate_category(food_id)

    result = categories.reactivate_category(food_id)

    assert result["reverted"] == 1  # Food itself had nothing to revert; Groceries' row does
    with db_setup.get_connection() as conn:
        txn = conn.execute("SELECT llm_category FROM transactions").fetchone()
    assert txn["llm_category"] == "Groceries"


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
