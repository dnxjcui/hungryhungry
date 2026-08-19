"""Integration tests for the Categorization page's Manage Categories chip
grid, using Streamlit's AppTest harness (runs the real page script headlessly,
no browser). Business logic (deactivate/reactivate cascade, auto-revert) is
already covered thoroughly in test_categories.py - these tests exist to catch
UI-wiring bugs the unit tests can't: does clicking the right chip actually
call the right toggle, does the result message render.

Always runs against an isolated temp DB (never config.DB_PATH's real file) -
this page's buttons write to the database, and CLAUDE.md prohibits touching
real state without explicit per-action confirmation.
"""

from streamlit.testing.v1 import AppTest

from hungryhungry import categories, config
from hungryhungry.db import db_setup

PAGE_PATH = "../src/hungryhungry/pages/3_Categorization.py"


def _run(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db_setup.init_db(config.DB_PATH)
    at = AppTest.from_file(PAGE_PATH, default_timeout=30)
    at.run()
    return at


def _food_id() -> int:
    return next(c["id"] for c in categories.get_category_tree() if c["name"] == "Food")


def test_clicking_an_active_chip_deactivates_it(tmp_path, monkeypatch):
    at = _run(tmp_path, monkeypatch)
    food_id = _food_id()

    at.button(key=f"toggle_cat_{food_id}").click().run()

    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT is_active FROM categories WHERE id = ?", (food_id,)).fetchone()
    assert row["is_active"] == 0
    assert not at.exception


def test_clicking_an_inactive_chip_reactivates_it(tmp_path, monkeypatch):
    at = _run(tmp_path, monkeypatch)
    food_id = _food_id()
    at.button(key=f"toggle_cat_{food_id}").click().run()  # deactivate first

    at.button(key=f"toggle_cat_{food_id}").click().run()  # click again to reactivate

    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT is_active FROM categories WHERE id = ?", (food_id,)).fetchone()
    assert row["is_active"] == 1
    assert not at.exception
