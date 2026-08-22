import pytest

from hungryhungry import categories, config
from hungryhungry.db import db_setup
from hungryhungry.db.db_setup import force_init_db

ROOT_NAME = "All Spending (Other By Default)"


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    force_init_db(config.DB_PATH)
    return config.DB_PATH


def _child_names(parent: dict) -> set[str]:
    return {c["name"] for c in parent["children"]}


def _find(tree: list[dict], name: str) -> dict:
    """Recursively find a node by name anywhere in the tree."""
    for node in tree:
        if node["name"] == name:
            return node
        found = _find(node.get("children", []), name)
        if found is not None:
            return found
    return None


def test_seeded_tree_has_root_with_food_groceries_and_dining(db):
    tree = categories.get_category_tree()
    root = _find(tree, ROOT_NAME)
    assert root is not None
    food = _find(tree, "Food")
    assert food is not None
    assert _child_names(food) == {"Groceries", "Dining"}


def test_get_all_category_names_includes_seeded_categories(db):
    names = categories.get_all_category_names()

    assert "Food" in names
    assert "Groceries" in names
    assert "Income" in names


def test_add_category_top_level_appears_in_tree(db):
    categories.add_category("Flights")

    tree = categories.get_category_tree()
    assert _find(tree, "Flights") is not None


def test_add_category_with_existing_parent_becomes_a_child(db):
    categories.add_category("Coffee Shops", parent_name="Food")

    tree = categories.get_category_tree()
    food = _find(tree, "Food")
    assert "Coffee Shops" in _child_names(food)


def test_add_category_with_new_parent_creates_both(db):
    categories.add_category("Rideshare", parent_name="Transportation")

    tree = categories.get_category_tree()
    transportation = _find(tree, "Transportation")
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
    travel = _find(tree, "Travel")
    assert _child_names(travel) == {"Flights", "Hotels"}


def _category_id(name: str) -> int:
    tree = categories.get_category_tree(include_inactive=True)
    node = _find(tree, name)
    if node is None:
        raise AssertionError(f"{name} not found in tree")
    return node["id"]


def test_deactivate_category_hides_it_from_active_tree_and_pick_list(db):
    categories.deactivate_category(_category_id("Groceries"))

    tree = categories.get_category_tree()
    food = _find(tree, "Food")
    assert "Groceries" not in _child_names(food)
    assert "Groceries" not in categories.get_all_category_names()


def test_deactivate_category_still_shows_in_include_inactive_tree(db):
    categories.deactivate_category(_category_id("Groceries"))

    tree = categories.get_category_tree(include_inactive=True)
    food = _find(tree, "Food")
    groceries = _find(food["children"], "Groceries")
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


def test_deactivate_top_level_reassigns_usages_to_root(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) "
            "VALUES (1, '2026-08-15', 'Test', 10.0, 'Utilities')"
        )
        conn.commit()

    result = categories.deactivate_category(_category_id("Utilities"))

    assert result["reassigned_to"] == ROOT_NAME
    with db_setup.get_connection() as conn:
        txn = conn.execute("SELECT llm_category FROM transactions").fetchone()
    assert txn["llm_category"] == ROOT_NAME


def test_deactivate_category_cannot_deactivate_fallback(db):
    with pytest.raises(ValueError):
        categories.deactivate_category(_category_id(ROOT_NAME))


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
    food = _find(tree, "Food")
    assert food["is_active"] is False
    assert all(not c["is_active"] for c in food["children"])


def test_deactivate_parent_reassigns_own_and_childrens_usages_to_root_not_to_parent(db):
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

    assert result["reassigned_to"] == ROOT_NAME
    assert result["transactions"] == 3
    with db_setup.get_connection() as conn:
        categories_used = {
            r["llm_category"] for r in conn.execute("SELECT llm_category FROM transactions").fetchall()
        }
    assert categories_used == {ROOT_NAME}


def test_reactivate_parent_cascades_back_only_the_children_it_deactivated(db):
    dining_id = _category_id("Dining")
    categories.deactivate_category(dining_id)  # independently inactive beforehand
    food_id = _category_id("Food")
    categories.deactivate_category(food_id)  # cascades to Groceries only (Dining already inactive)

    result = categories.reactivate_category(food_id)

    assert result["cascaded_children"] == 1  # only Groceries
    tree = categories.get_category_tree(include_inactive=True)
    food = _find(tree, "Food")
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


def test_add_child_category_queues_parent_transactions_for_rescan(db):
    with db_setup.get_connection() as conn:
        conn.execute("INSERT INTO accounts (name, type) VALUES ('Checking', 'checking')")
        conn.execute(
            "INSERT INTO transactions (account_id, date, raw_name, amount, llm_category) VALUES "
            "(1, date('now', '-5 days'), 'WHOLE FOODS', 50.0, 'Food'), "
            "(1, date('now', '-60 days'), 'OLD FOOD', 30.0, 'Food')"
        )
        conn.commit()

    result = categories.add_category("Fast Food", parent_name="Food")

    assert result["rescan_queued"] >= 1
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT raw_name, llm_category FROM transactions ORDER BY id"
        ).fetchall()
    assert rows[0]["llm_category"] is None  # recent — cleared for rescan
    assert rows[1]["llm_category"] == "Food"  # older than 30 days — untouched


def test_add_child_category_queues_receipt_items_for_rescan(db):
    with db_setup.get_connection() as conn:
        conn.execute(
            "INSERT INTO receipts (date, llm_processed, is_removed, match_status, image_path) "
            "VALUES (date('now', '-3 days'), 1, 0, 'matched', 'test.jpg')"
        )
        conn.execute(
            "INSERT INTO receipt_items (receipt_id, item_name, category, verification_status) "
            "VALUES (1, 'Burger', 'Food', 'auto_verified')"
        )
        conn.commit()

    result = categories.add_category("Fast Food", parent_name="Food")

    assert result["rescan_queued"] >= 1
    with db_setup.get_connection() as conn:
        item = conn.execute("SELECT category FROM receipt_items WHERE id = 1").fetchone()
    assert item["category"] is None


def test_add_top_level_category_does_not_trigger_rescan(db):
    result = categories.add_category("Hobbies")
    assert result["rescan_queued"] == 0


def test_add_child_to_root_does_not_trigger_rescan(db):
    result = categories.add_category("NewTop", parent_name=ROOT_NAME)
    assert result["rescan_queued"] == 0
